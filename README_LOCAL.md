# 🏃‍♂️ Nidar GCS - Local Run Guide

## 1. Prerequisites (Download These)
You need to install the following software on your laptop:

*   **Docker Desktop**: Required to run the GCS server and website.
    *   [Download for Windows](https://www.docker.com/products/docker-desktop/)
    *   *Note: After installing, restart your PC and ensure Docker Desktop is running.*

*   **(Optional) Python 3.x**: Only if you want to run the drone scripts directly on your laptop to simulate a drone.
    *   [Download Python](https://www.python.org/downloads/)

## 2. Setting Up
I have already updated the code to use `localhost` instead of the old IP address.

## 3. How to Run the System
1.  Open a terminal (Command Prompt or PowerShell) in this folder.
2.  Run the following command:
    ```powershell
    docker-compose up --build
    ```
3.  Wait for the logs to say `Connected to GCS MQTT Broker` or similar.
4.  Open your browser to: **[http://localhost:3000](http://localhost:3000)**

## 4. How to Connect a "Virtual Drone" (Simulation)
If you want to see the drone moving on the map without a real drone:
1.  Open a **new** terminal window.
2.  Install the required libraries:
    ```powershell
    pip install pymavlink paho-mqtt
    ```
3.  Run the scout script:
    ```powershell
    python pi_scripts/scout_tailscale.py
    ```
    *Note: The script might complain about not connecting to a Flight Controller (Mavlink Router). This is normal if you don't have a drone connected via USB.*
