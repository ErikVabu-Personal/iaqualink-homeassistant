#!/usr/bin/env python3
"""One-shot shadow write probe.

Sends a single POST to /devices/v1/{serial}/shadow and then polls the shadow
for 90 seconds, printing each observed change to the targeted key.

Usage (change setpoint to 29.0 °C, i.e. 290 tenths):
    python3 probe_write.py --email you@example.com --password 'pw' \\
        --serial LA22200238 --field tsp --value 290

To test the power switch instead:
    python3 probe_write.py ... --field hp --value 0      # off
    python3 probe_write.py ... --field hp --value 1      # on

To test the mode (st) field:
    python3 probe_write.py ... --field st --value 2      # smart
    python3 probe_write.py ... --field st --value 0      # boost
    python3 probe_write.py ... --field st --value 1      # silent

The script does the minimum possible change so failure modes are obvious.
It will *never* exit non-zero just because the device didn't ack; it prints
the raw HTTP response so you can see what the backend said.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

IAQUALINK_API_KEY = "EOOEMOW4YR6QNB07"
LOGIN_URL = "https://prod.zodiac-io.com/users/v1/login"
SHADOW_V1 = "https://prod.zodiac-io.com/devices/v1/{serial}/shadow"
USER_AGENT = "iAquaLink/7.3.1 (Linux; Android 14)"


def http(method, url, *, body=None, headers=None, timeout=15):
    h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        h.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.getheaders()), json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, dict(e.headers.items()), json.loads(e.read() or b"null")
        except Exception:
            return e.code, dict(e.headers.items()), {"_raw": str(e)}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--email", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--serial", required=True)
    p.add_argument("--field", required=True,
                   help="Shadow field to change (tsp, hp, st, state)")
    p.add_argument("--value", required=True,
                   help="New value (integer or string)")
    p.add_argument("--equipment-key", default="hp_0")
    p.add_argument("--duration", type=float, default=90.0,
                   help="Seconds to observe after write (default 90)")
    args = p.parse_args()

    # Try to parse value as int, fall back to string.
    try:
        new_value: int | str = int(args.value)
    except ValueError:
        new_value = args.value

    print("Logging in...", file=sys.stderr)
    code, _, body = http("POST", LOGIN_URL,
                         body={"apikey": IAQUALINK_API_KEY,
                               "email": args.email, "password": args.password})
    if code != 200:
        raise SystemExit(f"login failed ({code}): {body}")
    id_token = (body.get("userPoolOAuth") or {}).get("IdToken")
    if not id_token:
        raise SystemExit("no IdToken in login response")

    url = SHADOW_V1.format(serial=args.serial)
    hdrs = {"Authorization": f"Bearer {id_token}"}

    # 1) Read current value.
    code, _, shadow = http("GET", url, headers=hdrs)
    if code != 200:
        raise SystemExit(f"initial GET failed ({code}): {shadow}")
    hp = (((shadow.get("state") or {}).get("reported") or {})
          .get("equipment") or {}).get(args.equipment_key) or {}
    before = hp.get(args.field)
    print(f"\nBefore: {args.field} = {before!r}", file=sys.stderr)

    # 2) Build minimal desired payload.
    payload = {"state": {"desired": {
        "equipment": {args.equipment_key: {args.field: new_value}}
    }}}
    print(f"\nPOST {url}\n{json.dumps(payload, indent=2)}", file=sys.stderr)

    code, resp_headers, resp = http("POST", url, body=payload, headers=hdrs)
    print(f"\nResponse: HTTP {code}", file=sys.stderr)
    print(f"Headers: {json.dumps({k: v for k, v in resp_headers.items() if k.lower() in ('content-type','x-request-id','x-amzn-requestid','date')}, indent=2)}",
          file=sys.stderr)
    print(f"Body: {json.dumps(resp, indent=2)[:1500]}", file=sys.stderr)

    if code >= 400:
        print("\n*** Write rejected by server. No observation loop. ***",
              file=sys.stderr)
        return 1

    # 3) Poll every 5 seconds to see when (if) the reported value catches up.
    print(
        f"\nObserving reported.equipment.{args.equipment_key}.{args.field} "
        f"for {int(args.duration)}s…",
        file=sys.stderr,
    )
    started = time.time()
    last = before
    printed_desired = False
    while time.time() - started < args.duration:
        time.sleep(5)
        code, _, shadow = http("GET", url, headers=hdrs)
        if code != 200:
            continue
        reported = ((shadow.get("state") or {}).get("reported") or {})
        desired = ((shadow.get("state") or {}).get("desired") or {})
        rep_hp = (reported.get("equipment") or {}).get(args.equipment_key) or {}
        des_hp = (desired.get("equipment") or {}).get(args.equipment_key) or {}
        elapsed = int(time.time() - started)
        rep_val = rep_hp.get(args.field)
        des_val = des_hp.get(args.field)

        if not printed_desired and des_val is not None:
            print(f"[{elapsed:>3}s] desired.{args.field} = {des_val!r}",
                  file=sys.stderr)
            printed_desired = True

        if rep_val != last:
            print(f"[{elapsed:>3}s] reported.{args.field}  {last!r} -> {rep_val!r}",
                  file=sys.stderr)
            last = rep_val
            if rep_val == new_value:
                print(f"\n*** Device reported the new value after {elapsed}s. ***",
                      file=sys.stderr)
                return 0

    print(f"\n*** Reported value did not reach {new_value!r} within "
          f"{int(args.duration)}s. Last seen: {last!r} ***", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
