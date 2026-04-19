#!/bin/bash
# setup.sh — Install ihcserver + ihc2mqtt on Raspberry Pi
#
# Run as your normal user (will use sudo where needed):
#   chmod +x setup.sh && ./setup.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== IHC RS485 to MQTT Bridge Setup ==="
echo ""

# ── 1. System packages ───────────────────────────────────────────────────
echo "[1/8] Installing system packages..."
sudo apt update
sudo apt install -y build-essential git libssl-dev python3 python3-pip \
    mosquitto mosquitto-clients

echo "[2/8] Installing Python packages..."
pip3 install paho-mqtt websocket-client pyyaml requests --break-system-packages

# ── 2. User permissions ──────────────────────────────────────────────────
echo "[3/8] Adding $USER to dialout group..."
sudo usermod -aG dialout "$USER"

# ── 3. udev rule ─────────────────────────────────────────────────────────
echo "[4/8] Installing udev rule for /dev/ttyIHC..."
sudo cp "$SCRIPT_DIR/udev/99-ihc-rs485.rules" /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
echo "  If the Waveshare adapter is plugged in, /dev/ttyIHC should now exist."

# ── 4. Build ihcserver ───────────────────────────────────────────────────
echo "[5/8] Building ihcserver..."
sudo mkdir -p /opt/ihcserver
sudo chown "$USER:$USER" /opt/ihcserver

if [ ! -d /opt/ihcserver/.git ]; then
    git clone https://github.com/skumlos/ihcserver.git /opt/ihcserver
fi

# The 'utils' submodule points to a private server and won't clone.
# Clone from the public GitHub mirror instead:
if [ ! -f /opt/ihcserver/utils/Uart.h ]; then
    echo "  Cloning utils library from GitHub..."
    rm -rf /opt/ihcserver/utils
    git clone https://github.com/skumlos/utils.git /opt/ihcserver/utils
fi

# Fix C++17 compatibility (dynamic exception specifications removed in C++17)
sed -i 's/CPPFLAGS+=-g -Wall -W$/CPPFLAGS+=-g -Wall -W -std=c++14/' /opt/ihcserver/Makefile
sed -i 's/CPPFLAGS+=-g -Wall -W$/CPPFLAGS+=-g -Wall -W -std=c++14/' /opt/ihcserver/utils/Makefile

cd /opt/ihcserver
make
echo "  ihcserver binary built at /opt/ihcserver/ihcserver"

# ── 5. Generate ihcserver config ─────────────────────────────────────────
echo "[6/8] Configuring ihcserver..."
if [ ! -f /etc/ihcserver.cfg ]; then
    sudo /opt/ihcserver/ihcserver 2>/dev/null || true
    # Update serial device and port
    sudo sed -i 's|/dev/ttyS0|/dev/ttyIHC|' /etc/ihcserver.cfg
    sudo sed -i 's|/var/www|/opt/ihcserver/webinterface|' /etc/ihcserver.cfg
    sudo sed -i 's|"value" : ""|"value" : "8081"|' /etc/ihcserver.cfg
    echo "  Default config created at /etc/ihcserver.cfg"
    echo "  IMPORTANT: Edit this file to enable your modules (set moduleState to true)"
else
    echo "  /etc/ihcserver.cfg already exists — not overwriting."
fi

# ── 6. Install ihc2mqtt ──────────────────────────────────────────────────
echo "[7/8] Installing ihc2mqtt..."
sudo mkdir -p /opt/ihc2mqtt
sudo chown "$USER:$USER" /opt/ihc2mqtt
cp "$SCRIPT_DIR/ihc2mqtt/ihc2mqtt.py" /opt/ihc2mqtt/
chmod +x /opt/ihc2mqtt/ihc2mqtt.py

if [ ! -f /opt/ihc2mqtt/config.yaml ]; then
    cp "$SCRIPT_DIR/ihc2mqtt/config.yaml" /opt/ihc2mqtt/
    echo "  Copied default config.yaml — EDIT THIS before starting!"
    echo "  Set your MQTT broker IP, username, password, and I/O mappings."
else
    echo "  config.yaml already exists at /opt/ihc2mqtt/ — not overwriting."
fi

# ── 7. Install systemd services ──────────────────────────────────────────
echo "[8/8] Installing systemd services..."

# Update service files with current username
sed "s/User=pi/User=$USER/" "$SCRIPT_DIR/systemd/ihcserver.service" | sudo tee /etc/systemd/system/ihcserver.service > /dev/null
sed "s/User=pi/User=$USER/" "$SCRIPT_DIR/systemd/ihc2mqtt.service" | sudo tee /etc/systemd/system/ihc2mqtt.service > /dev/null

sudo systemctl daemon-reload
sudo systemctl enable ihcserver ihc2mqtt

echo ""
echo "=== Setup complete! ==="
echo ""
echo "Next steps:"
echo "  1. Verify your RS485 adapter is detected:  ls -la /dev/ttyIHC"
echo "  2. Enable your IHC modules in:             sudo nano /etc/ihcserver.cfg"
echo "     (set moduleState to true for each active module)"
echo "  3. Edit MQTT and I/O mapping:              nano /opt/ihc2mqtt/config.yaml"
echo "  4. Test ihcserver:                          /opt/ihcserver/ihcserver"
echo "     (query API in another terminal:          curl -s http://localhost:8081/ihcrequest -d '{\"type\":\"getAll\"}')"
echo "  5. Start the services:                      sudo systemctl start ihcserver ihc2mqtt"
echo "  6. Check logs:                              journalctl -u ihcserver -f"
echo "                                              journalctl -u ihc2mqtt -f"
echo ""
echo "RS485 wiring: Waveshare A -> IHC (-), Waveshare B -> IHC (+), GND -> GND"
echo ""
echo "NOTE: Log out and back in for the dialout group change to take effect."
