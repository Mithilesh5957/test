from pymavlink import mavutil
import paho.mqtt.client as mqtt
import json
import time
import threading
import os
import random  # For mock inference

# 🔴 CONFIGURATION
BROKER_IP = "100.85.13.113" # Auto-detected Laptop Tailscale IP
TOPIC_MISSION = "nidar/scout/mission"
TOPIC_TELEM = "nidar/scout/telemetry"
TOPIC_DETECTIONS = "nidar/scout/detections"
TOPIC_STATUS = "nidar/scout/status"
TOPIC_SURVIVOR = "nidar/delivery/target"

# AI Configuration
CONFIDENCE_THRESH = 0.75
STABILITY_FRAMES = 3

COPTER_MODES = {
    0: 'STABILIZE', 3: 'AUTO', 4: 'GUIDED', 5: 'LOITER', 6: 'RTL', 9: 'LAND'
}

# --- STATE ---
DRONE_DATA = {
    "lat": 0, "lon": 0, "alt": 0, 
    "bat": 0,           # Battery percentage (0-100)
    "bat_voltage": 0,   # Voltage in volts
    "bat_current": 0,   # Current draw in amps
    "bat_time_min": 0,  # Estimated minutes remaining
    "gps_sats": 0,      # Number of GPS satellites
    "status": "DISARMED", "speed": 0, "mode": "UNKNOWN"
}
BATTERY_CAPACITY_MAH = 5000  
LAST_HEARTBEAT = 0
MISSION_UPLOAD_IN_PROGRESS = False
AUTO_START_MISSION = False
MISSION_POINTS = [] 

# AI State
consecutive_detections = 0
last_detected_obj = None
mission_status = "STANDBY" # STANDBY | SEARCHING

# MAVLink Result Mapping
MAV_RESULT_NAMES = {
    mavutil.mavlink.MAV_RESULT_ACCEPTED: "Accepted",
    mavutil.mavlink.MAV_RESULT_TEMPORARILY_REJECTED: "Temp Rejected",
    mavutil.mavlink.MAV_RESULT_DENIED: "Denied",
    mavutil.mavlink.MAV_RESULT_UNSUPPORTED: "Unsupported",
    mavutil.mavlink.MAV_RESULT_FAILED: "Failed",
    mavutil.mavlink.MAV_RESULT_IN_PROGRESS: "In Progress",
    getattr(mavutil.mavlink, 'MAV_RESULT_CANCELLED', 6): "Cancelled"
}

print("🔌 Connecting to Mavlink Router (UDP)...")
# Jetson usually connects to Pixhawk via USB (/dev/ttyACM0) or UART (/dev/ttyTHS1).
# We assume mavlink-router is running and routing telemetry to localhost:14550 UDP
# This allows multiple scripts (this one + mavproxy + others) to share the connection.
drone = mavutil.mavlink_connection('udpin:0.0.0.0:14550')

print("⏳ Waiting for heartbeat...")
while True:
    msg = drone.recv_match(type='HEARTBEAT', blocking=True, timeout=1)
    if msg:
        drone.target_system = msg.get_srcSystem()
        drone.target_component = msg.get_srcComponent()
        print(f"✅ Heartbeat from System {drone.target_system}, Component {drone.target_component}")
        break
    print("⚠️ No heartbeat yet... waiting for connection...")

print("✅ Jetson Scout Service Online")

# Request telemetry streams
drone.mav.request_data_stream_send(
    drone.target_system, drone.target_component,
    mavutil.mavlink.MAV_DATA_STREAM_ALL,
    4, 1)

# --- COMMAND HELPERS ---
def send_arm():
    print("⚠️ Sending ARM Command...")
    drone.mav.command_long_send(
        drone.target_system, drone.target_component,
        mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
        0, 1, 0, 0, 0, 0, 0, 0)

def send_disarm(force=True):
    print("⚠️ Sending DISARM Command...")
    magic_override = 21196 if force else 0
    if not force and DRONE_DATA.get('mode') != 'LAND':
        print("⚠️ Switching to LAND mode before DISARM...")
        drone.set_mode('LAND')
        time.sleep(2)
    drone.mav.command_long_send(
        drone.target_system, drone.target_component,
        mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
        0, 0, magic_override, 0, 0, 0, 0, 0)

