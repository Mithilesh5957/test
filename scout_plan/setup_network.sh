#!/bin/bash

# Scout Drone Network Configuration Script
# Must be run as root

echo "Configuring Network for Scout Drone..."

# 1. Assign Static IP to eth0 for Camera Connection (Skydroid C12)
# The camera is at 192.168.144.25, so we need an IP in that subnet.
# Using 192.168.144.100 as requested.
if ! ip addr show eno1 | grep -q "192.168.144.100"; then
    echo "Adding static IP 192.168.144.100/24 to eno1..."
    ip addr add 192.168.144.100/24 dev eno1
else
    echo "IP 192.168.144.100 already assigned to eno1."
fi

# 2. Configure Firewall (UFW)
# Ensure UFW is active and allow ports
if command -v ufw > /dev/null; then
    echo "Configuring UFW Firewall Rules..."
    ufw allow 5000/udp comment 'Video Stream'
    ufw allow 1883/tcp comment 'MQTT'
    ufw allow 14550/udp comment 'MAVLink GCS'
    ufw allow 14551/udp comment 'MAVLink Local'
    
    # Reload to apply
    ufw reload
else
    echo "UFW not found, skipping firewall configuration."
    # Fallback using iptables if needed, but UFW is standard on Ubuntu
    iptables -A INPUT -p udp --dport 5000 -j ACCEPT
    iptables -A INPUT -p tcp --dport 1883 -j ACCEPT
fi

echo "Network Configuration Complete."
