#!/usr/bin/env python3
"""
Zodiac VRF Robot WebSocket probe.

Connects to the Zodiac WebSocket relay (wss://prod-socket.zodiac-io.com/devices),
subscribes to a VRF robot serial, and dumps all received state messages.

Usage:
    python3 probe_robot.py --email you@example.com --password 'yourpass'

Safe to run repeatedly. Read-only by default — use --command to send a test command.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import threading
import time
import uuid
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlencode

# pip install websocket-client
import websocket

# ─── iAqualink constants ────────────────────────────────────────────────
IAQUALINK_API_KEY = "EOOEMOW4YR6QNB07"
LOGIN_URL = "https://prod.zodiac-io.com/users/v1/login"
DEVICES_URL = "https://r-api.iaqualink.net/devices.json"
SOCKET_URL = "wss://prod-socket.zodiac-io.com/devices"
USER_AGENT = "iAquaLink/7.3.1 (Linux; Android 14)"


def login(email: str, password: str) -> dict:
    """Login and return the full response body."""
    body = json.dumps({
        "apikey": IAQUALINK_API_KEY,
        "email": email,
        "password": password,
    }).encode()
    req = Request(LOGIN_URL, data=body, headers={
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    })
    with urlopen(req) as resp:
        return json.loads(resp.read())


def list_devices(login_resp: dict) -> list[dict]:
    """List all devices on the account."""
    qs = urlencode({
        "api_key": login_resp.get("api_key", IAQUALINK_API_KEY),
        "authentication_token": login_resp.get("authentication_token", ""),
        "user_id": login_resp.get("id", ""),
        "timestamp": int(time.time() * 1000),
    })
    req = Request(f"{DEVICES_URL}?{qs}", headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })
    with urlopen(req) as resp:
        return json.loads(resp.read())


def find_robots(devices: list[dict]) -> list[dict]:
    """Filter for VRF robot devices."""
    robots = []
    for d in devices:
        dt = str(d.get("device_type", "")).lower()
        name = str(d.get("name", "")).lower()
        if dt in ("vr", "vrf", "cyc", "cyclonext", "cb") or "robot" in name or "alpha" in name:
            robots.append(d)
    return robots


def random_token() -> str:
    """Generate a random client token matching the app's format."""
    def _b64_uuid():
        u = uuid.uuid4()
        b = u.int.to_bytes(16, "big")
        return base64.b64encode(b).decode().rstrip("=")
    return _b64_uuid() + "|" + _b64_uuid()


def make_subscribe_msg(serial: str, user_id: int, namespace: str = "vr") -> str:
    """Build the subscribe JSON message."""
    return json.dumps({
        "service": "Authorization",
        "target": serial,
        "namespace": namespace,
        "version": 1,
        "action": "subscribe",
        "payload": {"userId": user_id},
    })


def make_command_msg(serial: str, user_id: int, action: str,
                     payload: dict, namespace: str = "vr") -> str:
    """Build a StateController command JSON message."""
    token = f"{user_id}|{random_token()}"
    payload["clientToken"] = token
    return json.dumps({
        "service": "StateController",
        "target": serial,
        "namespace": namespace,
        "version": 1,
        "action": action,
        "payload": payload,
    })


class RobotProbe:
    def __init__(self, id_token: str, serial: str, user_id: int,
                 namespace: str = "vr", duration: int = 60):
        self.id_token = id_token
        self.serial = serial
        self.user_id = user_id
        self.namespace = namespace
        self.duration = duration
        self.ws = None
        self.messages = []

    def on_open(self, ws):
        print(f"\n[+] WebSocket connected. Subscribing to {self.serial} (ns={self.namespace})...")
        sub = make_subscribe_msg(self.serial, self.user_id, self.namespace)
        print(f"[>] SEND: {sub[:200]}...")
        ws.send(sub)
        print(f"[*] Listening for {self.duration}s. Press Ctrl+C to stop early.\n")

    def on_message(self, ws, message):
        ts = time.strftime("%H:%M:%S")
        try:
            data = json.loads(message)
            self.messages.append(data)
            service = data.get("service", "?")
            target = data.get("target", "?")
            namespace = data.get("namespace", "?")

            print(f"[{ts}] ← service={service} target={target} ns={namespace}")

            # Pretty-print the payload
            payload = data.get("payload")
            if payload:
                print(json.dumps(payload, indent=2)[:3000])
            else:
                print(json.dumps(data, indent=2)[:3000])
            print("─" * 60)

        except json.JSONDecodeError:
            print(f"[{ts}] ← (non-JSON): {message[:200]}")

    def on_error(self, ws, error):
        print(f"[!] WebSocket error: {error}")

    def on_close(self, ws, close_status_code, close_msg):
        print(f"[*] WebSocket closed: code={close_status_code} msg={close_msg}")

    def run(self):
        self.ws = websocket.WebSocketApp(
            SOCKET_URL,
            header={"Authorization": self.id_token},
            on_open=self.on_open,
            on_message=self.on_message,
            on_error=self.on_error,
            on_close=self.on_close,
        )

        # Run in background thread with a timeout
        def _run():
            self.ws.run_forever(ping_interval=120, ping_timeout=10)

        t = threading.Thread(target=_run, daemon=True)
        t.start()
        try:
            t.join(timeout=self.duration)
        except KeyboardInterrupt:
            print("\n[*] Interrupted by user.")
        finally:
            if self.ws:
                self.ws.close()

        return self.messages