INDOOR_MODE = False
def set_indoor_mode():
    global INDOOR_MODE
    INDOOR_MODE = True
    print("⚠️ SETTING INDOOR MODE (Safety Checks Disabled + GPS Bypass)")
    drone.mav.param_set_send(drone.target_system, drone.target_component, b'ARMING_CHECK', 0, mavutil.mavlink.MAV_PARAM_TYPE_INT32)
    drone.mav.param_set_send(drone.target_system, drone.target_component, b'FS_THR_ENABLE', 0, mavutil.mavlink.MAV_PARAM_TYPE_INT32)
    drone.mav.param_set_send(drone.target_system, drone.target_component, b'FS_GCS_ENABLE', 0, mavutil.mavlink.MAV_PARAM_TYPE_INT32)
    drone.mav.param_set_send(drone.target_system, drone.target_component, b'DISARM_DELAY', 0, mavutil.mavlink.MAV_PARAM_TYPE_INT32)
    drone.mav.param_set_send(drone.target_system, drone.target_component, b'MOT_SPIN_ARM', 0.10, mavutil.mavlink.MAV_PARAM_TYPE_REAL32)

def override_rc(channels):
    pwm = [65535] * 8
    for i, val in enumerate(channels):
        if i < 8: pwm[i] = int(val)
    print(f"🎮 RC OVERRIDE: {pwm}")
    drone.mav.rc_channels_override_send(drone.target_system, drone.target_component, *pwm)

def upload_mission_to_fc(waypoints, auto_start=True):
    global MISSION_POINTS, MISSION_UPLOAD_IN_PROGRESS, AUTO_START_MISSION
    print(f"📤 Uploading {len(waypoints)} points...")
    MISSION_POINTS = waypoints
    MISSION_UPLOAD_IN_PROGRESS = True
    AUTO_START_MISSION = auto_start
    drone.mav.mission_clear_all_send(drone.target_system, drone.target_component)
    time.sleep(0.2)
    drone.mav.mission_count_send(drone.target_system, drone.target_component, len(waypoints))

def send_mission_item(seq):
    if seq < len(MISSION_POINTS):
        p = MISSION_POINTS[seq]
        print(f"   sending WP {seq}: {p['lat']}, {p['lng']}")
        drone.mav.mission_item_int_send(
            drone.target_system, drone.target_component,
            seq,
            mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
            mavutil.mavlink.MAV_CMD_NAV_WAYPOINT,
            0, 1, 0, 0, 0, 0,
            int(p['lat'] * 1e7),
            int(p['lng'] * 1e7),
            20
        )

def handle_takeoff_command(alt):
    try:
        print(f"🛫 TAKEOFF sequence starting (alt={alt}m)...")
        for _ in range(10):
            if DRONE_DATA.get('lat', 0) != 0 and DRONE_DATA.get('lon', 0) != 0:
                break
            time.sleep(0.1)
        
        lat = float(DRONE_DATA.get('lat', 0))
        lon = float(DRONE_DATA.get('lon', 0))
        
        if (lat == 0 or lon == 0) and not INDOOR_MODE:
            print("❌ TAKEOFF aborted: No valid GPS position")
            return
        
        if DRONE_DATA.get('mode') != 'GUIDED':
            print("⚠️ Switching to GUIDED mode...")
            drone.set_mode('GUIDED')
            time.sleep(1.5)
        
        if DRONE_DATA.get('status') != 'ARMED':
            print("⚠️ Arming...")
            send_arm()
            time.sleep(2)
        
        print(f"🛫 Sending TAKEOFF to {alt}m")
        drone.mav.command_long_send(
            drone.target_system, drone.target_component,
            mavutil.mavlink.MAV_CMD_NAV_TAKEOFF,
            0, 0, 0, 0, float('nan'), lat, lon, alt)
    except Exception as e:
        print(f"❌ TAKEOFF Error: {e}")

# --- AI ENGINE STUB ---
def run_ai_inference():
    """
    This is where your Jetson Inference code goes.
    """
    global consecutive_detections
    
    # Simple Mock: 10% chance to detect if in SEARCHING mode
    if mission_status == "SEARCHING" and random.random() < 0.10:
        conf = random.uniform(0.70, 0.99)
        if conf > CONFIDENCE_THRESH:
            consecutive_detections += 1
            return {
                "id": "Human-1",
                "lat": DRONE_DATA['lat'] + 0.0001,  # Mock location near drone
                "lon": DRONE_DATA['lon'] + 0.0001,
                "type": "human_thermal",
                "conf": round(conf, 2)
            }
    else:
        consecutive_detections = 0 
    return None

# --- MQTT CALLBACKS ---
def on_message(client, userdata, msg):
    try:
        payload = msg.payload.decode()
        data = json.loads(payload)
        
        if data['type'] == "COMMAND":
            act = data.get('act')
            # print(f"⚙️ COMMAND: {act}")
            if act == "ARM": send_arm()
            elif act == "DISARM": send_disarm(force=True)
            elif act == "LAND": drone.set_mode('LAND')
            elif act == "TAKEOFF":
                alt = float(data.get('alt', 10))
                threading.Thread(target=handle_takeoff_command, args=(alt,), daemon=True).start()
            elif act == "INDOOR_MODE": set_indoor_mode()
            elif act == "RC_OVERRIDE": override_rc(data.get('channels', []))
            elif act == "SET_MODE": drone.set_mode(data.get('mode'))
            
        elif data['type'] == "MISSION_UPLOAD":
            upload_mission_to_fc(data['points'])

    except Exception as e:
        print(f"❌ MQTT Error: {e}")

