"""Zodiac WebSocket relay client for VRF robot devices.

The Zodiac cloud exposes a WebSocket endpoint at
``wss://prod-socket.zodiac-io.com/devices`` that provides real-time
state streaming and command posting for VRF pool robots. This is a
completely separate transport from the AWS IoT MQTT shadow used by
heat-pump (HPM/ZS500) devices.

Protocol (reverse-engineered from iAquaLink Android APK 7.3.1):

* Connect with ``Authorization: <IdToken>`` header, ping every 120 s.
* Subscribe:  ``{service:"Authorization", target:<serial>,
                 namespace:"vr", version:1, action:"subscribe",
                 payload:{userId:<int>}}``
* Commands:   ``{service:"StateController", target:<serial>,
                 namespace:"vr", version:1, action:<action>,
                 payload:{..., clientToken:"<userId>|<random>|<random>"}}``
* Incoming:   service="Authorization" → full shadow on subscribe,
              service="StateStreamer" → delta state updates,
              service="DataStreamer" → data (e.g. totRunTime),
              service="ErrorStreamer" → errors,
              service="EventStreamer" → OTA events.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
import uuid
from typing import Any, Awaitable, Callable

import websocket

from .api import IAqualinkClient
from .const import SOCKET_URL

_LOGGER = logging.getLogger(__name__)

# Reconnect ahead of token expiry by this many seconds.
TOKEN_REFRESH_LEEWAY_SEC = 300

RobotCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


def _random_token() -> str:
    """Generate two random Base64 UUID segments matching the app's format."""
    def _b64():
        b = uuid.uuid4().int.to_bytes(16, "big")
        return base64.b64encode(b).decode().rstrip("=")
    return f"{_b64()}|{_b64()}"


