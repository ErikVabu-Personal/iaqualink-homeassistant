#!/usr/bin/env python3
"""Poll the shadow every few seconds and print what changes.

Usage:
    python3 watch_shadow.py --email you@example.com --password 'pw' \\
        --serial LA22200238 --interval 5 --duration 180

While it's running, change the mode / setpoint / power in the iAqualink
mobile app. Every detected change is printed as:

    [+7s] status  2 -> 0        # key 'status' changed from 2 to 0

Also includes the `desired` branch of the shadow if present - useful to
see when the app queues a change vs. when the device acknowledges it.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

IAQUALINK_API_KEY = "EOOEMOW4YR6QNB07"
LOGIN_URL = "https://prod.zodiac-io.com/users/v1/login"
SHADOW_V1 = "https://prod.zodiac-io.com/devices/v1/{serial}/shadow"
USER_AGENT = "iAquaLink/7.3.1 (Linux; Android 14)"


def http(method: str, url: str, *, body=None, headers=None, timeout: int = 12):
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
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except Exception:
            return e.code, {"_raw": str(e)}


def flat(obj, prefix: str = "") -> dict[str, object]:
    """Flatten nested dict into dotted-path dict for easy diffing."""
    out: dict[str, object] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, (dict, list)):
                out.update(flat(v, p))
            else:
                out[p] = v
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            p = f"{prefix}[{i}]"
            if isinstance(v, (dict, list)):
                out.update(flat(v, p))
            else:
                out[p] = v
    return out


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--email", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--serial", required=True)
    p.add_argument("--interval", type=float, default=5.0,
                   help="Poll interval in seconds (default 5)")
    p.add_argument("--duration", type=float, default=180.0,
                   help="Total runtime in seconds (default 180)")
    p.add_argument("--out", default="watch_shadow.log",
                   help="Append a full JSON snapshot of every change here")
    args = p.parse_args()

    print("Logging in...", file=sys.stderr)
    code, body = http("POST", LOGIN_URL,
                      body={"apikey": IAQUALINK_API_KEY,
                            "email": args.email, "password": args.password})
    if code != 200:
        raise SystemExit(f"login failed ({code}): {body}")
    id_token = (body.get("userPoolOAuth") or {}).get("IdToken")
    if not id_token:
        raise SystemExit("no IdToken in login response")

    url = SHADOW_V1.format(serial=args.serial)
    hdrs = {"Authorization": f"Bearer {id_token}"}

    prev_flat: dict[str, object] = {}
    prev_full: dict = {}
    started = time.time()
    snap_log = open(args.out, "w", encoding="utf-8")
    snap_log.write("# Full shadow snapshots on every detected change.\n")

    print(
        f"Polling every {args.interval}s for {args.duration}s.  "
        "Go change things in the mobile app now.",
        file=sys.stderr,
    )

    iteration = 0
    while time.time() - started < args.duration:
        iteration += 1
        code, shadow = http("GET", url, headers=hdrs)
        elapsed = int(time.time() - started)
        if code != 200:
            print(f"[{elapsed:>4}s] poll error {code}: {shadow}", file=sys.stderr)
            time.sleep(args.interval)
            continue

        cur = flat(shadow)

        if iteration == 1:
            # baseline
            interesting = {k: v for k, v in cur.items() if _is_interesting(k)}
            print(f"[{elapsed:>4}s] baseline ({len(interesting)} interesting keys):",
                  file=sys.stderr)
            for k in sorted(interesting):
                print(f"         {k} = {interesting[k]}", file=sys.stderr)
        else:
            changed = {
                k: (prev_flat.get(k), cur.get(k))
                for k in set(prev_flat) | set(cur)
                if prev_flat.get(k) != cur.get(k)
                and _is_interesting(k)
            }
            if changed:
                print(f"[{elapsed:>4}s] {len(changed)} change(s):",
                      file=sys.stderr)
                for k in sorted(changed):
                    old, new = changed[k]
                    print(f"         {k}  {old} -> {new}", file=sys.stderr)
                snap_log.write(
                    f"\n=== t={elapsed}s ===\n"
                    + json.dumps(shadow, indent=2, sort_keys=True)
                    + "\n"
                )
                snap_log.flush()

        prev_flat = cur
        prev_full = shadow
        time.sleep(args.interval)

    snap_log.close()
    print(f"Done. Full change snapshots appended to {args.out}",
          file=sys.stderr)
    return 0


# Fields that jitter every poll (timestamps, jitter-y sensors) - ignore
# them so we can see the fields that actually change with user actions.
_IGNORE_EXACT = {
    "ts",
    "state.reported.aws.timestamp",
    "state.reported.aws.session_id",
}
_IGNORE_SUBSTR = (
    ".debug.",           # debug/stack stats jitter
    ".ip",                # can change, not useful
    ".rssi",              # WiFi signal jitter
)


def _is_interesting(key: str) -> bool:
    if key in _IGNORE_EXACT:
        return False
    for s in _IGNORE_SUBSTR:
        if s in key:
            return False
    return True


if __name__ == "__main__":
    sys.exit(main())
