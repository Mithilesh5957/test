import time
import json
import threading
import paho.mqtt.client as mqtt
from pymavlink import mavutil
import random # For ID generation in stub

# --- CONFIGURATION (TAILSCALE) ---
BROKER_IP = "100.126.45.22" # Laptop GCS IP
TOPIC_MISSION_RX = "nidar/scout/mission" # Receive Commands/Missions
TOPIC_DETECTIONS_TX = "nidar/scout/detections" # Send AI Data
TOPIC_STATUS_TX = "nidar/scout/status" # Send Heartbeat

# AI Config
CONFIDENCE_THRESH = 0.75
STABILITY_FRAMES = 3

# --- STATE VARIABLES ---
is_armed = False
current_mode = "UNKNOWN"
mission_status = "STANDBY" # STANDBY | SEARCHING
ai_consecutive_frames = 0
ai_last_target = None

# Mission Upload State
mission_points = []
mission_upload_active = False

# --- MAVLINK CONNECTION ---
print("🔌 Connecting to Flight Controller (MAVLink Router)...")
# udpin:0.0.0.0:14550 listens for UDP packets from mavlink-router or SITL
drone = mavutil.mavlink_connection('udpin:0.0.0.0:14550')

# --- AI ENGINE STUB (COMPONENT 1) ---
def run_ai_logic():
    """
    Simulates the Jetson running YOLO/Thermal AI.
    REPLACE THIS FUNCTION with your actual inference code.
    """
    global ai_consecutive_frames
    
    # Only run if in SEARCHING mode
    if mission_status != "SEARCHING":
        ai_consecutive_frames = 0
        return None

    # Simulate Detection (10% chance per frame)
    if random.random() < 0.10: 
        # Simulated "High Confidence" Hit
        conf = 0.88
        if conf > CONFIDENCE_THRESH:
            ai_consecutive_frames += 1
            if ai_consecutive_frames >= STABILITY_FRAMES:
                return {
                    "id": "TH-1", # Persistent ID for test
                    "lat": 16.5124 + random.uniform(-0.0001, 0.0001), 
                    "lon": 80.5124 + random.uniform(-0.0001, 0.0001),
                    "type": "human_thermal",
                    "confidence": conf
                }
    else:
        ai_consecutive_frames = 0
        
    return None

# --- MQTT HANDLERS ---
def on_connect(client, userdata, flags, rc, properties=None):
    print(f"✅ Connected to GCS Broker {BROKER_IP} (RC: {rc})")
    client.subscribe(TOPIC_MISSION_RX)

def on_message(client, userdata, msg):
    global mission_points, mission_upload_active
    try:
        payload = msg.payload.decode()
        data = json.loads(payload)
        
        if data.get('type') == "MISSION_UPLOAD":
            print(f"📥 Received Mission: {len(data['points'])} waypoints")
            upload_mission_to_fc(data['points'])
            
        elif data.get('type') == "COMMAND":
            act = data.get('act')
            print(f"⚙️ Received Command: {act}")
            if act == "ARM": send_arm()
            elif act == "DISARM": send_disarm()
            elif act == "LAND": drone.set_mode('LAND')
            elif act == "TAKEOFF": 
                handle_takeoff(float(data.get('alt', 10)))
            
    except Exception as e:
        print(f"❌ MQTT Error: {e}")

# --- MAVLINK ACTIONS ---
def send_arm():
    drone.mav.command_long_send(
        drone.target_system, drone.target_component,
        mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
        0, 1, 0, 0, 0, 0, 0, 0)

def send_disarm():
    drone.mav.command_long_send(
        drone.target_system, drone.target_component,
        mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
        0, 0, 21196, 0, 0, 0, 0, 0) # Force disarm

def handle_takeoff(alt):
    drone.set_mode('GUIDED')
    time.sleep(1)
    send_arm()
    time.sleep(2)
    drone.mav.command_long_send(
        drone.target_system, drone.target_component,
        mavutil.mavlink.MAV_CMD_NAV_TAKEOFF,
        0, 0, 0, 0, 0, 0, 0, alt)

def upload_mission_to_fc(waypoints):
    global mission_points, mission_upload_active
    mission_points = waypoints
    mission_upload_active = True
    drone.mav.mission_clear_all_send(drone.target_system, drone.target_component)
    time.sleep(0.5)
    drone.mav.mission_count_send(drone.target_system, drone.target_component, len(waypoints))

def send_mission_item(seq):
    if seq < len(mission_points):
        p = mission_points[seq]
        drone.mav.mission_item_int_send(
            drone.target_system, drone.target_component,
            seq,
            mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
            mavutil.mavlink.MAV_CMD_NAV_WAYPOINT,
            0, 1, 0, 0, 0, 0,
            int(p['lat'] * 1e7), int(p['lng'] * 1e7), 20
        )

# --- MAIN LOOP ---
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = on_connect
client.on_message = on_message

print(f"⏳ Connecting to MQTT Broker at {BROKER_IP}...")
try:
    client.connect(BROKER_IP, 1883, 60)
    client.loop_start()
except Exception as e:
    print(f"❌ Failed to connect to MQTT: {e}")

last_status_time = time.time()

print("🚀 Scout Service Running...")
while True:
    try:
        # 1. READ DRONE TELEMETRY
        msg = drone.recv_match(blocking=False)
        if msg:
            mtype = msg.get_type()
            
            if mtype == 'HEARTBEAT':
                is_armed = msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED
                # Map Custom Mode to String (simplified)
                if msg.custom_mode == 3: current_mode = "AUTO"
                elif msg.custom_mode == 4: current_mode = "GUIDED"
                elif msg.custom_mode == 9: current_mode = "LAND"
                elif msg.custom_mode == 0: current_mode = "STABILIZE"
                
                # UPDATE STATE MACHINE
                if is_armed and current_mode == "AUTO":
                    mission_status = "SEARCHING"
                else:
                    mission_status = "STANDBY"
                    
            elif mtype == 'MISSION_REQUEST':
                send_mission_item(msg.seq)
                
            elif mtype == 'MISSION_ACK':
                print("✅ Mission Upload Accepted by FC")

        # 2. RUN AI LOGIC
        target = run_ai_logic()
        
        # 3. PREPARE PAYLOAD
        payload = {
            "mission_status": mission_status,
            "drone_lat": 0, # Add logic to read GLOBAL_POSITION_INT if needed
            "drone_lon": 0,
            "target_found": False
        }

        if target:
            print(f"🎯 TARGET FOUND: {target}")
            payload["target_found"] = True
            payload["target_data"] = target # Includes lat/lon/conf
            client.publish(TOPIC_DETECTIONS_TX, json.dumps(payload))
        
        # 4. SEND STATUS (1Hz Heartbeat)
        if time.time() - last_status_time > 1.0:
            client.publish(TOPIC_STATUS_TX, "ONLINE")
            # Also send detection packet with "target_found": false to update status on UI
            if not target:
                client.publish(TOPIC_DETECTIONS_TX, json.dumps(payload))
            last_status_time = time.time()
            
        time.sleep(0.01) # Short sleep to prevent CPU hogging

    except KeyboardInterrupt:
        break
    except Exception as e:
        print(f"⚠️ Loop Error: {e}")
        time.sleep(1)
