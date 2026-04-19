#!/usr/bin/env python3
"""
ihc2mqtt - Bridge between IHCServer and Home Assistant via MQTT.

Connects to ihcserver's WebSocket API to receive real-time I/O state changes,
and publishes them to MQTT with Home Assistant auto-discovery. Also subscribes
to MQTT command topics to control IHC outputs from Home Assistant.

Requires: paho-mqtt, websocket-client, pyyaml, requests
"""

import json
import logging
import os
import signal
import sys
import threading
import time

import paho.mqtt.client as mqtt
import requests
import websocket
import yaml

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")

log = logging.getLogger("ihc2mqtt")


def load_config(path):
    with open(path, "r") as f:
        return yaml.safe_load(f)


class IHC2MQTT:
    def __init__(self, config):
        self.config = config
        self.ihc_host = config["ihcserver"]["host"]
        self.ihc_port = config["ihcserver"]["port"]
        self.ihc_username = config["ihcserver"].get("username", "")
        self.ihc_password = config["ihcserver"].get("password", "")

        mqtt_cfg = config["mqtt"]
        self.mqtt_host = mqtt_cfg["host"]
        self.mqtt_port = mqtt_cfg.get("port", 1883)
        self.mqtt_username = mqtt_cfg.get("username", "")
        self.mqtt_password = mqtt_cfg.get("password", "")
        self.mqtt_client_id = mqtt_cfg.get("client_id", "ihc2mqtt")
        self.base_topic = mqtt_cfg.get("base_topic", "ihc")
        self.discovery_prefix = mqtt_cfg.get("discovery_prefix", "homeassistant")

        self.inputs = config.get("inputs", [])
        self.outputs = config.get("outputs", [])

        # Build lookup dicts for fast event matching
        self._input_map = {}
        for inp in self.inputs:
            key = (inp["module"], inp["io"])
            self._input_map[key] = inp

        self._output_map = {}
        for out in self.outputs:
            key = (out["module"], out["io"])
            self._output_map[key] = out

        self.mqtt_client = None
        self.ws = None
        self._running = False
        self._ws_thread = None

    # ── MQTT ──────────────────────────────────────────────────────────────

    def _on_mqtt_connect(self, client, userdata, flags, rc, properties=None):
        if rc != 0:
            log.error("MQTT connection failed with code %d", rc)
            return
        log.info("Connected to MQTT broker at %s:%d", self.mqtt_host, self.mqtt_port)
        # Subscribe to output command topics
        for out in self.outputs:
            topic = f"{self.base_topic}/output/{out['module']}/{out['io']}/set"
            client.subscribe(topic)
            log.debug("Subscribed to %s", topic)

    def _on_mqtt_message(self, client, userdata, msg):
        """Handle output commands from Home Assistant."""
        try:
            parts = msg.topic.split("/")
            # Expected: {base_topic}/output/{module}/{io}/set
            if len(parts) != 5 or parts[1] != "output" or parts[4] != "set":
                return
            module = int(parts[2])
            io_num = int(parts[3])
            payload = msg.payload.decode("utf-8").strip().upper()
            state = payload == "ON"

            log.info("HA command: output %d/%d -> %s", module, io_num, payload)
            self._set_ihc_output(module, io_num, state)
        except Exception:
            log.exception("Error handling MQTT command on %s", msg.topic)

    def _connect_mqtt(self):
        self.mqtt_client = mqtt.Client(
            client_id=self.mqtt_client_id,
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        )
        if self.mqtt_username:
            self.mqtt_client.username_pw_set(self.mqtt_username, self.mqtt_password)

        # Publish offline availability on disconnect
        avail_topic = f"{self.base_topic}/bridge/status"
        self.mqtt_client.will_set(avail_topic, "offline", retain=True)

        self.mqtt_client.on_connect = self._on_mqtt_connect
        self.mqtt_client.on_message = self._on_mqtt_message
        self.mqtt_client.connect(self.mqtt_host, self.mqtt_port, keepalive=60)
        self.mqtt_client.loop_start()

        # Mark bridge online
        self.mqtt_client.publish(avail_topic, "online", retain=True)

    # ── MQTT Discovery ────────────────────────────────────────────────────

    def _device_block(self):
        return {
            "identifiers": ["ihc_controller"],
            "name": "IHC Controller",
            "manufacturer": "LK / Lauritz Knudsen",
            "model": "IHC Visual 128 I/O (120B1202)",
        }

    def _publish_discovery(self):
        """Publish Home Assistant MQTT discovery configs for all mapped I/Os."""
        avail_topic = f"{self.base_topic}/bridge/status"

        for inp in self.inputs:
            uid = f"ihc_input_{inp['module']}_{inp['io']}"
            state_topic = f"{self.base_topic}/input/{inp['module']}/{inp['io']}/state"
            config_topic = f"{self.discovery_prefix}/binary_sensor/{uid}/config"
            payload = {
                "name": inp["name"],
                "unique_id": uid,
                "state_topic": state_topic,
                "payload_on": "ON",
                "payload_off": "OFF",
                "availability_topic": avail_topic,
                "device": self._device_block(),
            }
            if inp.get("device_class"):
                payload["device_class"] = inp["device_class"]
            self.mqtt_client.publish(config_topic, json.dumps(payload), retain=True)
            log.debug("Discovery published: %s", config_topic)

        for out in self.outputs:
            uid = f"ihc_output_{out['module']}_{out['io']}"
            state_topic = f"{self.base_topic}/output/{out['module']}/{out['io']}/state"
            cmd_topic = f"{self.base_topic}/output/{out['module']}/{out['io']}/set"
            out_type = out.get("type", "switch")
            component = "light" if out_type == "light" else "switch"
            config_topic = f"{self.discovery_prefix}/{component}/{uid}/config"
            payload = {
                "name": out["name"],
                "unique_id": uid,
                "state_topic": state_topic,
                "command_topic": cmd_topic,
                "payload_on": "ON",
                "payload_off": "OFF",
                "availability_topic": avail_topic,
                "device": self._device_block(),
            }
            self.mqtt_client.publish(config_topic, json.dumps(payload), retain=True)
            log.debug("Discovery published: %s", config_topic)

        log.info(
            "Published discovery for %d inputs and %d outputs",
            len(self.inputs),
            len(self.outputs),
        )

    # ── IHCServer HTTP API ────────────────────────────────────────────────

    def _ihc_url(self):
        return f"http://{self.ihc_host}:{self.ihc_port}/ihcrequest"

    def _ihc_auth(self):
        if self.ihc_username:
            return (self.ihc_username, self.ihc_password)
        return None

    def _get_all_states(self):
        """Fetch all current I/O states from ihcserver."""
        try:
            resp = requests.post(
                self._ihc_url(),
                json={"type": "getAll"},
                auth=self._ihc_auth(),
                timeout=10,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception:
            log.exception("Failed to fetch initial states from ihcserver")
            return None

    def _set_ihc_output(self, module, io_num, state):
        """Send a setOutput command to ihcserver."""
        try:
            resp = requests.post(
                self._ihc_url(),
                json={
                    "type": "setOutput",
                    "moduleNumber": module,
                    "ioNumber": io_num,
                    "state": state,
                },
                auth=self._ihc_auth(),
                timeout=10,
            )
            resp.raise_for_status()
            log.debug("setOutput %d/%d=%s -> HTTP %d", module, io_num, state, resp.status_code)
        except Exception:
            log.exception("Failed to set output %d/%d", module, io_num)

    def _publish_initial_states(self, data):
        """Parse getAll response and publish current states to MQTT."""
        if not data or "modules" not in data:
            return

        modules = data["modules"]

        for inp_mod in modules.get("inputModules", []):
            if not inp_mod.get("state"):
                continue
            mod_num = inp_mod["moduleNumber"]
            for inp_state in inp_mod.get("inputStates", []):
                io_num = inp_state["inputNumber"]
                key = (mod_num, io_num)
                if key in self._input_map:
                    state_str = "ON" if inp_state["inputState"] else "OFF"
                    topic = f"{self.base_topic}/input/{mod_num}/{io_num}/state"
                    self.mqtt_client.publish(topic, state_str, retain=True)

        for out_mod in modules.get("outputModules", []):
            if not out_mod.get("state"):
                continue
            mod_num = out_mod["moduleNumber"]
            for out_state in out_mod.get("outputStates", []):
                io_num = out_state["outputNumber"]
                key = (mod_num, io_num)
                if key in self._output_map:
                    state_str = "ON" if out_state["outputState"] else "OFF"
                    topic = f"{self.base_topic}/output/{mod_num}/{io_num}/state"
                    self.mqtt_client.publish(topic, state_str, retain=True)

        log.info("Published initial states to MQTT")

    # ── IHCServer WebSocket ───────────────────────────────────────────────

    def _ws_url(self):
        return f"ws://{self.ihc_host}:{self.ihc_port}/ihcevents-ws"

    def _on_ws_message(self, ws, message):
        try:
            data = json.loads(message)
            evt_type = data.get("type", "")

            if evt_type == "ping":
                ws.send(json.dumps({"type": "pong"}))
                return

            module = data.get("moduleNumber")
            io_num = data.get("ioNumber")
            state = data.get("state")

            if evt_type == "inputState":
                key = (module, io_num)
                if key in self._input_map:
                    state_str = "ON" if state else "OFF"
                    topic = f"{self.base_topic}/input/{module}/{io_num}/state"
                    self.mqtt_client.publish(topic, state_str, retain=True)
                    log.info("Input %d/%d -> %s", module, io_num, state_str)

            elif evt_type == "outputState":
                key = (module, io_num)
                if key in self._output_map:
                    state_str = "ON" if state else "OFF"
                    topic = f"{self.base_topic}/output/{module}/{io_num}/state"
                    self.mqtt_client.publish(topic, state_str, retain=True)
                    log.info("Output %d/%d -> %s", module, io_num, state_str)

            elif evt_type == "alarmState":
                topic = f"{self.base_topic}/alarm/state"
                self.mqtt_client.publish(topic, "ON" if state else "OFF", retain=True)
                log.info("Alarm -> %s", "ON" if state else "OFF")

        except Exception:
            log.exception("Error processing WebSocket message")

    def _on_ws_error(self, ws, error):
        log.error("WebSocket error: %s", error)

    def _on_ws_close(self, ws, close_status_code, close_msg):
        log.warning("WebSocket closed (code=%s, msg=%s)", close_status_code, close_msg)

    def _on_ws_open(self, ws):
        log.info("WebSocket connected to ihcserver")

    def _run_websocket(self):
        """Connect to ihcserver WebSocket with automatic reconnection."""
        while self._running:
            try:
                self.ws = websocket.WebSocketApp(
                    self._ws_url(),
                    on_message=self._on_ws_message,
                    on_error=self._on_ws_error,
                    on_close=self._on_ws_close,
                    on_open=self._on_ws_open,
                )
                self.ws.run_forever(ping_interval=0)  # ihcserver handles its own pings
            except Exception:
                log.exception("WebSocket connection failed")

            if self._running:
                log.info("Reconnecting to ihcserver in 5 seconds...")
                time.sleep(5)

    # ── Main loop ─────────────────────────────────────────────────────────

    def start(self):
        self._running = True

        # Connect to MQTT broker
        self._connect_mqtt()

        # Wait briefly for MQTT to be ready
        time.sleep(1)

        # Publish HA discovery configs
        self._publish_discovery()

        # Fetch and publish initial states
        data = self._get_all_states()
        if data:
            self._publish_initial_states(data)
        else:
            log.warning("Could not fetch initial states — will update on first events")

        # Start WebSocket listener in a thread
        self._ws_thread = threading.Thread(target=self._run_websocket, daemon=True)
        self._ws_thread.start()

        log.info("ihc2mqtt bridge is running")

    def stop(self):
        log.info("Shutting down...")
        self._running = False

        if self.ws:
            self.ws.close()

        avail_topic = f"{self.base_topic}/bridge/status"
        self.mqtt_client.publish(avail_topic, "offline", retain=True)
        time.sleep(0.5)
        self.mqtt_client.loop_stop()
        self.mqtt_client.disconnect()


def main():
    # Configure logging
    log_level = os.environ.get("IHC2MQTT_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    config = load_config(CONFIG_PATH)
    bridge = IHC2MQTT(config)

    def shutdown(signum, frame):
        bridge.stop()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    bridge.start()

    # Keep main thread alive
    try:
        while True:
            time.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        bridge.stop()


if __name__ == "__main__":
    main()
