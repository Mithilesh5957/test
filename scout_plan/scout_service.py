import time
import json
import logging
import threading
import sys
import os

# Third-party imports
import cv2
import torch
import numpy as np
from ultralytics import YOLO
from pymavlink import mavutil
import paho.mqtt.client as mqtt

# --- Configuration ---
MAVLINK_CONNECTION = "udpin:127.0.0.1:14551"
# connection to localhost since we are moving the broker to the Jetson
MQTT_BROKER = "127.0.0.1" 
MQTT_PORT = 1883
MQTT_TOPIC_DETECTIONS = "scout/detections"
MQTT_TOPIC_STATUS = "scout/status"
RTSP_URL = "rtsp://192.168.144.108:554/main.264" # Detected Camera IP
YOLO_MODEL_PATH = "yolov8n.pt" 
CONFIDENCE_THRESHOLD = 0.5 
HUMAN_CLASS_ID = 0

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)

class ScoutService:
    def __init__(self):
        self.running = True
        self.armed = False
        self.flight_mode = "UNKNOWN"
        self.current_lat = 0.0
        self.current_lon = 0.0
        self.current_alt = 0.0
        self.current_heading = 0.0
        
        # MAVLink Setup
        self.mav_connection = None
        
        # MQTT Setup
        self.mqtt_client = mqtt.Client(client_id="scout_drone_jetson")
        self.mqtt_client.on_connect = self.on_mqtt_connect
        self.mqtt_client.on_disconnect = self.on_mqtt_disconnect
        self.mqtt_client.on_message = self.on_mqtt_message
        
        # AI Setup
        self.device = 'cuda' if torch.cuda.is_available() else 'cpu'
        logger.info(f"AI Device: {self.device}")
        
        # Load YOLO model
        logger.info(f"Loading YOLO model: {YOLO_MODEL_PATH}")
        try:
            self.model = YOLO(YOLO_MODEL_PATH)
        except Exception as e:
            logger.error(f"Failed to load YOLO model: {e}")
            sys.exit(1)

    def connect_mavlink(self):
        logger.info(f"Connecting to MAVLink: {MAVLINK_CONNECTION}")
        while self.running:
            try:
                self.mav_connection = mavutil.mavlink_connection(MAVLINK_CONNECTION)
                self.mav_connection.wait_heartbeat(timeout=10)
                logger.info("MAVLink Heartbeat Received!")
                return
            except Exception as e:
                logger.warning(f"MAVLink Connection failed: {e}. Retrying in 5s...")
                time.sleep(5)

    def connect_mqtt(self):
        logger.info(f"Connecting to MQTT Broker: {MQTT_BROKER}")
        while self.running:
            try:
                self.mqtt_client.connect(MQTT_BROKER, MQTT_PORT, 60)
                self.mqtt_client.loop_start()
                return
            except Exception as e:
                logger.warning(f"MQTT Connection failed: {e}. Retrying in 5s...")
                time.sleep(5)

    def on_mqtt_connect(self, client, userdata, flags, rc):
        if rc == 0:
            logger.info("Connected to MQTT Broker!")
            client.publish(MQTT_TOPIC_STATUS, "Scout Service Online", retain=True)
            # Subscribe to Mission Commands
            client.subscribe("nidar/scout/mission")
            logger.info("Subscribed to nidar/scout/mission")
        else:
            logger.error(f"Failed to connect to MQTT, return code {rc}")

    def on_mqtt_disconnect(self, client, userdata, rc):
        logger.warning(f"Disconnected from MQTT (rc={rc})")

    def on_mqtt_message(self, client, userdata, msg):
        """Handle incoming commands from Backend"""
        try:
            payload_str = msg.payload.decode()
            logger.info(f"CMD Received: {payload_str}")
            data = json.loads(payload_str)
            
            if data.get("type") == "COMMAND":
                act = data.get("act")
                
                if act == "ARM":
                    logger.info("EXEC: ARMING DRONE")
                    self.mav_connection.mav.command_long_send(
                        self.mav_connection.target_system,
                        self.mav_connection.target_component,
                        mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
                        0, 1, 0, 0, 0, 0, 0, 0
                    )
                    
                elif act == "DISARM":
                    logger.info("EXEC: DISARMING DRONE")
                    self.mav_connection.mav.command_long_send(
                        self.mav_connection.target_system,
                        self.mav_connection.target_component,
                        mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
                        0, 0, 0, 0, 0, 0, 0, 0
                    )
                
                elif act == "TAKEOFF":
                    alt = data.get("alt", 10)
                    logger.info(f"EXEC: TAKEOFF to {alt}m")
                    self.mav_connection.set_mode_auto() # Just in case
                    self.mav_connection.mav.command_long_send(
                        self.mav_connection.target_system,
                        self.mav_connection.target_component,
                        mavutil.mavlink.MAV_CMD_NAV_TAKEOFF,
                        0, 0, 0, 0, 0, 0, 0, alt
                    )
                
                elif act == "LAND":
                    logger.info("EXEC: LANDING")
                    self.mav_connection.mav.command_long_send(
                        self.mav_connection.target_system,
                        self.mav_connection.target_component,
                        mavutil.mavlink.MAV_CMD_NAV_LAND,
                        0, 0, 0, 0, 0, 0, 0, 0
                    )

        except Exception as e:
            logger.error(f"Failed to process command: {e}")

    def mavlink_listener(self):
        while self.running and self.mav_connection:
            try:
                msg = self.mav_connection.recv_match(
                    type=['HEARTBEAT', 'GLOBAL_POSITION_INT'], 
                    blocking=True, 
                    timeout=1.0
                )
                if not msg:
                    continue

                if msg.get_type() == 'HEARTBEAT':
                    self.armed = (msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED) > 0
                    if msg.custom_mode == 3: # AUTO
                        self.flight_mode = "AUTO"
                    else:
                        self.flight_mode = "OTHER"

                elif msg.get_type() == 'GLOBAL_POSITION_INT':
                    self.current_lat = msg.lat / 1e7
                    self.current_lon = msg.lon / 1e7
                    self.current_alt = msg.relative_alt / 1000.0
                    self.current_heading = msg.hdg / 100.0

            except Exception as e:
                logger.error(f"MAVLink loop error: {e}")
                time.sleep(0.1)

    def calculate_target_coords(self, bbox):
        return {
            "lat": self.current_lat,
            "lon": self.current_lon,
            "alt": self.current_alt
        }

    def run_vision_system(self):
        # List of common RTSP paths to try
        rtsp_candidates = [
            f"rtsp://192.168.144.108:554/live/0",
            f"rtsp://192.168.144.108:554/stream0",
            f"rtsp://192.168.144.108:554/main.264",
            f"rtsp://192.168.144.108:8554/main.264", # Port 8554 check
            f"rtsp://192.168.144.108:554/av0_0",
            f"rtsp://192.168.144.108:554/ch0",
        ]
        
        current_rtsp_url = None
        cap = None
        
        logger.info("Starting Vision System - Auto-Discovery Mode")

        while self.running:
            # 1. Connection / Reconnection Logic
            if cap is None or not cap.isOpened():
                for candidate in rtsp_candidates:
                    logger.info(f"Trying stream: {candidate}")
                    temp_cap = cv2.VideoCapture(candidate)
                    if temp_cap.isOpened():
                        # Read one frame to verify
                        ret, _ = temp_cap.read()
                        if ret:
                            logger.info(f"✅ SUCCESS! Connected to {candidate}")
                            current_rtsp_url = candidate
                            cap = temp_cap
                            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                            break
                        else:
                            temp_cap.release()
                
                if cap is None:
                    logger.warning("❌ All RTSP paths failed. Retrying in 5s...")
                    time.sleep(5)
                    continue

            # 2. Main Processing Loop
            # strict standby logic:
            if not self.armed: 
                 # Flush buffer but don't process
                ret, _ = cap.read()
                if not ret:
                    logger.warning("Lost stream (standby). Reconnecting...")
                    cap.release()
                    cap = None
                    time.sleep(1)
                time.sleep(0.1)
                continue

            ret, frame = cap.read()
            if not ret:
                logger.warning("Lost stream (active). Reconnecting...")
                cap.release()
                cap = None
                time.sleep(1)
                continue

            try:
                # Use native Ultralytics Tracking (Lightweight vs BoxMOT)
                # persist=True is important for tracking
                results = self.model.track(
                    source=frame, 
                    conf=CONFIDENCE_THRESHOLD, 
                    persist=True,
                    classes=[HUMAN_CLASS_ID], 
                    verbose=False,
                    tracker="bytetrack.yaml" # Built-in lightweight tracker
                )
                
                # Check for detections
                if results and results[0].boxes and results[0].boxes.id is not None:
                    boxes = results[0].boxes.xywh.cpu().numpy()
                    track_ids = results[0].boxes.id.int().cpu().tolist()
                    
                    for box, track_id in zip(boxes, track_ids):
                        target_info = self.calculate_target_coords(box)
                        payload = {
                            "type": "human_detection",
                            "confidence": "high",
                            "location": target_info,
                            "timestamp": time.time(),
                            "track_id": track_id,
                            "drone_state": {
                                "lat": self.current_lat,
                                "lon": self.current_lon,
                                "alt": self.current_alt
                            }
                        }
                        self.mqtt_client.publish(MQTT_TOPIC_DETECTIONS, json.dumps(payload))
                        logger.info(f"Target Detected (ID {track_id}) & Sent!")

            except Exception as e:
                logger.error(f"Inference Error: {e}")
                time.sleep(0.5)

    def run(self):
        connect_thread = threading.Thread(target=self.connect_mavlink)
        connect_thread.start()
        connect_thread.join()
        
        self.connect_mqtt()

        mav_thread = threading.Thread(target=self.mavlink_listener)
        mav_thread.daemon = True
        mav_thread.start()
        
        self.run_vision_system()

    def cleanup(self):
        self.running = False
        if self.mqtt_client:
            self.mqtt_client.loop_stop()
            self.mqtt_client.disconnect()


if __name__ == "__main__":
    service = ScoutService()
    try:
        service.run()
    except KeyboardInterrupt:
        logger.info("Stopping Scout Service...")
    finally:
        service.cleanup()