class ZodiacSocketClient:
    """Persistent WebSocket client for one iAqualink account and one or more
    VRF robot serials."""

    def __init__(
        self,
        hass,
        api: IAqualinkClient,
        serials: list[str],
        on_state: RobotCallback,
        namespace: str = "vr",
    ) -> None:
        self._hass = hass
        self._api = api
        self._serials = list(serials)
        self._on_state = on_state
        self._namespace = namespace

        self._ws: websocket.WebSocketApp | None = None
        self._ws_thread: asyncio.Task | None = None
        self._monitor_task: asyncio.Task | None = None
        self._stop = False
        self._connected = asyncio.Event()
        self._token_expire_at: float = 0.0

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """Connect, subscribe, and start the background monitor."""
        await self._connect()
        # Wait for connection
        try:
            await asyncio.wait_for(self._connected.wait(), timeout=15)
        except asyncio.TimeoutError:
            _LOGGER.warning("WebSocket CONNECT timed out after 15s")

        self._monitor_task = self._hass.loop.create_task(
            self._monitor_loop(), name="iaqualink_robot_ws_monitor")

    async def stop(self) -> None:
        self._stop = True
        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except (asyncio.CancelledError, Exception):
                pass
        self._disconnect()

    async def send_command(
        self, serial: str, action: str, payload: dict[str, Any],
    ) -> None:
        """Send a StateController command to the robot."""
        if self._ws is None:
            raise ConnectionError("WebSocket not connected")
        user_id = int(self._api.user_id or 0)
        token = f"{user_id}|{_random_token()}"
        payload["clientToken"] = token
        msg = json.dumps({
            "service": "StateController",
            "target": serial,
            "namespace": self._namespace,
            "version": 1,
            "action": action,
            "payload": payload,
        })
        _LOGGER.debug("WS SEND: %s", msg[:500])
        await self._hass.async_add_executor_job(self._ws.send, msg)

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------
    async def _connect(self) -> None:
        """Build a new WebSocket connection with a fresh IdToken."""
        self._disconnect()

        # Refresh login to get a fresh IdToken.
        await self._api.relogin()
        id_token = self._api._id_token
        self._token_expire_at = self._api._id_token_expiry

        if not id_token:
            raise ConnectionError("No IdToken available after login")

        self._connected.clear()

        ws = websocket.WebSocketApp(
            SOCKET_URL,
            header={"Authorization": id_token},
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )
        self._ws = ws

        # Run WebSocket in executor thread (blocking I/O).
        def _run():
            ws.run_forever(ping_interval=120, ping_timeout=30)

        self._ws_thread = asyncio.ensure_future(
            self._hass.async_add_executor_job(_run))

    def _disconnect(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None
        self._connected.clear()

    # ------------------------------------------------------------------
    # WebSocket callbacks (run on executor thread)
    # ------------------------------------------------------------------
    def _on_open(self, ws):
        _LOGGER.info("Robot WebSocket connected; subscribing to %d serial(s)",
                      len(self._serials))
        user_id = int(self._api.user_id or 0)
        for serial in self._serials:
            # Subscribe with "authorization" namespace first to get the
            # full initial shadow (empirically confirmed: namespace="vr"
            # only delivers StateStreamer deltas, not the initial shadow).
            for ns in ("authorization", self._namespace):
                msg = json.dumps({
                    "service": "Authorization",
                    "target": serial,
                    "namespace": ns,
                    "version": 1,
                    "action": "subscribe",
                    "payload": {"userId": user_id},
                })
                _LOGGER.debug("WS subscribe (ns=%s): %s", ns, msg[:300])
                ws.send(msg)
        self._hass.loop.call_soon_threadsafe(self._connected.set)

    def _on_message(self, ws, message):
        try:
            data = json.loads(message)
        except (json.JSONDecodeError, TypeError):
            _LOGGER.debug("WS non-JSON message: %s", str(message)[:200])
            return

        service = data.get("service", "")
        target = data.get("target", "")
        _LOGGER.debug("WS RX service=%s target=%s :: %s",
                       service, target, json.dumps(data)[:500])

        if not target:
            return

        # Route based on service type (matches VRFModel.receiveSocketData).
        if service == "Authorization":
            # Full shadow on initial subscribe.
            payload = data.get("payload", {})
            robot_response = payload.get("robot")
            if robot_response:
                self._dispatch(target, robot_response, full=True)

        elif service == "StateStreamer":
            # Delta state update — same structure as VrfResponse.
            payload = data.get("payload")
            if isinstance(payload, dict):
                self._dispatch(target, payload, full=False)
            else:
                # Sometimes payload is directly in the message.
                self._dispatch(target, data, full=False)

        elif service == "DataStreamer":
            # Data updates (e.g. totRunTime).
            payload = data.get("payload", {})
            if payload:
                self._dispatch_data(target, payload)

        elif service == "ErrorStreamer":
            _LOGGER.warning("Robot error from %s: %s", target,
                            json.dumps(data.get("payload", {})))

    def _on_error(self, ws, error):
        _LOGGER.warning("Robot WebSocket error: %s", error)

    def _on_close(self, ws, close_status_code, close_msg):
        _LOGGER.info("Robot WebSocket closed: code=%s msg=%s",
                      close_status_code, close_msg)
        self._hass.loop.call_soon_threadsafe(self._connected.clear)

    # ------------------------------------------------------------------
    # Dispatching to HA event loop
    # ------------------------------------------------------------------
    def _dispatch(self, serial: str, data: dict[str, Any],
                  full: bool = False) -> None:
        async def _run():
            try:
                await self._on_state(serial, data)
            except Exception:
                _LOGGER.exception("on_state callback raised")
        self._hass.loop.call_soon_threadsafe(
            self._hass.async_create_task, _run())

    def _dispatch_data(self, serial: str, payload: dict[str, Any]) -> None:
        """Handle DataStreamer payloads (e.g. totRunTime)."""
        tot = payload.get("totRunTime")
        if tot is not None:
            # Wrap in the expected structure so the coordinator can merge it.
            wrapped = {
                "state": {"reported": {"equipment": {"robot": {
                    "totalHours": int(tot) // 60
                }}}}
            }
            self._dispatch(serial, wrapped)

    # ------------------------------------------------------------------
    # Monitor loop (token refresh + reconnect)
    # ------------------------------------------------------------------
    async def _monitor_loop(self) -> None:
        while not self._stop:
            now = time.time()
            wait = self._token_expire_at - TOKEN_REFRESH_LEEWAY_SEC - now
            wait = max(60, min(wait, 300))
            try:
                await asyncio.sleep(wait)
            except asyncio.CancelledError:
                return

            if self._stop:
                return

            if time.time() >= self._token_expire_at - TOKEN_REFRESH_LEEWAY_SEC:
                _LOGGER.info("Refreshing IdToken and reconnecting robot WebSocket")
                try:
                    await self._connect()
                except Exception as err:
                    _LOGGER.warning(
                        "Robot WS reconnect failed: %s — retry in 60s", err)