client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = lambda c, u, f, rc: print(f"✅ MQTT Connected to GCS (RC:{rc})") if rc == 0 else print(f"❌ connection failed {rc}")
client.on_message = on_message
client.subscribe(TOPIC_MISSION)

print(f"🔌 Connecting to Broker: {BROKER_IP}")
try:
    client.connect(BROKER_IP, 1883, 60)
    client.loop_start()
except Exception as e:
    print(f"❌ Broker Connection Failed: {e}")

# --- MAIN LOOP ---
last_telem_send = time.time()
last_ai_check = time.time()

try:
    while True:
        # 1. READ MAVLINK
        msg = drone.recv_match(blocking=False)
        if msg:
            mtype = msg.get_type()
            if mtype == 'HEARTBEAT':
                LAST_HEARTBEAT = time.time()
                is_armed = msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED
                DRONE_DATA["status"] = "ARMED" if is_armed else "DISARMED"
                cid = msg.custom_mode
                DRONE_DATA["mode"] = COPTER_MODES.get(cid, str(cid))
                
                # Update Mission Status
                if is_armed and DRONE_DATA["mode"] == "AUTO":
                    mission_status = "SEARCHING"
                else:
                    mission_status = "STANDBY"
                    
            elif mtype == 'GLOBAL_POSITION_INT':
                DRONE_DATA["lat"] = msg.lat / 1e7
                DRONE_DATA["lon"] = msg.lon / 1e7
                DRONE_DATA["alt"] = msg.relative_alt / 1000.0
            elif mtype == 'SYS_STATUS':
                DRONE_DATA["bat"] = msg.battery_remaining
                DRONE_DATA["bat_voltage"] = msg.voltage_battery / 1000.0 if msg.voltage_battery != 65535 else 0
                DRONE_DATA["bat_current"] = msg.current_battery / 100.0 if msg.current_battery != -1 else 0
            elif mtype == 'VFR_HUD':
                DRONE_DATA["speed"] = round(msg.groundspeed, 1)
            elif mtype == 'GPS_RAW_INT':
                DRONE_DATA["gps_sats"] = msg.satellites_visible
                DRONE_DATA["gps_fix"] = msg.fix_type
            elif mtype == 'MISSION_REQUEST':
                send_mission_item(msg.seq)
            elif mtype == 'MISSION_ACK':
                if msg.type == mavutil.mavlink.MAV_MISSION_ACCEPTED:
                    print("✅ Mission Upload Complete!")
                    MISSION_UPLOAD_IN_PROGRESS = False
                    if AUTO_START_MISSION:
                        print("🚀 Auto-starting mission...")
                        if DRONE_DATA.get('status') != 'ARMED': send_arm()
                        time.sleep(2)
                        drone.set_mode('AUTO')
                        AUTO_START_MISSION = False

        # 2. RUN AI LOGIC (Approx 10Hz)
        if time.time() - last_ai_check > 0.1:
            target = run_ai_inference()
            
            # Publish Detections
            payload = {
                "mission_status": mission_status,
                "drone_lat": DRONE_DATA["lat"],
                "drone_lon": DRONE_DATA["lon"],
                "target_found": False
            }
            
            if target and consecutive_detections >= STABILITY_FRAMES:
                print(f"🎯 TARGET FOUND: {target['conf']}")
                payload["target_found"] = True
                payload["target_data"] = target
                client.publish(TOPIC_DETECTIONS, json.dumps(payload))
            elif mission_status == "SEARCHING":
                 # Keep GCS updated on status even if no target
                 client.publish(TOPIC_DETECTIONS, json.dumps(payload))
                 
            last_ai_check = time.time()

        # 3. TELEMETRY PUBLISHING (2Hz)
        if time.time() - last_telem_send > 0.5:
            client.publish(TOPIC_TELEM, json.dumps(DRONE_DATA))
            client.publish(TOPIC_STATUS, "ONLINE")
            print(f"\r[JETSON] Mode:{DRONE_DATA['mode']} Stat:{mission_status} Bat:{DRONE_DATA['bat']}% GPS:{DRONE_DATA['gps_sats']}   ", end="", flush=True)
            last_telem_send = time.time()
            
        time.sleep(0.001)

except KeyboardInterrupt:
    print("\n🚨 STOPPING JETSON SERVICE")
