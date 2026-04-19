#!/usr/bin/env python3
"""MQTT write probe for the ZS500.

Logs in to iAqualink, extracts the temporary AWS IAM credentials from the
login response, SigV4-presigns a WebSocket URL to the AWS IoT endpoint,
opens an MQTT-over-WebSocket connection, and publishes a single shadow
update patching one field. Then subscribes to the shadow update/accepted
topic to confirm the write was acknowledged.

Use this to verify that MQTT writes DO NOT cause the soft reboot that REST
writes currently cause. While it runs, watch the pump visually.

Usage (change setpoint to 29.0 °C = 290 tenths):
    python3 probe_mqtt.py --email you@example.com --password 'pw' \\
        --serial LA22200238 --field tsp --value 290

Requires paho-mqtt:
    pip install paho-mqtt
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

try:
    import paho.mqtt.client as mqtt
except ImportError:
    sys.exit("Missing dependency. Install with:  pip install paho-mqtt")

IAQUALINK_API_KEY = "EOOEMOW4YR6QNB07"
LOGIN_URL = "https://prod.zodiac-io.com/users/v1/login"
IOT_HOST = "a1zi08qpbrtjyq-ats.iot.us-east-1.amazonaws.com"
IOT_REGION = "us-east-1"
USER_AGENT = "iAquaLink/7.3.1 (Linux; Android 14)"


# ---------------------------------------------------------------------------
# Login + credentials
# ---------------------------------------------------------------------------

def login(email: str, password: str) -> dict:
    req = urllib.request.Request(
        LOGIN_URL,
        data=json.dumps({
            "apikey": IAQUALINK_API_KEY,
            "email": email, "password": password,
        }).encode(),
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


# ---------------------------------------------------------------------------
# SigV4 presigned WebSocket URL for AWS IoT Device Gateway
# ---------------------------------------------------------------------------

def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sigv4_presigned_ws_url(
    host: str, region: str,
    access_key: str, secret_key: str, session_token: str,
) -> str:
    """Presign a wss:// URL for AWS IoT Device Gateway MQTT over WebSocket.

    The canonical recipe for `iotdevicegateway` is:
        service  = "iotdevicegateway"
        method   = GET
        path     = "/mqtt"
        algorithm= "AWS4-HMAC-SHA256"
        signed_headers = "host"
        payload_hash   = hex(sha256(""))   # empty body
    Session token is appended *after* signing (per AWS docs).
    """
    service = "iotdevicegateway"
    algorithm = "AWS4-HMAC-SHA256"
    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    signed_headers = "host"

    canonical_query = urllib.parse.urlencode([
        ("X-Amz-Algorithm", algorithm),
        ("X-Amz-Credential", f"{access_key}/{credential_scope}"),
        ("X-Amz-Date", amz_date),
        ("X-Amz-Expires", "3600"),
        ("X-Amz-SignedHeaders", signed_headers),
    ])

    payload_hash = hashlib.sha256(b"").hexdigest()
    canonical_request = "\n".join([
        "GET",
        "/mqtt",
        canonical_query,
        f"host:{host}\n",
        signed_headers,
        payload_hash,
    ])

    string_to_sign = "\n".join([
        algorithm,
        amz_date,
        credential_scope,
        hashlib.sha256(canonical_request.encode()).hexdigest(),
    ])

    k_date = _hmac(("AWS4" + secret_key).encode(), date_stamp)
    k_region = _hmac(k_date, region)
    k_service = _hmac(k_region, service)
    k_signing = _hmac(k_service, "aws4_request")
    signature = hmac.new(
        k_signing, string_to_sign.encode(), hashlib.sha256,
    ).hexdigest()

    signed_query = canonical_query + f"&X-Amz-Signature={signature}"
    if session_token:
        signed_query += "&X-Amz-Security-Token=" + urllib.parse.quote(
            session_token, safe="")

    return f"wss://{host}/mqtt?{signed_query}"


# ---------------------------------------------------------------------------
# MQTT probe
# ---------------------------------------------------------------------------

class MqttProbe:
    def __init__(self, host: str, path: str, serial: str) -> None:
        self.host = host
        self.path = path
        self.serial = serial
        self._connected = threading.Event()
        self._subscribed = threading.Event()
        self._got_accept = threading.Event()
        self._got_reject = threading.Event()
        self._last_payload: dict | None = None
        self._last_error: dict | None = None
        self.client = mqtt.Client(
            client_id=f"ha-zs500-probe-{uuid.uuid4().hex[:8]}",
            clean_session=True,
            transport="websockets",
        )
        self.client.on_connect = self._on_connect
        self.client.on_subscribe = self._on_subscribe
        self.client.on_message = self._on_message
        self.client.on_disconnect = self._on_disconnect
        self.client.ws_set_options(path=path, headers={"Host": host})
        self.client.tls_set()

    # -------- callbacks --------
    def _on_connect(self, client, userdata, flags, rc):
        print(f"[MQTT] on_connect rc={rc}", file=sys.stderr)
        if rc == 0:
            self._connected.set()
            client.subscribe([
                (f"$aws/things/{self.serial}/shadow/update/accepted", 0),
                (f"$aws/things/{self.serial}/shadow/update/rejected", 0),
            ])

    def _on_subscribe(self, client, userdata, mid, granted_qos):
        print(f"[MQTT] subscribed (mid={mid} qos={granted_qos})", file=sys.stderr)
        self._subscribed.set()

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode())
        except Exception:
            payload = {"_raw": msg.payload[:400].decode(errors="replace")}
        print(f"[MQTT] {msg.topic}: {json.dumps(payload)[:400]}",
              file=sys.stderr)
        if msg.topic.endswith("/accepted"):
            self._last_payload = payload
            self._got_accept.set()
        elif msg.topic.endswith("/rejected"):
            self._last_error = payload
            self._got_reject.set()

    def _on_disconnect(self, client, userdata, rc):
        print(f"[MQTT] disconnected rc={rc}", file=sys.stderr)

    # -------- operations --------
    def connect(self, timeout: float = 15.0) -> None:
        self.client.connect(self.host, 443, keepalive=60)
        self.client.loop_start()
        if not self._connected.wait(timeout):
            raise TimeoutError("MQTT connect timed out")
        if not self._subscribed.wait(timeout):
            raise TimeoutError("MQTT subscribe timed out")

    def publish_update(self, equipment_key: str, field: str,
                        value: int | str) -> None:
        topic = f"$aws/things/{self.serial}/shadow/update"
        payload = {
            "state": {"desired": {"equipment": {equipment_key: {field: value}}}},
            "clientToken": f"probe-{uuid.uuid4().hex[:12]}",
        }
        print(f"\n[MQTT] PUBLISH {topic}", file=sys.stderr)
        print(json.dumps(payload, indent=2), file=sys.stderr)
        info = self.client.publish(topic, json.dumps(payload), qos=0)
        info.wait_for_publish(10)

    def wait_for_ack(self, timeout: float = 30.0) -> tuple[bool, dict | None]:
        """Return (accepted, payload_or_error)."""
        start = time.time()
        while time.time() - start < timeout:
            if self._got_accept.is_set():
                return True, self._last_payload
            if self._got_reject.is_set():
                return False, self._last_error
            time.sleep(0.2)
        return False, None

    def close(self) -> None:
        try:
            self.client.disconnect()
        finally:
            self.client.loop_stop()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--email", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--serial", required=True)
    p.add_argument("--field", required=True,
                   help="Shadow field in equipment.hp_0 (tsp, st, state, ...)")
    p.add_argument("--value", required=True,
                   help="New value (int or string)")
    p.add_argument("--equipment-key", default="hp_0")
    args = p.parse_args()

    # Coerce numeric values
    try:
        value: int | str = int(args.value)
    except ValueError:
        value = args.value

    print("Logging in...", file=sys.stderr)
    login_data = login(args.email, args.password)
    creds = login_data.get("credentials") or {}
    ak = creds.get("AccessKeyId")
    sk = creds.get("SecretKey")
    st = creds.get("SessionToken")
    if not (ak and sk and st):
        raise SystemExit(f"Missing AWS credentials in login: {list(creds)}")

    print(
        f"Got AWS creds (IdentityId={creds.get('IdentityId')!r}, "
        f"expires={creds.get('Expiration')!r})",
        file=sys.stderr,
    )

    url = sigv4_presigned_ws_url(IOT_HOST, IOT_REGION, ak, sk, st)
    path_qs = urllib.parse.urlparse(url).path + "?" + urllib.parse.urlparse(url).query
    print(f"Presigned URL: {url[:120]}...", file=sys.stderr)

    probe = MqttProbe(IOT_HOST, path_qs, args.serial)
    try:
        probe.connect()
        probe.publish_update(args.equipment_key, args.field, value)
        ok, data = probe.wait_for_ack(timeout=30)
        if ok:
            print("\n*** Shadow update ACCEPTED via MQTT. ***", file=sys.stderr)
            print(json.dumps(data, indent=2)[:1500], file=sys.stderr)
        else:
            print("\n*** Shadow update NOT ACCEPTED within 30s. ***",
                  file=sys.stderr)
            if data:
                print(json.dumps(data, indent=2), file=sys.stderr)
        # Give a few seconds for any follow-up topic messages.
        time.sleep(3)
    finally:
        probe.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
