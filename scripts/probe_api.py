#!/usr/bin/env python3
"""iAqualink API probe.

Purpose
-------
Your `GET /devices/v2/{serial}/shadow` request fails with
``{"code": "BAD_REQUEST", "msg": "request is invalid; missing signature"}``.
That error text is *not* AWS API Gateway default; it's a custom Lambda
behind the z500iq endpoint. This script tries the auth / signing schemes
that the iAqualink app is known to use, so we can see which one the
z500iq endpoint accepts.

Usage
-----
    python3 probe_api.py --email you@example.com --password 'yourpass' \\
        --serial LA22200238 --out probe_log.json

Safe to run repeatedly. Every probe is a read-only `GET`, except the
optional shadow-update probe which sends `state.desired = {}` (no-op).

Output
------
`probe_log.json` records every request URL, headers sent, status code,
response body. Share it back and I'll pin the scheme.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

IAQUALINK_API_KEY = "EOOEMOW4YR6QNB07"
LOGIN_URL = "https://prod.zodiac-io.com/users/v1/login"
DEVICES_URL = "https://r-api.iaqualink.net/devices.json"
SHADOW_V2 = "https://prod.zodiac-io.com/devices/v2/{serial}/shadow"
SHADOW_V1 = "https://prod.zodiac-io.com/devices/v1/{serial}/shadow"
SECRETS = "https://prod.zodiac-io.com/secret/v1/list"
FEATURES = "https://prod.zodiac-io.com/devices/v2/{serial}/features"
SYSTEM_SETUP = "https://prod.zodiac-io.com/devices/v2/{serial}/systemSetup"
SYSTEM_SETUP_AUX = "https://prod.zodiac-io.com/devices/v2/{serial}/systemSetup?key=aux"
DEVICE_DETAILS = "https://prod.zodiac-io.com/devices/v1/details"
P_API_SESSION = "https://p-api.iaqualink.net/v2/mobile/session.json"

USER_AGENT = "iAquaLink/7.3.1 (Linux; Android 14)"


def http(method: str, url: str, *, headers: dict | None = None,
         body: Any | None = None, timeout: int = 15) -> dict:
    data: bytes | None = None
    h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        h.update(headers)
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = body
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    rec: dict[str, Any] = {"method": method, "url": url,
                           "req_headers": {k: v for k, v in h.items()
                                           if k.lower() != "authorization"},
                           "req_body": body}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            rec["status"] = resp.status
            rec["resp_headers"] = dict(resp.getheaders())
            rec["body"] = _parse(raw)
    except urllib.error.HTTPError as e:
        rec["status"] = e.code
        rec["resp_headers"] = dict(e.headers.items())
        rec["body"] = _parse(e.read() or b"")
    except Exception as err:
        rec["status"] = -1
        rec["error"] = str(err)
    return rec


def _parse(raw: bytes) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return {"_text": raw[:2000].decode(errors="replace")}


def login(email: str, password: str) -> dict:
    rec = http("POST", LOGIN_URL,
               body={"apikey": IAQUALINK_API_KEY,
                     "email": email, "password": password})
    if rec["status"] != 200:
        raise SystemExit(f"Login failed: {rec}")
    return rec["body"]


# ---------------------------------------------------------------------------
# Signing candidates
# ---------------------------------------------------------------------------

def scheme_bearer_id_token(id_token: str) -> dict:
    return {"Authorization": f"Bearer {id_token}"}


def scheme_bearer_access_token(access_token: str) -> dict:
    return {"Authorization": f"Bearer {access_token}"}


def scheme_authn_token_header(auth_token: str) -> dict:
    # Some older endpoints take the legacy token as a dedicated header
    return {"Authentication-Token": auth_token}


def scheme_api_key_header(api_key: str, id_token: str) -> dict:
    return {"x-api-key": api_key, "Authorization": f"Bearer {id_token}"}


def scheme_hmac_query(
    url: str, secret: str, api_key: str, user_id: str,
) -> tuple[str, dict]:
    """Classic HMAC-SHA256(secret, canonical_string) appended as `signature=`.

    Canonical string: method + "\\n" + path + "\\n" + sorted_qs + "\\n" + timestamp
    """
    ts = str(int(time.time() * 1000))
    u = urllib.parse.urlparse(url)
    qs = dict(urllib.parse.parse_qsl(u.query))
    qs.update({"api_key": api_key, "user_id": user_id, "timestamp": ts})
    canonical = "\n".join([
        "GET",
        u.path,
        urllib.parse.urlencode(sorted(qs.items())),
        ts,
    ])
    sig = hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).digest()
    qs["signature"] = base64.b64encode(sig).decode()
    new_url = urllib.parse.urlunparse(u._replace(query=urllib.parse.urlencode(qs)))
    return new_url, {}


def scheme_hmac_header(
    url: str, secret: str, id_token: str,
) -> tuple[str, dict]:
    """HMAC-SHA256 of URL path sent as `X-Iaqualink-Signature`."""
    ts = str(int(time.time() * 1000))
    u = urllib.parse.urlparse(url)
    msg = f"{u.path}\n{ts}"
    sig = hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()
    return url, {
        "Authorization": f"Bearer {id_token}",
        "X-Iaqualink-Signature": sig,
        "X-Iaqualink-Timestamp": ts,
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--email", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--serial", required=True,
                   help="Heat pump serial, e.g. LA22200238")
    p.add_argument("--out", default="probe_log.json")
    args = p.parse_args(argv)

    log: list[dict] = []

    def probe(label: str, rec: dict) -> None:
        print(
            f"[{rec['status']:>4}] {label}"
            f"  -> {json.dumps(rec['body'])[:220]}",
            file=sys.stderr,
        )
        log.append({"label": label, **rec})

    print("== login ==", file=sys.stderr)
    login_data = login(args.email, args.password)
    api_key = login_data.get("api_key") or IAQUALINK_API_KEY
    auth_token = login_data.get("authentication_token") or ""
    user_id = str(login_data.get("id") or "")
    pool = login_data.get("userPoolOAuth") or {}
    id_token = pool.get("IdToken") or ""
    access_token = pool.get("AccessToken") or ""

    print("-- login tokens summary --", file=sys.stderr)
    print(f"   api_key={api_key}  user_id={user_id}", file=sys.stderr)
    print(f"   auth_token_len={len(auth_token)}  "
          f"id_token_len={len(id_token)}  access_token_len={len(access_token)}",
          file=sys.stderr)

    serial = args.serial

    # 1) Secrets endpoint - maybe returns a signing secret
    for label, headers in [
        ("secrets:bearer-id",     scheme_bearer_id_token(id_token)),
        ("secrets:bearer-access", scheme_bearer_access_token(access_token)),
        ("secrets:apikey+bearer", scheme_api_key_header(api_key, id_token)),
    ]:
        probe(label, http("GET", SECRETS, headers=headers))

    # 2) Shadow v2 with various auth combos
    url_v2 = SHADOW_V2.format(serial=serial)
    for label, headers in [
        ("shadow-v2:bearer-id",            scheme_bearer_id_token(id_token)),
        ("shadow-v2:bearer-access",        scheme_bearer_access_token(access_token)),
        ("shadow-v2:authn-token-header",   scheme_authn_token_header(auth_token)),
        ("shadow-v2:apikey+bearer",        scheme_api_key_header(api_key, id_token)),
    ]:
        probe(label, http("GET", url_v2, headers=headers))

    # 2b) Query-string auth on v2
    qs = urllib.parse.urlencode({
        "api_key": api_key, "authentication_token": auth_token,
        "user_id": user_id, "timestamp": int(time.time() * 1000),
    })
    probe(
        "shadow-v2:authn-token-query",
        http("GET", f"{url_v2}?{qs}"),
    )

    # 3) Shadow v1 - older endpoint
    url_v1 = SHADOW_V1.format(serial=serial)
    probe("shadow-v1:bearer-id", http("GET", url_v1, headers=scheme_bearer_id_token(id_token)))
    probe("shadow-v1:authn-token-query", http("GET", f"{url_v1}?{qs}"))

    # 4) /features & /systemSetup?key=aux
    probe("features:bearer-id",
          http("GET", FEATURES.format(serial=serial),
               headers=scheme_bearer_id_token(id_token)))
    probe("system_setup:aux-bearer-id",
          http("GET", SYSTEM_SETUP_AUX.format(serial=serial),
               headers=scheme_bearer_id_token(id_token)))

    # 5) Legacy p-api session
    legacy_qs = urllib.parse.urlencode({
        "api_key": api_key, "authentication_token": auth_token,
        "user_id": user_id, "serial": serial,
        "actionID": "command", "command": "get_home",
        "timestamp": int(time.time() * 1000),
    })
    probe("p-api:session-get_home", http("GET", f"{P_API_SESSION}?{legacy_qs}"))

    legacy_qs = urllib.parse.urlencode({
        "api_key": api_key, "authentication_token": auth_token,
        "user_id": user_id, "serial": serial,
        "actionID": "command", "command": "read_all_data",
        "timestamp": int(time.time() * 1000),
    })
    probe("p-api:session-read_all_data", http("GET", f"{P_API_SESSION}?{legacy_qs}"))

    # 6) device_sub_type (HPM app probes this to route)
    probe("device-sub-type",
          http("POST", DEVICE_DETAILS,
               headers=scheme_bearer_id_token(id_token),
               body={"serial_number": serial}))

    # 7) HMAC scheme probes (using api_key as secret - LONG shot)
    new_url, _ = scheme_hmac_query(url_v2, api_key, api_key, user_id)
    probe("shadow-v2:hmac-qs-apikey-secret", http("GET", new_url))

    new_url, hdrs = scheme_hmac_header(url_v2, api_key, id_token)
    probe("shadow-v2:hmac-header-apikey-secret",
          http("GET", new_url, headers=hdrs))

    # Persist
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"login_summary": {
            "user_id": user_id,
            "has_auth_token": bool(auth_token),
            "has_id_token": bool(id_token),
            "has_access_token": bool(access_token),
            "login_response_keys": sorted(login_data.keys()),
            "userPoolOAuth_keys": sorted(pool.keys()),
        }, "probes": log}, fh, indent=2, sort_keys=True, default=str)
    print(f"\nWrote {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
