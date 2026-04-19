"""AWS IoT MQTT (classic shadow) client for the ZS500.

Mirrors the mobile-app's connection pattern exactly, which is the key to
*not* triggering the pump's soft-reboot-on-shadow-delta firmware behavior:

* One persistent MQTT connection per config entry.
* Subscribes to ``$aws/things/{sn}/shadow/update/accepted`` and
  ``$aws/things/{sn}/shadow/get/accepted`` BEFORE any publish, so the device
  always sees an active subscriber when it publishes its own acks.
* All publishes are QoS-1 on the same connection (at-least-once).
* Keep-alive 60 s; auto-resubscribe on reconnect.

Authentication uses the temporary AWS STS credentials that fall out of the
iAqualink login response (AccessKeyId + SecretKey + SessionToken). Those
expire every hour, so the client refreshes them a few minutes early by
re-logging in through the REST API and reconnecting the MQTT session.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

import paho.mqtt.client as mqtt

from .api import IAqualinkClient
from .const import (
    IOT_ENDPOINT,
    IOT_REGION,
    TOPIC_SHADOW_GET,
    TOPIC_SHADOW_GET_ACCEPTED,
    TOPIC_SHADOW_GET_REJECTED,
    TOPIC_SHADOW_UPDATE,
    TOPIC_SHADOW_UPDATE_ACCEPTED,
    TOPIC_SHADOW_UPDATE_DOCUMENTS,
    TOPIC_SHADOW_UPDATE_REJECTED,
)

_LOGGER = logging.getLogger(__name__)

# Reconnect ahead of STS credential expiry by this many seconds.
CREDENTIAL_REFRESH_LEEWAY_SEC = 300

# Paho reconnect backoff bounds.
MQTT_RECONNECT_DELAY_MIN = 2
MQTT_RECONNECT_DELAY_MAX = 30


ShadowCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


class AwsIotShadowClient:
    """Persistent MQTT/Shadow client for one iAqualink account + one or more
    serials belonging to it."""

    def __init__(
        self,
        hass,  # HomeAssistant; typed loosely to avoid an import cycle.
        api: IAqualinkClient,
        serials: list[str],
        on_shadow: ShadowCallback,
    ) -> None:
        self._hass = hass
        self._api = api
        self._serials = list(serials)
        self._on_shadow = on_shadow

        self._client: mqtt.Client | None = None
        self._connected_event = asyncio.Event()
        self._subscribed_event = asyncio.Event()
        self._pending_sub_mids: set[int] = set()
        self._stop = False
        self._monitor_task: asyncio.Task | None = None
        self._creds_expire_at: float = 0.0

        # Each publish to /shadow/get generates a clientToken we look for in
        # /get/accepted so we can resolve the corresponding asyncio Future.
        self._get_waiters: dict[str, asyncio.Future[dict]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """Bring the connection up and subscribe. Returns when initial
        shadow GET has completed for every serial."""
        await self._connect_locked()
        # Wait for SUBACKs — the device treats an update delta whose
        # /accepted topic has no subscriber as an MQTT anomaly.
        try:
            await asyncio.wait_for(self._subscribed_event.wait(), timeout=10)
        except asyncio.TimeoutError:
            _LOGGER.warning(
                "SUBACKs didn't arrive within 10s of CONNACK; proceeding anyway")

        self._monitor_task = self._hass.loop.create_task(
            self._monitor_loop(), name="iaqualink_zs500_mqtt_monitor")

        # Seed the cache for each serial by issuing a shadow/get.
        for sn in self._serials:
            try:
                shadow = await self.fetch_shadow(sn, timeout=15)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Initial shadow/get for %s failed: %s",
                                sn, err)
                continue
            # Push seed state into the consumer like a normal update.
            try:
                await self._on_shadow(sn, shadow)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("on_shadow callback raised during seed")

    async def stop(self) -> None:
        self._stop = True
        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await self._disconnect()

    async def write_desired(self, serial: str, desired: dict[str, Any]) -> None:
        """Publish ``{state:{desired: desired}}`` to the thing's shadow/update
        topic on the persistent connection.

        We omit ``clientToken`` from the top-level payload to mirror exactly
        what the mobile app sends (``Gson().toJson(HpmPostRequest)`` — no
        client token on MQTT writes, unlike the Zodiac socket path).
        """
        if self._client is None or not self._client.is_connected():
            raise ConnectionError("MQTT client is not connected")
        # Wait for initial SUBACKs if still pending; otherwise the firmware
        # can see a publish land before the ack topic has an active
        # subscriber, which it records as an MQTT anomaly.
        if not self._subscribed_event.is_set():
            try:
                await asyncio.wait_for(self._subscribed_event.wait(), timeout=5)
            except asyncio.TimeoutError:
                _LOGGER.warning("SUBACKs not received within 5s; publishing anyway")
        payload = {"state": {"desired": desired}}
        topic = TOPIC_SHADOW_UPDATE.format(serial=serial)
        data = json.dumps(payload)
        _LOGGER.debug("MQTT PUB %s :: %s", topic, data)
        info = self._client.publish(topic, data, qos=1)
        await self._hass.async_add_executor_job(info.wait_for_publish, 10)

    async def fetch_shadow(self, serial: str, timeout: float = 15) -> dict:
        """Publish to shadow/get and wait for the corresponding /get/accepted
        message. Returns the shadow document."""
        if self._client is None or not self._client.is_connected():
            raise ConnectionError("MQTT client is not connected")
        token = self._make_client_token()
        loop = self._hass.loop
        fut: asyncio.Future[dict] = loop.create_future()
        self._get_waiters[token] = fut
        payload = json.dumps({"clientToken": token})
        topic = TOPIC_SHADOW_GET.format(serial=serial)
        info = self._client.publish(topic, payload, qos=1)
        await self._hass.async_add_executor_job(info.wait_for_publish, 10)
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._get_waiters.pop(token, None)

    # ------------------------------------------------------------------
    # Internals: connection lifecycle
    # ------------------------------------------------------------------
    async def _connect_locked(self) -> None:
        """(Re)build the MQTT client with fresh AWS credentials."""
        await self._disconnect()  # if any prior client exists

        # Ensure we have fresh credentials. IAqualinkClient.login() is safe to
        # call multiple times and populates _credentials.
        creds = await self._refresh_credentials()

        url = _sigv4_presigned_ws_url(
            IOT_ENDPOINT, IOT_REGION,
            creds["AccessKeyId"], creds["SecretKey"], creds["SessionToken"],
        )
        parsed = urllib.parse.urlparse(url)
        ws_path = parsed.path + "?" + parsed.query

        client = mqtt.Client(
            client_id=f"iaqualink-zs500-{uuid.uuid4().hex[:10]}",
            clean_session=True,
            transport="websockets",
        )
        client.ws_set_options(path=ws_path, headers={"Host": IOT_ENDPOINT})
        client.tls_set()
        client.reconnect_delay_set(
            min_delay=MQTT_RECONNECT_DELAY_MIN,
            max_delay=MQTT_RECONNECT_DELAY_MAX,
        )

        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.on_subscribe = self._on_subscribe

        self._connected_event.clear()
        self._subscribed_event.clear()
        self._pending_sub_mids.clear()
        self._client = client

        # Actual TCP/TLS connect on an executor thread — paho's connect() is
        # blocking. Once this returns, loop_start() spins a background thread
        # that handles the protocol + reconnects.
        await self._hass.async_add_executor_job(
            client.connect, IOT_ENDPOINT, 443, 60,
        )
        client.loop_start()

        try:
            await asyncio.wait_for(self._connected_event.wait(), timeout=20)
        except asyncio.TimeoutError as err:
            await self._disconnect()
            raise ConnectionError("MQTT CONNACK timed out") from err

    async def _disconnect(self) -> None:
        if self._client is not None:
            try:
                self._client.disconnect()
                self._client.loop_stop()
            except Exception:  # noqa: BLE001
                pass
            self._client = None
        self._connected_event.clear()

    async def _refresh_credentials(self) -> dict[str, str]:
        """Force a fresh REST login and return the STS credential block."""
        await self._api.relogin()
        creds = self._api.aws_credentials
        if not creds:
            raise ConnectionError("Login did not return AWS credentials")
        # Parse expiry. Example value: "2026-04-14T17:42:56Z".
        exp_raw = creds.get("Expiration")
        if exp_raw:
            try:
                exp = datetime.strptime(exp_raw, "%Y-%m-%dT%H:%M:%SZ")
                self._creds_expire_at = exp.replace(tzinfo=timezone.utc).timestamp()
            except ValueError:
                _LOGGER.debug("Unparseable credential expiry %r, assuming 1h",
                              exp_raw)
                self._creds_expire_at = time.time() + 3600
        else:
            self._creds_expire_at = time.time() + 3600
        return creds

    # ------------------------------------------------------------------
    # Internals: paho callbacks (run on paho's background thread)
    # ------------------------------------------------------------------
    def _on_connect(self, client, userdata, flags, rc):
        if rc != 0:
            _LOGGER.warning("MQTT on_connect rc=%s", rc)
            return
        _LOGGER.info("MQTT connected; subscribing to shadow topics")
        # Keep subscriptions minimal — the mobile app only ever holds one
        # of these open at a time (get/accepted OR update/accepted); we
        # keep both to avoid juggling, but drop /rejected and /documents
        # which the app never touches.
        self._pending_sub_mids.clear()
        for sn in self._serials:
            for topic in (
                TOPIC_SHADOW_GET_ACCEPTED.format(serial=sn),
                TOPIC_SHADOW_UPDATE_ACCEPTED.format(serial=sn),
            ):
                result, mid = client.subscribe(topic, qos=1)
                if result == mqtt.MQTT_ERR_SUCCESS:
                    self._pending_sub_mids.add(mid)
        # Hop back to the event loop to flip the connected flag.
        self._hass.loop.call_soon_threadsafe(self._connected_event.set)

    def _on_subscribe(self, client, userdata, mid, granted_qos):
        self._pending_sub_mids.discard(mid)
        if not self._pending_sub_mids:
            _LOGGER.info("All shadow subscriptions acknowledged")
            self._hass.loop.call_soon_threadsafe(self._subscribed_event.set)

    def _on_disconnect(self, client, userdata, rc):
        _LOGGER.info("MQTT disconnected rc=%s", rc)

        def _clear() -> None:
            self._connected_event.clear()
            self._subscribed_event.clear()

        self._hass.loop.call_soon_threadsafe(_clear)

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except Exception:  # noqa: BLE001
            _LOGGER.debug("MQTT non-JSON message on %s", msg.topic)
            return
        topic = msg.topic
        _LOGGER.debug("MQTT RX %s :: %s", topic, json.dumps(payload)[:500])

        # Extract serial from topic.  Topics are $aws/things/<serial>/shadow/...
        try:
            serial = topic.split("/")[2]
        except IndexError:
            return

        token = payload.get("clientToken")

        if topic.endswith("/get/accepted"):
            # Resolve pending fetch_shadow(), if any.
            if token and token in self._get_waiters:
                fut = self._get_waiters[token]
                self._hass.loop.call_soon_threadsafe(
                    _set_future_result, fut, payload)
                return
            # Otherwise treat it as a plain shadow snapshot.
            self._dispatch(serial, payload)
            return

        if topic.endswith("/update/accepted"):
            # An update ack: payload is the full post-update shadow.
            self._dispatch(serial, payload)
            return

        if topic.endswith("/update/documents"):
            # Some gateways send a {previous, current, timestamp} wrapper —
            # unwrap it to look like a normal shadow document.
            current = payload.get("current") or payload
            self._dispatch(serial, current)
            return

        if topic.endswith("/rejected"):
            _LOGGER.warning("MQTT shadow rejected on %s: %s", topic, payload)
            if token and token in self._get_waiters:
                fut = self._get_waiters[token]
                self._hass.loop.call_soon_threadsafe(
                    _set_future_exception, fut,
                    ConnectionError(f"Shadow rejected: {payload}"))

    def _dispatch(self, serial: str, shadow: dict[str, Any]) -> None:
        """Bridge a shadow payload from paho's thread to the HA event loop."""
        async def _run() -> None:
            try:
                await self._on_shadow(serial, shadow)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("on_shadow callback raised")
        self._hass.loop.call_soon_threadsafe(
            self._hass.async_create_task, _run())

    # ------------------------------------------------------------------
    # Internals: monitor loop (refreshes creds before expiry, watches link)
    # ------------------------------------------------------------------
    async def _monitor_loop(self) -> None:
        while not self._stop:
            # Sleep until we're within the refresh window, or 5 min max.
            now = time.time()
            wait = self._creds_expire_at - CREDENTIAL_REFRESH_LEEWAY_SEC - now
            wait = max(60, min(wait, 300))  # clamp 60 s..5 min
            try:
                await asyncio.sleep(wait)
            except asyncio.CancelledError:
                return

            if self._stop:
                return

            # Time to refresh?
            if time.time() >= self._creds_expire_at - CREDENTIAL_REFRESH_LEEWAY_SEC:
                _LOGGER.info(
                    "Refreshing AWS STS credentials and reconnecting MQTT")
                try:
                    await self._connect_locked()
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning(
                        "Credential refresh/reconnect failed: %s — retry in 30s",
                        err,
                    )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _make_client_token() -> str:
        return f"ha-{uuid.uuid4().hex[:12]}"


# ---------------------------------------------------------------------------
# SigV4 presigned WebSocket URL for iotdevicegateway (copied verbatim from
# probe_mqtt.py, where it was empirically proven against the live endpoint).
# ---------------------------------------------------------------------------

def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def _sigv4_presigned_ws_url(
    host: str, region: str,
    access_key: str, secret_key: str, session_token: str,
) -> str:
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


def _set_future_result(fut: asyncio.Future, value: Any) -> None:
    if not fut.done():
        fut.set_result(value)


def _set_future_exception(fut: asyncio.Future, exc: BaseException) -> None:
    if not fut.done():
        fut.set_exception(exc)
