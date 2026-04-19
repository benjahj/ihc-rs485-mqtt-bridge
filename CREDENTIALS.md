# Project Access Details — Template

Fill in this file with your own values after installation.

---

## Raspberry Pi (IHC Bridge)

| | |
|---|---|
| **Hostname** | `your-pi-hostname` |
| **IP Address** | `YOUR_PI_IP` |
| **Username** | `your-username` |
| **SSH** | `ssh your-username@YOUR_PI_IP` |

---

## Home Assistant

| | |
|---|---|
| **IP Address** | `YOUR_HA_IP` |
| **Port** | `8123` |
| **Web UI** | `http://YOUR_HA_IP:8123` |

---

## MQTT Broker (Mosquitto Add-on on Home Assistant)

| | |
|---|---|
| **Host** | `YOUR_HA_IP` |
| **Port** | `1883` |
| **Username** | `YOUR_MQTT_USER` |
| **Password** | `YOUR_MQTT_PASSWORD` |

> Set these values in `/opt/ihc2mqtt/config.yaml` on the Pi.

---

## ihcserver Web API (on Pi)

| | |
|---|---|
| **URL** | `http://YOUR_PI_IP:8081` |
| **API endpoint** | `http://YOUR_PI_IP:8081/ihcrequest` |
| **WebSocket** | `ws://YOUR_PI_IP:8081/ihcevents-ws` |

No authentication required (local network only).

---

## Key File Paths on Pi

| File | Path |
|------|------|
| ihcserver binary | `/opt/ihcserver/ihcserver` |
| ihcserver config | `/etc/ihcserver.cfg` |
| ihc2mqtt script | `/opt/ihc2mqtt/ihc2mqtt.py` |
| ihc2mqtt config | `/opt/ihc2mqtt/config.yaml` |
| RS485 serial device | `/dev/ttyIHC` to `/dev/ttyUSB0` |
| udev rule | `/etc/udev/rules.d/99-ihc-rs485.rules` |
| ihcserver service | `/etc/systemd/system/ihcserver.service` |
| ihc2mqtt service | `/etc/systemd/system/ihc2mqtt.service` |

---

## Quick Reference Commands

```bash
# SSH to Pi
ssh your-username@YOUR_PI_IP

# View live logs on Pi
journalctl -u ihcserver -f
journalctl -u ihc2mqtt -f

# Check service status
systemctl status ihcserver ihc2mqtt

# Query all IHC I/O states
curl -s http://localhost:8081/ihcrequest -d '{"type":"getAll"}' | python3 -m json.tool

# Monitor MQTT messages from another machine
mosquitto_sub -h YOUR_HA_IP -p 1883 -u YOUR_MQTT_USER -P YOUR_MQTT_PASSWORD -t "ihc/#" -v

# Restart bridge after config change
sudo systemctl restart ihc2mqtt
```
