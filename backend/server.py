from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_socketio import SocketIO
import paho.mqtt.client as mqtt
import json
import os
# Removed eventlet to avoid conflicts with Paho MQTT threads

app = Flask(__name__)
CORS(app)
# Force threading mode for stability
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

BROKER = os.getenv('MQTT_BROKER', '127.0.0.1')
TOPIC_MISSION = "nidar/scout/mission"
TOPIC_TELEM_SCOUT = "nidar/scout/telemetry"
TOPIC_TELEM_DELIVERY = "nidar/delivery/telemetry"
TOPIC_SURVIVOR = "nidar/delivery/target"

def on_connect(client, userdata, flags, rc, properties=None):
    print("✅ API Connected to Broker")
    client.subscribe(TOPIC_TELEM_SCOUT)
    client.subscribe(TOPIC_TELEM_DELIVERY)
    client.subscribe("nidar/scout/detections")
    client.subscribe("nidar/scout/status")

def on_message(client, userdata, msg):
    try:
        payload_str = msg.payload.decode()
        print(f"📩 MSG Received on {msg.topic}") # Uncomment for verbose spam
        
        data = json.loads(payload_str)
        drone_type = "scout" if "scout" in msg.topic else "delivery"
        
        # Determine if it is telemetry
        if "telemetry" in msg.topic:
            # print(f"   -> Forwarding Telemetry for {drone_type}")
            socketio.emit('telemetry_update', {"drone": drone_type, "data": data})
            
        elif "detections" in msg.topic:
            socketio.emit('scout_detections', data)
            
        elif "status" in msg.topic:
            # status payload is just a string "ONLINE", but handle if it's JSON too
            status = payload_str
            socketio.emit('scout_status', {"status": status})
            
    except Exception as e:
        print(f"❌ Error processing message: {e}")

mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
mqtt_client.on_connect = on_connect
mqtt_client.on_message = on_message
try:
    print(f"🔌 Connecting to Broker: {BROKER}")
    mqtt_client.connect(BROKER, 1883, 60)
    mqtt_client.loop_start()
except Exception as e:
    print(f"❌ MQTT Connection Fail: {e}")

@app.route('/upload_mission', methods=['POST'])
def upload_mission():
    data = request.json
    waypoints = data.get('waypoints')
    payload = json.dumps({"type": "MISSION_UPLOAD", "points": waypoints})
    mqtt_client.publish(TOPIC_MISSION, payload)
    return jsonify({"status": "Uploaded"})

# --- RESTORED COMMAND ROUTES ---
@app.route('/arm', methods=['POST'])
def arm_drone():
    mqtt_client.publish(TOPIC_MISSION, json.dumps({"type": "COMMAND", "act": "ARM"}))
    return jsonify({"status": "ARM Command Sent"})

@app.route('/disarm', methods=['POST'])
def disarm_drone():
    mqtt_client.publish(TOPIC_MISSION, json.dumps({"type": "COMMAND", "act": "DISARM"}))
    return jsonify({"status": "DISARM Command Sent"})

@app.route('/takeoff', methods=['POST'])
def takeoff_drone():
    data = request.json
    alt = data.get('alt', 10)  # Default to 10m if not specified
    mqtt_client.publish(TOPIC_MISSION, json.dumps({"type": "COMMAND", "act": "TAKEOFF", "alt": alt}))
    return jsonify({"status": f"TAKEOFF Command Sent (alt={alt}m)"})

@app.route('/land', methods=['POST'])
def land_drone():
    mqtt_client.publish(TOPIC_MISSION, json.dumps({"type": "COMMAND", "act": "LAND"}))
    return jsonify({"status": "LAND Command Sent"})

@app.route('/indoor_mode', methods=['POST'])
def indoor_mode():
    mqtt_client.publish(TOPIC_MISSION, json.dumps({"type": "COMMAND", "act": "INDOOR_MODE"}))
    return jsonify({"status": "INDOOR MODE SET"})

@app.route('/set_mode', methods=['POST'])
def set_flight_mode():
    data = request.json
    mode = data.get('mode')
    mqtt_client.publish(TOPIC_MISSION, json.dumps({"type": "COMMAND", "act": "SET_MODE", "mode": mode}))
    return jsonify({"status": f"Mode {mode} Sent"})

@app.route('/rescue', methods=['POST'])
def rescue_command():
    data = request.json
    payload = {
        "type": "COMMAND", 
        "act": "RESCUE", 
        "lat": data.get('lat'), 
        "lon": data.get('lon')
    }
    # Publish to Delivery Drone Topic
    mqtt_client.publish(TOPIC_SURVIVOR, json.dumps(payload))
    return jsonify({"status": "RESCUE LAUNCHED"})

@app.route('/rc_override', methods=['POST'])
def rc_override():
    data = request.json
    channels = data.get('channels', []) # List of 8 PWM values
    payload = {
        "type": "COMMAND",
        "act": "RC_OVERRIDE",
        "channels": channels
    }
    mqtt_client.publish(TOPIC_MISSION, json.dumps(payload))
    return jsonify({"status": "RC OVERRIDE SENT"})

if __name__ == '__main__':
    # allow_unsafe_werkzeug=True is required when using threading mode in Docker
    socketio.run(app, host='0.0.0.0', port=5000, allow_unsafe_werkzeug=True)
