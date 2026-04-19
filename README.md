# IHC Visual Controller RS485 to Home Assistant Bridge

Bridge an **LK IHC Visual Controller** (128 I/O, model 120B1202) to **Home Assistant** via MQTT, using a Raspberry Pi Zero 2 W and a Waveshare USB-to-RS485 adapter.

This project was created because the older IHC Visual controllers only have an RS485 interface — no Ethernet port — so the standard Home Assistant IHC integration (which relies on the IP-based controller) does not work.

## Architecture

```
IHC Controller ←── RS485 ──→ Raspberry Pi Zero 2 W          Home Assistant
                              ┌─────────────┐                ┌──────────────┐
                              │ ihcserver    │                │              │
   /dev/ttyIHC ─────────────→ │ (C++ daemon) │                │  Mosquitto   │
                              │ port 8081    │                │  Add-on      │
                              └──────┬───────┘                │  (MQTT       │
                                     │ WebSocket              │   Broker)    │
                              ┌──────▼───────┐   MQTT pub/sub │              │
                              │ ihc2mqtt     │ ──────────────► │  MQTT        │
                              │ (Python 3)   │                │  Integration │
                              └──────────────┘                └──────────────┘
```

**[ihcserver](https://github.com/skumlos/ihcserver)** (C++) sits on the RS485 bus, decodes the proprietary IHC protocol, and exposes all I/O states via a JSON HTTP + WebSocket API on port 8081.

**ihc2mqtt** (Python 3, included in this repo) connects to ihcserver's WebSocket, receives real-time state changes, and publishes them to an MQTT broker with **Home Assistant auto-discovery**. All inputs and outputs appear automatically as entities in HA — no manual YAML needed.

## Hardware

| Component | Model | Notes |
|-----------|-------|-------|
| Controller | LK IHC Visual Controller 128 I/O (120B1202) | RS485-only, no Ethernet |
| Host | Raspberry Pi Zero 2 W | 512 MB RAM, runs bridge only |
| RS485 Adapter | Waveshare Industrial USB to RS485 | FT232RNL + SP485EEN chips |

## RS485 Wiring

### Correct Wiring (IMPORTANT)

The Waveshare adapter (SP485EEN) follows the **TIA/EIA-485 standard** where A = non-inverting (LOW at idle). The IHC controller labels by voltage (+ = HIGH at idle). This means the **labels appear crossed**, but you are connecting the same electrical signals:

| Waveshare Terminal | IHC Controller Terminal | Explanation |
|--------------------|------------------------|-------------|
| **A** | **−** (RS485−) | Both are the idle-LOW line |
| **B** | **+** (RS485+) | Both are the idle-HIGH line |
| **GND** | **GND** | Common ground reference |

**Do NOT wire A→+ and B→−. That will invert the signal and nothing will work.**

### Cable and Termination

- Use **twisted pair cable** (e.g., one pair from a Cat5/Cat6 cable) for A and B.
- Connect GND as a separate wire.
- **Termination**: If your Waveshare adapter has a 120 Ohm termination jumper, enable it. If not (some models don't have one), it usually works fine without it for short runs under 10-15 meters.
- If you get no data at all, **swap A and B** — despite the research above, some adapter batches may label differently. Swapping RS485 lines causes no damage.

### Where to Connect on the IHC Controller

Connect to the RS485 port that was used for external communication (e.g., IHC Voice modem, PC connection). This is NOT the internal module bus, but the dedicated RS485 PC/modem port on the controller board. Check your IHC installation manual for the exact terminal position.

## IHC RS485 Protocol

| Parameter | Value |
|-----------|-------|
| **Baud rate** | **19200** bps |
| Data bits | 8 |
| Parity | None |
| Stop bits | 1 |
| Flow control | None |

The protocol is proprietary (LK / Schneider Electric) but has been fully reverse-engineered by the open-source community.

**Packet format:**
```
[STX 0x02] [Receiver ID] [Command] [Data...] [ETB 0x17] [CRC]
```

- CRC = lower 8 bits of the sum of all bytes (STX through ETB inclusive)
- Receiver IDs: `0x12` = IHC controller, `0x1C`/`0x1D` = PC, `0x0A` = modem
- Key commands: `0x30` DATA_READY, `0x86` GET_INPUTS, `0x87` INP_STATE, `0x82` GET_OUTPUTS, `0x83` OUTP_STATE, `0x7A` SET_OUTPUT

**I/O addressing:**
- 8 input modules x 16 inputs each = 128 inputs max
- 16 output modules x 8 outputs each = 128 outputs max
- Physical IHC input numbers 1-8 and 11-18 are remapped by ihcserver to logical 1-16

## Installation

### Prerequisites

- Raspberry Pi Zero 2 W (or any Pi) with Raspberry Pi OS Lite (Bookworm 64-bit)
- SSH enabled, Wi-Fi configured
- The Pi must have network access to your Home Assistant instance

### Automated Setup

```bash
# Clone this repo to the Pi
git clone https://github.com/benjahj/IHC-Controller-RS485.git ~/ihc-bridge
cd ~/ihc-bridge

# Run the setup script
chmod +x setup.sh
./setup.sh
```

The setup script will:
1. Install system packages (build-essential, git, libssl-dev, python3, pip, mosquitto)
2. Install Python packages (paho-mqtt, websocket-client, pyyaml, requests)
3. Add your user to the `dialout` group (for serial port access)
4. Install the udev rule for `/dev/ttyIHC` stable symlink
5. Clone and build ihcserver (including the `utils` submodule fix)
6. Install ihc2mqtt to `/opt/ihc2mqtt/`
7. Install and enable systemd services

### Manual Setup

If you prefer to set things up manually, see the sections below.

#### 1. System Packages

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y build-essential git libssl-dev python3 python3-pip mosquitto mosquitto-clients
pip3 install paho-mqtt websocket-client pyyaml requests --break-system-packages
sudo usermod -aG dialout $USER
```

#### 2. USB-RS485 Adapter (udev rule)

The FT232RNL chip is supported natively by the `ftdi_sio` kernel module — no extra drivers needed.

```bash
# Verify adapter is detected
dmesg | grep -i ftdi
ls -la /dev/ttyUSB*

# Install stable symlink rule
sudo cp udev/99-ihc-rs485.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger

# Verify
ls -la /dev/ttyIHC   # Should symlink to ttyUSB0
```

If you have multiple FTDI adapters, edit the udev rule and add `ATTRS{serial}=="YOUR_SERIAL"` to distinguish them. Find the serial with: `udevadm info -a -n /dev/ttyUSB0 | grep serial`

#### 3. Build ihcserver

```bash
sudo mkdir -p /opt/ihcserver && sudo chown $USER:$USER /opt/ihcserver
git clone https://github.com/skumlos/ihcserver.git /opt/ihcserver

# The 'utils' submodule points to a private server and won't clone automatically.
# Clone it from the public GitHub mirror instead:
git clone https://github.com/skumlos/utils.git /opt/ihcserver/utils

# Fix C++17 compatibility (dynamic exception specifications removed in C++17):
sed -i 's/CPPFLAGS+=-g -Wall -W$/CPPFLAGS+=-g -Wall -W -std=c++14/' /opt/ihcserver/Makefile
sed -i 's/CPPFLAGS+=-g -Wall -W$/CPPFLAGS+=-g -Wall -W -std=c++14/' /opt/ihcserver/utils/Makefile

# Build
cd /opt/ihcserver && make
```

#### 4. Configure ihcserver

ihcserver uses a config file at `/etc/ihcserver.cfg`. Generate the default, then edit it:

```bash
# Generate default config (run as root, it will fail but creates the file)
sudo /opt/ihcserver/ihcserver

# Edit the config
sudo nano /etc/ihcserver.cfg
```

Key settings to change in `/etc/ihcserver.cfg`:
```json
{
    "serialDevice" : "/dev/ttyIHC",
    "webroot" : "/opt/ihcserver/webinterface",
    ...
    "variables" : [
        {
            "key" : "HTTP_PORT",
            "value" : "8081"
        }
    ]
}
```

Enable the modules that exist in your IHC system by setting `"moduleState" : true` for each active input and output module.

#### 5. Install ihc2mqtt

```bash
sudo mkdir -p /opt/ihc2mqtt && sudo chown $USER:$USER /opt/ihc2mqtt
cp ihc2mqtt/ihc2mqtt.py /opt/ihc2mqtt/
cp ihc2mqtt/config.yaml /opt/ihc2mqtt/
chmod +x /opt/ihc2mqtt/ihc2mqtt.py
```

#### 6. Install systemd services

```bash
sudo cp systemd/ihcserver.service /etc/systemd/system/
sudo cp systemd/ihc2mqtt.service /etc/systemd/system/

# IMPORTANT: Edit the service files to match your username
# Replace 'User=pi' with your actual username (e.g., 'User=your-username')
sudo nano /etc/systemd/system/ihcserver.service
sudo nano /etc/systemd/system/ihc2mqtt.service

sudo systemctl daemon-reload
sudo systemctl enable ihcserver ihc2mqtt
```

## Configuration

### ihc2mqtt config.yaml

Edit `/opt/ihc2mqtt/config.yaml` to configure the MQTT broker connection and map your IHC modules.

#### MQTT Broker Settings

```yaml
mqtt:
  host: "YOUR_HA_IP"             # Your Home Assistant IP address
  port: 1883
  username: "YOUR_MQTT_USER"
  password: "YOUR_MQTT_PASSWORD"
  client_id: "ihc2mqtt"
  base_topic: "ihc"
  discovery_prefix: "homeassistant"
```

#### Input Mapping

Map IHC input modules to Home Assistant binary sensors:

```yaml
inputs:
  - module: 1        # IHC input module number (1-8)
    io: 1            # IO number (1-16, see note below)
    name: "Front Door"
    device_class: "door"   # Optional: door, window, motion, smoke, safety, light, etc.
```

**IO number mapping:** IHC physical inputs are numbered 1-8 and 11-18. ihcserver remaps these to logical 1-16:
- Physical 1-8 = io 1-8
- Physical 11-18 = io 9-16

#### Output Mapping

Map IHC output modules to Home Assistant switches or lights:

```yaml
outputs:
  - module: 5        # IHC output module number (1-16)
    io: 1            # IO number (1-8)
    name: "Kitchen Light"
    type: "light"    # "light" or "switch"
```

#### Dimmer Modules (Output 24V)

IHC dimmer modules (e.g., Dimmer 400 UNI) use 4 outputs per channel:

| Output | Function |
|--------|----------|
| .01 | Turn On / Dim Up (primary) |
| .02 | Turn Off / Slukalt |
| .03 | Memory 1 |
| .04 | Memory 2 |

Map the primary output (io 1 or 5) as `type: "light"` and optionally map the Slukalt output as `type: "switch"`.

### Finding Your Module/IO Numbers

1. Start ihcserver: `sudo systemctl start ihcserver`
2. Query all states:
   ```bash
   curl -s http://localhost:8081/ihcrequest -d '{"type":"getAll"}' | python3 -m json.tool
   ```
3. Toggle physical switches and watch for changes:
   ```bash
   # Monitor WebSocket events in real-time
   python3 -c "
   import websocket, json
   ws = websocket.create_connection('ws://localhost:8081/ihcevents-ws')
   while True:
       msg = json.loads(ws.recv())
       if msg.get('type') == 'ping':
           ws.send(json.dumps({'type':'pong'}))
       else:
           print(msg)
   "
   ```

## Home Assistant Setup

### 1. Create MQTT User

Go to **Settings > People > Users > Add User**:
- Username: `your-mqtt-user` (must be lowercase, no spaces)
- Password: your chosen password
- Admin: No
- Local access only: Yes

### 2. Install Mosquitto Add-on (if not already installed)

Go to **Settings > Add-ons > Add-on Store**, search for **Mosquitto broker**, and install it.

### 3. Configure MQTT Integration

Go to **Settings > Devices & Services > Add Integration > MQTT**:

| Setting | Value |
|---------|-------|
| Broker | `core-mosquitto` (if using HA's Mosquitto add-on) |
| Port | `1883` |
| Username | your-mqtt-user |
| Password | your-password |
| Client ID | *(leave empty)* |
| Keep alive | `60` |
| Use a client certificate | Off |
| Broker certificate validation | Off |

### 4. Verify Entities

After ihc2mqtt connects, go to **Settings > Devices & Services > MQTT**. You should see:
- **1 device**: "IHC Controller" by "LK / Lauritz Knudsen"
- All your inputs as `binary_sensor` entities
- All your outputs as `switch` or `light` entities

### Network Requirements

The Pi and Home Assistant must be able to communicate over the network. If they are on different subnets/VLANs, you need a firewall rule allowing traffic on port **1883** (MQTT) from the Pi to the HA host.

## Systemd Services

Both services are configured to start automatically on boot and restart on failure.

```bash
# Start / stop / restart
sudo systemctl start ihcserver ihc2mqtt
sudo systemctl stop ihcserver ihc2mqtt
sudo systemctl restart ihc2mqtt

# View live logs
journalctl -u ihcserver -f
journalctl -u ihc2mqtt -f

# Check status
systemctl status ihcserver ihc2mqtt

# Enable debug logging for ihc2mqtt
sudo systemctl edit ihc2mqtt
# Add under [Service]:
#   Environment=IHC2MQTT_LOG_LEVEL=DEBUG
sudo systemctl restart ihc2mqtt
```

## Troubleshooting

### RS485 / Physical Layer

| Symptom | What to Check |
|---------|---------------|
| **No data at all** | 1. Swap A and B wires. 2. Verify adapter detected: `dmesg \| grep ftdi`. 3. Check `/dev/ttyIHC` exists. 4. Is the IHC controller powered on? 5. Is the RS485 port enabled in IHC Visual? |
| **Garbled data** | 1. Baud rate must be 19200 8N1. 2. Use twisted pair cable. 3. Check GND connection. |
| **Intermittent failures** | 1. Tighten screw terminals. 2. Add 120 Ohm termination. 3. Add bias resistors (560 Ohm pull-up on A, pull-down on B). |

### Verifying Communication Layer by Layer

```bash
# Layer 1: Is the USB adapter detected?
dmesg | grep -i ftdi
ls -la /dev/ttyIHC

# Layer 2: Is raw RS485 data arriving? (should see bytes)
stty -F /dev/ttyIHC 19200 cs8 -cstopb -parenb raw -echo
timeout 5 cat /dev/ttyIHC > /tmp/test.bin
od -A x -t x1z /tmp/test.bin
# Look for 0x02 (STX) and 0x17 (ETB) markers

# Layer 3: Is ihcserver decoding packets?
curl -s http://localhost:8081/ihcrequest -d '{"type":"getAll"}'

# Layer 4: Is MQTT publishing?
mosquitto_sub -h YOUR_HA_IP -p 1883 -u YOUR_MQTT_USER -P YOUR_MQTT_PASSWORD -t "ihc/#" -v

# Layer 5: Is HA receiving discovery?
# In HA: Developer Tools > MQTT > Subscribe to "homeassistant/#"
```

### Common Issues

| Issue | Solution |
|-------|----------|
| ihcserver won't start | Check `/etc/ihcserver.cfg` exists and has correct `serialDevice` and `HTTP_PORT`. |
| ihcserver shows no I/O states | Enable modules in `/etc/ihcserver.cfg` by setting `moduleState: true`. |
| ihc2mqtt "Connection Refused" to MQTT | Verify HA IP is reachable from Pi (`ping`). Check MQTT username/password. Check firewall between subnets. |
| Entities show "Unavailable" in HA | Check `ihc/bridge/status` topic — should be `online`. Restart ihc2mqtt if needed. |
| setOutput returns wrong state | Known ihcserver quirk — the HTTP response returns the previous state. The WebSocket event has the correct new state. |

### Build Errors

If `make` fails with "dynamic exception specifications" errors:
```bash
# Add -std=c++14 to both Makefiles
sed -i 's/CPPFLAGS+=-g -Wall -W$/CPPFLAGS+=-g -Wall -W -std=c++14/' /opt/ihcserver/Makefile
sed -i 's/CPPFLAGS+=-g -Wall -W$/CPPFLAGS+=-g -Wall -W -std=c++14/' /opt/ihcserver/utils/Makefile
make clean && make
```

If `utils/` directory is empty (submodule didn't clone):
```bash
git clone https://github.com/skumlos/utils.git /opt/ihcserver/utils
```

## Limitations

1. **Reverse-engineered protocol** — edge cases with unusual IHC module types may not be handled by ihcserver.
2. **No dimmer level control** — outputs are binary on/off only. The IHC dimmer modules use separate outputs for on/off/memory, but actual brightness level control via RS485 is not implemented.
3. **Bus contention** — sending SET_OUTPUT commands adds another master to the RS485 bus. Generally safe, but be aware if you have other active RS485 devices (IHC displays, voice modems).
4. **Pi Zero 2 W resources** — 512 MB RAM is fine for this bridge (~50 MB total). Do NOT run Home Assistant on the same Pi.
5. **No encryption** — ihcserver and MQTT are unencrypted. Keep on local LAN only.

## Access Details

A full summary of all credentials, IPs, usernames, and file paths for this installation is documented in [CREDENTIALS.md](CREDENTIALS.md).

## Project Structure

```
.
├── README.md                          # This file
├── CREDENTIALS.md                     # Access details, IPs, credentials
├── setup.sh                           # Automated installation script
├── ihc2mqtt/
│   ├── ihc2mqtt.py                    # MQTT bridge (Python 3)
│   └── config.yaml                    # I/O mapping and MQTT config template
├── systemd/
│   ├── ihcserver.service              # Systemd unit for ihcserver
│   └── ihc2mqtt.service               # Systemd unit for ihc2mqtt
└── udev/
    └── 99-ihc-rs485.rules             # Stable /dev/ttyIHC symlink
```

## How It Works

1. **ihcserver** opens `/dev/ttyIHC` at 19200 baud and listens to the IHC RS485 bus
2. The IHC controller periodically broadcasts DATA_READY packets and I/O state updates
3. ihcserver decodes these packets and maintains the current state of all modules
4. ihcserver exposes an HTTP API (`POST /ihcrequest`) and WebSocket (`/ihcevents-ws`)
5. **ihc2mqtt** connects to the WebSocket and receives real-time state change events
6. On startup, ihc2mqtt publishes MQTT discovery configs so HA auto-creates all entities
7. State changes are published to `ihc/input/{module}/{io}/state` and `ihc/output/{module}/{io}/state`
8. When HA toggles an output, it publishes to `ihc/output/{module}/{io}/set`, and ihc2mqtt sends a `setOutput` HTTP request to ihcserver, which sends the command over RS485

## Credits and References

- **[ihcserver](https://github.com/skumlos/ihcserver)** by Martin Hejnfelt — reverse-engineered the IHC RS485 protocol and built the C++ daemon
- **[ihcclient](https://github.com/priiduonu/ihcclient)** by priiduonu — reference Python client for ihcserver's WebSocket API
- **[ArduinoIHC](https://www.dingus.dk/arduinoihc/)** — Arduino/ESP8266 implementation, additional protocol reference
- **[utils](https://github.com/skumlos/utils)** by Martin Hejnfelt — utility library required by ihcserver

## License

This project (ihc2mqtt bridge, setup scripts, configuration) is provided as-is for personal use. ihcserver has its own license — see the [ihcserver repository](https://github.com/skumlos/ihcserver).
