#!/usr/bin/env python3
"""Dump the structure of the iAqualink login response with sensitive
fields redacted, so we can plan the MQTT auth flow.

Specifically we want to see what's inside `cognitoPool` and `credentials`
(which could contain temporary AWS AccessKeyId/SecretKey/SessionToken or
just pointers to a Cognito Identity Pool we then federate with).

Usage:
    python3 dump_auth_shape.py --email you@example.com --password 'pw' \\
        --out auth_shape.json
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from typing import Any

IAQUALINK_API_KEY = "EOOEMOW4YR6QNB07"
LOGIN_URL = "https://prod.zodiac-io.com/users/v1/login"
USER_AGENT = "iAquaLink/7.3.1 (Linux; Android 14)"


def _redact(obj: Any, path: str = "") -> Any:
    """Recursively walk obj. For scalar leaves, replace the value with a
    placeholder that conveys type and length but not content; preserve
    structural identity (keys, nesting) exactly."""
    if isinstance(obj, dict):
        return {k: _redact(v, f"{path}.{k}") for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(v, f"{path}[{i}]") for i, v in enumerate(obj)]
    # Leaves
    if isinstance(obj, str):
        # Preserve a handful of non-sensitive scalars verbatim so we can
        # see them. Anything that looks like a token/credential is masked.
        s = obj
        # Let short enum-y values through (e.g. "Bearer", "us-east-1").
        if len(s) <= 24 and not any(c.isdigit() for c in s[-8:]):
            return s
        return f"<str len={len(s)}>"
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, (int, float)):
        # Timestamps, expiries etc. — keep, they're harmless
        return obj
    return f"<{type(obj).__name__}>"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--email", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--out", default="auth_shape.json")
    args = p.parse_args()

    req = urllib.request.Request(
        LOGIN_URL,
        data=json.dumps({
            "apikey": IAQUALINK_API_KEY,
            "email": args.email,
            "password": args.password,
        }).encode(),
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            body = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SystemExit(f"login failed ({e.code}): {e.read()!r}")

    # Keep only the fields we're interested in for MQTT / AWS auth planning.
    keep_whole = {"cognitoPool", "credentials", "userPoolOAuth"}
    meta_keys = ("id", "role", "username")

    shape: dict[str, Any] = {
        "meta": {k: body.get(k) for k in meta_keys},
        "top_level_keys": sorted(body.keys()),
    }
    for k in keep_whole:
        if k in body:
            shape[k] = _redact(body[k], path=k)

    # Inform what we saw at a glance
    print("Top-level login keys:", shape["top_level_keys"], file=sys.stderr)
    for k in keep_whole:
        if k in shape:
            sub = shape[k]
            sub_keys = sorted(sub) if isinstance(sub, dict) else type(sub).__name__
            print(f"  {k}: {sub_keys}", file=sys.stderr)
        else:
            print(f"  {k}: <missing>", file=sys.stderr)

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(shape, fh, indent=2, sort_keys=True)
    print(f"\nWrote {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
