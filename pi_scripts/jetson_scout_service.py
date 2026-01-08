import time
import json
import threading
import paho.mqtt.client as mqtt
from pymavlink import mavutil

# --- CONFIG ---
BROKER_IP = "localhost" # LocalHost for testing
TOPIC_DETECTIONS = "nidar/scout/detections"
TOPIC_STATUS = "nidar/scout/status"

# AI Config
CONFIDENCE_THRESH = 0.75
STABILITY_FRAMES = 3

# State
current_mode = "UNKNOWN"
is_armed = False
mission_status = "STANDBY" # STANDBY | SEARCHING

# Mock AI State
consecutive_detections = 0
last_detected_obj = None

def get_mission_status():
    """Determine filtered status based on drone state."""
    # Logic: Must be ARMED and in AUTO mode to be SEARCHING
    if is_armed and current_mode == "AUTO":
        return "SEARCHING"
    return "STANDBY"

# --- MOCK AI ENGINE ---
def run_ai_inference_stub():
    """
    REPLACE THIS with your actual Jetson Inference Code (Loop).
    This stub simulates finding a target occasionally when in SEARCHING mode.
    """
    global consecutive_detections, last_detected_obj
    
    # In a real script, this would be: 
    # img = camera.Capture()
    # detections = net.Detect(img)
    
    # Simulating a "Target Found" scenario
    import random
    
    # Only run heavy AI if Searching
    if mission_status == "SEARCHING":
        # 10% chance to see something per cycle
        if random.random() < 0.10: 
            # Found a human?
            conf = random.uniform(0.70, 0.99)
            if conf > CONFIDENCE_THRESH:
                consecutive_detections += 1
                return {
                    "id": "Human-1",
                    "lat": 16.5124 + random.uniform(-0.0001, 0.0001), 
                    "lon": 80.5124 + random.uniform(-0.0001, 0.0001),
                    "type": "human_thermal",
                    "conf": round(conf, 2)
                }
        else:
            consecutive_detections = 0 # Reset if lost
            
    return None

# --- MQTT SETUP ---
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
def on_connect(client, userdata, flags, rc, properties=None):
    print(f"✅ Jetson Connected to Broker (RC: {rc})")

client.on_connect = on_connect
try:
    client.connect(BROKER_IP, 1883, 60)
    client.loop_start()
except Exception as e:
    print(f"❌ Broker Connection Failed: {e}")

# --- MAVLINK SETUP ---
print("🔌 Connecting to Flight Controller...")
# udpin:0.0.0.0:14550 listens for mavlink-router or local sim
drone = mavutil.mavlink_connection('udpin:0.0.0.0:14550')

# --- MAIN LOOP ---
print("🚀 Jetson Scout Service Started")
last_status_pub = time.time()

while True:
    # 1. READ DRONE STATE
    msg = drone.recv_match(type=['HEARTBEAT', 'GLOBAL_POSITION_INT'], blocking=False)
    if msg:
        if msg.get_type() == 'HEARTBEAT':
            is_armed = msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED
            custom_mode = msg.custom_mode
            # Simple mapping for ArduCopter
            if custom_mode == 3: current_mode = "AUTO"
            elif custom_mode == 4: current_mode = "GUIDED"
            elif custom_mode == 9: current_mode = "LAND"
            elif custom_mode == 0: current_mode = "STABILIZE"
            else: current_mode = "OTHER"
            
        elif msg.get_type() == 'GLOBAL_POSITION_INT':
            # Could store lat/lon here for target geolocation calc
            pass

    # 2. UPDATE MISSION LOGIC
    new_status = get_mission_status()
    if new_status != mission_status:
        print(f"⚠️ Mode Change: {mission_status} -> {new_status}")
        mission_status = new_status

    # 3. RUN AI (Conditional)
    target_data = run_ai_inference_stub()
    
    # 4. FILTER & PUBLISH
    payload = {
        "mission_status": mission_status,
        "drone_lat": 0, # In real code, fill from GLOBAL_POSITION_INT
        "drone_lon": 0,
        "target_found": False
    }

    if mission_status == "SEARCHING" and target_data:
        # Check Stability Filter
        if consecutive_detections >= STABILITY_FRAMES:
            print(f"🎯 CONFIRMED TARGET! (Conf: {target_data['conf']})")
            payload["target_found"] = True
            payload["target_data"] = target_data
            
            # Send Detection Event
            client.publish(TOPIC_DETECTIONS, json.dumps(payload))
            
            # Reset temporarily to avoid spamming 100 times/sec? 
            # Or keep sending for tracking updates. 
            # User said "Check stability... ONLY THEN send". 
            # We'll send update every frame it's confirmed.
            
    else:
        # Periodic Status Heartbeat (every 1s) even if no target
        if time.time() - last_status_pub > 1.0:
            client.publish(TOPIC_DETECTIONS, json.dumps(payload))
            client.publish(TOPIC_STATUS, "ONLINE") # Visual Heartbeat
            last_status_pub = time.time()

    time.sleep(0.1) # 10Hz Loop