def main():
    parser = argparse.ArgumentParser(description="Zodiac VRF robot WebSocket probe")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--serial", default=None,
                        help="Robot serial. If omitted, auto-detect from device list.")
    parser.add_argument("--namespace", default="vr",
                        help="Socket namespace (default: vr)")
    parser.add_argument("--duration", type=int, default=60,
                        help="How long to listen (seconds, default 60)")
    parser.add_argument("--out", default="robot_state.json",
                        help="Output file for captured messages")
    parser.add_argument("--command", default=None,
                        help='Send a command, e.g. \'setCleanerState:{"state":1}\'')
    args = parser.parse_args()

    # 1. Login
    print("[*] Logging in...")
    login_resp = login(args.email, args.password)
    user_id = int(login_resp.get("id", 0))
    pool = login_resp.get("userPoolOAuth", {})
    id_token = pool.get("IdToken", "")
    print(f"[+] Logged in as user_id={user_id}")

    # 2. List devices and find robots
    print("[*] Fetching device list...")
    devices = list_devices(login_resp)
    print(f"[+] Found {len(devices)} device(s):")
    for d in devices:
        sn = d.get("serial_number") or d.get("serial", "?")
        dt = d.get("device_type", "?")
        name = d.get("name", "?")
        print(f"    {name} type={dt} serial={sn}")

    robots = find_robots(devices)
    if not robots:
        print("[!] No robot devices found. All devices:")
        for d in devices:
            print(f"    {json.dumps(d, indent=2)}")
        print("\nYou can specify a serial manually with --serial")
        sys.exit(1)

    serial = args.serial
    namespace = args.namespace  # always respect user's choice
    if not serial:
        robot = robots[0]
        serial = robot.get("serial_number") or robot.get("serial")
        dt = robot.get("device_type", "vr")
        print(f"\n[+] Auto-selected robot: {robot.get('name', '?')} serial={serial} type={dt}")
    else:
        print(f"\n[+] Using serial={serial}")
    print(f"[+] Namespace: {namespace}")

    # 3. Connect WebSocket and subscribe
    probe = RobotProbe(id_token, serial, user_id, namespace, args.duration)
    messages = probe.run()

    # 4. Save results
    if messages:
        with open(args.out, "w") as f:
            json.dump(messages, f, indent=2)
        print(f"\n[+] Saved {len(messages)} message(s) to {args.out}")

        # Extract and display key robot state if available
        for msg in messages:
            service = msg.get("service", "")
            payload = msg.get("payload", {})
            if service == "Authorization" and isinstance(payload, dict):
                robot_data = payload.get("robot", {})
                if robot_data:
                    state = robot_data.get("state", {})
                    reported = state.get("reported", {}) if isinstance(state, dict) else {}
                    equipment = reported.get("equipment", {})
                    robot = equipment.get("robot", {})
                    cyclo = equipment.get("cycloNextRobot", {})

                    print("\n" + "=" * 60)
                    print("ROBOT STATE SUMMARY")
                    print("=" * 60)

                    target = robot or cyclo
                    if target:
                        for key in ("state", "mode", "prCyc", "cycle", "canister",
                                    "errorState", "errorCode", "vr", "equipmentId",
                                    "direction", "liftControl", "rmt_ctrl",
                                    "totalHours", "totRunTime", "stepper",
                                    "firstSmrtFlag", "firstSmartFlag",
                                    "water", "pressure",
                                    "durations", "sensors", "customCyc",
                                    "errors"):
                            if key in target:
                                print(f"  {key}: {target[key]}")

                        # Print schedule configs
                        for i in range(7):
                            en = target.get(f"schConf{i}Enable")
                            if en is not None:
                                h = target.get(f"schConf{i}Hour", "?")
                                m = target.get(f"schConf{i}Min", "?")
                                prt = target.get(f"schConf{i}Prt") or target.get(f"schConf{i}Mode", "?")
                                wd = target.get(f"schConf{i}WDay", "?")
                                print(f"  schedule[{i}]: enable={en} time={h}:{m} mode={prt} wday={wd}")

                    print(f"\n  reported.vr: {reported.get('vr', '?')}")
                    print(f"  reported.dt: {reported.get('dt', '?')}")
                    print(f"  reported.sn: {reported.get('sn', '?')}")
                    print("=" * 60)
    else:
        print("\n[!] No messages received. The robot may be offline or the namespace may be wrong.")
        print("    Try with --namespace cyclonext or --namespace vr")


if __name__ == "__main__":
    main()
