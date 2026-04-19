#!/usr/bin/env python3
"""
iAqualink / Zodiac Z500 iQ (ZS500) shadow dumper.

Purpose:
    Log in to your iAqualink account, list all devices, and dump the raw
    "device shadow" JSON for each heat-pump-like device. Save the JSON so
    it can be used to finalize the Home Assistant integration's field map.

Usage:
    python3 dump_shadow.py --email you@example.com --password 'yourpass' \
        --out shadow_dump.json

Safe to run repeatedly. Read-only: this script does NOT send any control
commands. It only reads state.

API details (reverse-engineered from iAquaLink Android APK 7.3.1):
    Login          : POST  https://prod.zodiac-io.com/users/v1/login
    Device list    : GET   https://r-api.iaqualink.net/devices.json
                           (auth via ?api_key= & ?authentication_token=)
    Device shadow  : GET   https://prod.zodiac-io.com/devices/v2/{serial}/shadow
                           (auth via Authorization: Bearer {id_token})
    Features       : GET   https://prod.zodiac-io.com/devices/v2/{serial}/features
    System address : GET   https://prod.zodiac-io.com/devices/v2/{serial}/site
    Aux config     : GET   https://prod.zodiac-io.com/devices/v2/{serial}/systemSetup

The app also uses AWS IoT MQTT over WebSockets for live shadow push updates
(a1zi08qpbrtjyq-ats.iot.us-east-1.amazonaws.com, topics
 $aws/things/{serial}/shadow/update/accepted). The HTTP endpoint above is
simpler and sufficient for Home Assistant polling.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import urllib.request
import urllib.error


# iAquaLink hard-coded client constants (same as the app uses)
IAQUALINK_API_KEY = "EOOEMOW4YR6QNB07"  # public, long-known client key
LOGIN_URL = "https://prod.zodiac-io.com/users/v1/login"
DEVICES_URL = "https://r-api.iaqualink.net/devices.json"
SHADOW_URL = "https://prod.zodiac-io.com/devices/v2/{serial}/shadow"
FEATURES_URL = "https://prod.zodiac-io.com/devices/v2/{serial}/features"
SITE_URL = "https://prod.zodiac-io.com/devices/v2/{serial}/site"
SYSTEM_SETUP_URL = "https://prod.zodiac-io.com/devices/v2/{serial}/systemSetup"

USER_AGENT = "iAquaLink/7.3.1 (Linux; Android 14)"


def http(method: str, url: str, *, headers: dict | None = None,
         body: dict | None = None, timeout: int = 20) -> tuple[int, dict]:
    data: bytes | None = None
    h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        h.update(headers)
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read() or b"null")
        except Exception:
            payload = {"raw_error": str(e)}
        return e.code, payload


def login(email: str, password: str) -> dict:
    """Return the parsed login response (includes id, api_key,
    authentication_token, and userPoolOAuth.IdToken)."""
    code, data = http(
        "POST", LOGIN_URL,
        body={"apikey": IAQUALINK_API_KEY, "email": email, "password": password},
    )
    if code != 200:
        raise SystemExit(f"Login failed ({code}): {data}")
    return data


def list_devices(api_key: str, auth_token: str, user_id: str) -> list[dict]:
    # r-api.iaqualink.net requires all four params and a millisecond timestamp
    # close to server time (the app sends `System.currentTimeMillis()`).
    import time as _time
    ts = int(_time.time() * 1000)
    url = (
        f"{DEVICES_URL}?api_key={api_key}"
        f"&authentication_token={auth_token}"
        f"&user_id={user_id}"
        f"&timestamp={ts}"
    )
    code, data = http("GET", url)
    if code != 200:
        raise SystemExit(f"Device list failed ({code}): {data}")
    return data or []


def get_shadow(serial: str, id_token: str) -> tuple[int, Any]:
    return http(
        "GET", SHADOW_URL.format(serial=serial),
        headers={"Authorization": f"Bearer {id_token}"},
    )


def get_features(serial: str, id_token: str) -> tuple[int, Any]:
    return http(
        "GET", FEATURES_URL.format(serial=serial),
        headers={"Authorization": f"Bearer {id_token}"},
    )


def get_site(serial: str, id_token: str) -> tuple[int, Any]:
    return http(
        "GET", SITE_URL.format(serial=serial),
        headers={"Authorization": f"Bearer {id_token}"},
    )


def get_system_setup(serial: str, id_token: str) -> tuple[int, Any]:
    return http(
        "GET", SYSTEM_SETUP_URL.format(serial=serial),
        headers={"Authorization": f"Bearer {id_token}"},
    )


def looks_like_heat_pump(device: dict) -> bool:
    t = (device.get("device_type") or "").lower()
    n = (device.get("name") or "").lower()
    for hay in (t, n):
        for needle in ("hpm", "heat", "hp_", "zs500", "zs550",
                        "z500", "z550", "z400"):
            if needle in hay:
                return True
    return False


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Dump iAqualink device shadow.")
    p.add_argument("--email", required=True, help="iAqualink account email.")
    p.add_argument("--password", required=True, help="iAqualink password.")
    p.add_argument("--out", default="shadow_dump.json",
                   help="Output JSON file (default: shadow_dump.json).")
    p.add_argument("--all", action="store_true",
                   help="Dump every device, not just the heat pump.")
    p.add_argument("--redact", action="store_true",
                   help="Redact serial numbers / tokens / addresses in output.")
    args = p.parse_args(argv)

    print("Logging in...", file=sys.stderr)
    login_data = login(args.email, args.password)

    api_key = login_data.get("api_key") or IAQUALINK_API_KEY
    auth_token = login_data.get("authentication_token")
    # r-api.iaqualink.net wants the numeric user id (integer as string).
    user_id = str(login_data.get("id") or login_data.get("user_id") or "")
    id_token = (login_data.get("userPoolOAuth") or {}).get("IdToken")
    if not auth_token or not id_token:
        raise SystemExit(
            f"Login response missing expected tokens: {list(login_data.keys())}")
    if not user_id:
        raise SystemExit(
            f"Login response missing user id: {list(login_data.keys())}")

    print("Listing devices...", file=sys.stderr)
    devices = list_devices(api_key, auth_token, user_id)
    if not devices:
        raise SystemExit("No devices on account.")

    output = {"login_meta": {k: login_data[k] for k in login_data
                             if k in ("id", "email", "created_at", "role",
                                      "username", "first_name")},
              "devices": []}

    for d in devices:
        serial = d.get("serial_number") or d.get("serial") or ""
        name = d.get("name") or ""
        dtype = d.get("device_type") or ""
        hp = looks_like_heat_pump(d)
        print(
            f"  - {name!r} type={dtype} serial={serial} "
            f"(heat_pump={hp})",
            file=sys.stderr,
        )
        if not args.all and not hp:
            print(f"    skipped (use --all to include)", file=sys.stderr)
            continue
        record = {"device_meta": d}
        for label, fn in (("shadow", get_shadow),
                          ("features", get_features),
                          ("site", get_site),
                          ("system_setup", get_system_setup)):
            code, data = fn(serial, id_token)
            record[label] = {"status": code, "body": data}
        output["devices"].append(record)

    if args.redact:
        _redact(output)

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(output, fh, indent=2, sort_keys=True, default=str)
    print(f"\nWrote {args.out}", file=sys.stderr)
    return 0


def _redact(obj: Any, _depth: int = 0) -> None:
    """In-place redaction of fields that may contain PII or tokens."""
    if isinstance(obj, dict):
        for k in list(obj):
            lk = k.lower()
            if lk in {"serial_number", "serial", "authentication_token",
                      "id_token", "idtoken", "accesstoken", "refreshtoken",
                      "address", "address1", "address2", "city", "zip",
                      "postal_code", "latitude", "longitude", "mac",
                      "mac_address", "phone"}:
                obj[k] = "<redacted>"
            else:
                _redact(obj[k], _depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _redact(item, _depth + 1)


if __name__ == "__main__":
    sys.exit(main())
