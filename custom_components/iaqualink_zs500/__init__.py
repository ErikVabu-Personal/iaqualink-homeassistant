"""iAqualink Z500 iQ (ZS500) & VRF Robot custom integration.

Supports two device families on the same iAqualink account:

* **Heat pumps** (ZS500 / HPM) — controlled via AWS IoT MQTT shadow.
* **VRF pool robots** (Alpha iQ / CycloNext) — controlled via the Zodiac
  WebSocket relay at wss://prod-socket.zodiac-io.com/devices.

Each config entry represents one device. The login is shared (same
iAqualink email/password), but the transport and entity platforms differ
by device type.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import IAqualinkApiError, IAqualinkAuthError, IAqualinkClient
from .const import CONF_EMAIL, CONF_PASSWORD, CONF_SERIAL, DOMAIN, VRF_DEVICE_TYPES
from .coordinator import Z500Coordinator
from .mqtt_client import AwsIotShadowClient
from .robot_coordinator import RobotCoordinator
from .socket_client import ZodiacSocketClient

_LOGGER = logging.getLogger(__name__)

# Heat-pump platforms.
HP_PLATFORMS: list[Platform] = [
    Platform.CLIMATE,
    Platform.SENSOR,
    Platform.SWITCH,
]

# Robot platforms.
ROBOT_PLATFORMS: list[Platform] = [
    Platform.VACUUM,
    Platform.SENSOR,
    Platform.BUTTON,
]


def _is_robot(entry: ConfigEntry) -> bool:
    """Determine whether a config entry represents a VRF robot."""
    dev = entry.data.get("device_info") or {}
    dt = str(dev.get("device_type") or "").lower()
    return dt in VRF_DEVICE_TYPES


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one device from a config entry."""
    session = async_get_clientsession(hass)
    api = IAqualinkClient(session)

    email: str = entry.data[CONF_EMAIL]
    password: str = entry.data[CONF_PASSWORD]
    serial: str = entry.data[CONF_SERIAL]

    try:
        await api.login(email, password)
    except IAqualinkAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except IAqualinkApiError as err:
        raise ConfigEntryNotReady(str(err)) from err

    device_info = entry.data.get("device_info", {})

    if _is_robot(entry):
        platforms = ROBOT_PLATFORMS
        bucket = await _setup_robot(hass, api, serial, device_info)
    else:
        platforms = HP_PLATFORMS
        bucket = await _setup_heatpump(hass, api, serial, device_info)

    bucket["api"] = api
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = bucket
    await hass.config_entries.async_forward_entry_setups(entry, platforms)
    return True


async def _setup_heatpump(
    hass: HomeAssistant,
    api: IAqualinkClient,
    serial: str,
    device_info: dict,
) -> dict:
    """Bring up the MQTT shadow transport for a heat pump."""
    coordinator = Z500Coordinator(hass, serial, device_info)

    async def _on_shadow(sn: str, shadow: dict) -> None:
        if sn == coordinator.serial:
            await coordinator.async_handle_shadow(shadow)

    mqtt = AwsIotShadowClient(hass, api, [serial], _on_shadow)
    coordinator.attach_mqtt(mqtt)
    try:
        await mqtt.start()
    except Exception as err:
        raise ConfigEntryNotReady(f"MQTT bring-up failed: {err}") from err

    return {"coordinator": coordinator, "mqtt": mqtt}


async def _setup_robot(
    hass: HomeAssistant,
    api: IAqualinkClient,
    serial: str,
    device_info: dict,
) -> dict:
    """Bring up the WebSocket relay transport for a VRF robot."""
    coordinator = RobotCoordinator(hass, serial, device_info)

    async def _on_state(sn: str, state: dict) -> None:
        if sn == coordinator.serial:
            await coordinator.async_handle_state(state)

    ws = ZodiacSocketClient(hass, api, [serial], _on_state, namespace="vr")
    coordinator.attach_ws(ws)
    try:
        await ws.start()
    except Exception as err:
        raise ConfigEntryNotReady(f"Robot WebSocket bring-up failed: {err}") from err

    return {"robot_coordinator": coordinator, "ws": ws}


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    platforms = ROBOT_PLATFORMS if _is_robot(entry) else HP_PLATFORMS
    ok = await hass.config_entries.async_unload_platforms(entry, platforms)
    bucket = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if bucket is not None:
        # Stop the appropriate transport.
        for key in ("mqtt", "ws"):
            transport = bucket.get(key)
            if transport is not None:
                try:
                    await transport.stop()
                except Exception:
                    _LOGGER.exception("%s stop raised during unload", key)
    return ok
