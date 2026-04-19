"""Thin async client for the iAqualink cloud REST API.

Used only for login and device enumeration now — the shadow read/write
transport has moved to AWS IoT MQTT (see mqtt_client.py). The login
response still carries both the Cognito IdToken (for any residual REST
calls) and the temporary AWS STS credentials that the MQTT client uses
to sign its WebSocket handshake.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
from urllib.parse import urlencode

import aiohttp

from .const import (
    DEVICES_URL,
    IAQUALINK_API_KEY,
    LOGIN_URL,
    REFRESH_URL,
    USER_AGENT,
)

_LOGGER = logging.getLogger(__name__)


class IAqualinkAuthError(Exception):
    """Login credentials rejected."""


class IAqualinkApiError(Exception):
    """Generic API failure (network / HTTP / parse)."""


class IAqualinkClient:
    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._s = session
        self._email: str | None = None
        self._password: str | None = None

        self._api_key: str = IAQUALINK_API_KEY
        self._auth_token: str | None = None
        self._id_token: str | None = None
        self._refresh_token: str | None = None
        self._user_id: str | None = None

        # AWS STS credentials returned alongside the Cognito tokens.
        self._aws_credentials: dict[str, str] | None = None

        self._id_token_expiry: float = 0.0
        self._login_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Public properties
    # ------------------------------------------------------------------
    @property
    def user_id(self) -> str | None:
        return self._user_id

    @property
    def id_token(self) -> str | None:
        return self._id_token

    @property
    def id_token_expiry(self) -> float:
        return self._id_token_expiry

    @property
    def aws_credentials(self) -> dict[str, str] | None:
        """Temporary AWS IAM credentials for AWS IoT access.

        Keys: AccessKeyId, SecretKey, SessionToken, Expiration, IdentityId.
        """
        return self._aws_credentials

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------
    async def login(self, email: str, password: str) -> None:
        async with self._login_lock:
            self._email = email
            self._password = password
            await self._do_login()

    async def relogin(self) -> None:
        """Force a fresh login (used by the MQTT client to refresh STS
        credentials before they expire)."""
        async with self._login_lock:
            if not (self._email and self._password):
                raise IAqualinkAuthError("relogin called without credentials")
            await self._do_login()

    async def _do_login(self) -> None:
        async with self._s.post(
            LOGIN_URL,
            json={"apikey": self._api_key,
                  "email": self._email, "password": self._password},
            headers=self._headers(),
        ) as resp:
            body = await _safe_json(resp)
            if resp.status in (401, 403):
                raise IAqualinkAuthError(f"Login rejected: {body}")
            if resp.status != 200:
                raise IAqualinkApiError(
                    f"Login failed ({resp.status}): {body}")

        self._user_id = str(body.get("id") or "")
        self._api_key = body.get("api_key") or self._api_key
        self._auth_token = body.get("authentication_token")

        pool = body.get("userPoolOAuth") or {}
        self._id_token = pool.get("IdToken")
        self._refresh_token = pool.get("RefreshToken")
        self._id_token_expiry = time.time() + int(pool.get("ExpiresIn", 3600)) - 60

        creds = body.get("credentials") or {}
        if creds.get("AccessKeyId") and creds.get("SecretKey"):
            self._aws_credentials = creds
        else:
            self._aws_credentials = None

        if not self._auth_token or not self._id_token:
            raise IAqualinkApiError(
                "Login OK but response missing auth_token / id_token")
        if self._aws_credentials is None:
            raise IAqualinkApiError(
                "Login OK but response missing AWS credentials (required "
                "for MQTT transport).")

    async def _ensure_id_token(self) -> None:
        if self._id_token and time.time() < self._id_token_expiry:
            return
        if self._email and self._password:
            await self.relogin()

    # ------------------------------------------------------------------
    # Device endpoints (still REST - only used once at setup for enumeration)
    # ------------------------------------------------------------------
    async def list_devices(self) -> list[dict[str, Any]]:
        await self._ensure_id_token()
        if not self._user_id:
            raise IAqualinkApiError(
                "Cannot list devices: user id missing from login response.")
        qs = urlencode({
            "api_key": self._api_key,
            "authentication_token": self._auth_token or "",
            "user_id": self._user_id,
            "timestamp": int(time.time() * 1000),
        })
        async with self._s.get(
            f"{DEVICES_URL}?{qs}", headers=self._headers(),
        ) as resp:
            body = await _safe_json(resp)
            if resp.status != 200:
                raise IAqualinkApiError(
                    f"list_devices failed ({resp.status}): {body}")
        return list(body or [])

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        }


async def _safe_json(resp: aiohttp.ClientResponse) -> Any:
    try:
        return await resp.json(content_type=None)
    except Exception:  # noqa: BLE001
        txt = await resp.text()
        try:
            import json
            return json.loads(txt)
        except Exception:  # noqa: BLE001
            return {"_raw": txt[:500]}
