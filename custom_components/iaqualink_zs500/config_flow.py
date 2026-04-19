"""Config & options flow for the iAqualink Z500 iQ integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import IAqualinkApiError, IAqualinkAuthError, IAqualinkClient
from .const import (
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_SERIAL,
    DEFAULT_SCAN_INTERVAL_SEC,
    DOMAIN,
    VRF_DEVICE_TYPES,
)

_LOGGER = logging.getLogger(__name__)


def _login_schema(default_email: str = "") -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_EMAIL, default=default_email): str,
            vol.Required(CONF_PASSWORD): str,
        }
    )


class Z500ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """UI flow: log in, pick a heat pump, done."""

    VERSION = 1

    def __init__(self) -> None:
        self._email: str | None = None
        self._password: str | None = None
        self._devices: list[dict[str, Any]] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._email = user_input[CONF_EMAIL]
            self._password = user_input[CONF_PASSWORD]
            session = async_get_clientsession(self.hass)
            client = IAqualinkClient(session)
            try:
                await client.login(self._email, self._password)
                self._devices = await client.list_devices()
            except IAqualinkAuthError:
                errors["base"] = "invalid_auth"
            except IAqualinkApiError as err:
                _LOGGER.warning("API error during config: %s", err)
                errors["base"] = "cannot_connect"
            if not errors:
                supported = [
                    d for d in self._devices
                    if _looks_like_heatpump(d) or _looks_like_robot(d)
                ] or self._devices  # fall back to all devices
                if not supported:
                    errors["base"] = "no_devices"
                else:
                    self._devices = supported
                    return await self.async_step_pick_device()

        return self.async_show_form(
            step_id="user",
            data_schema=_login_schema(self._email or ""),
            errors=errors,
        )

    async def async_step_pick_device(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            serial = user_input[CONF_SERIAL]
            dev = next(
                (d for d in self._devices
                 if (d.get("serial_number") or d.get("serial")) == serial),
                None,
            )
            if dev is None:
                return self.async_abort(reason="device_missing")
            await self.async_set_unique_id(serial)
            self._abort_if_unique_id_configured()
            title = dev.get("name") or f"Z500 iQ {serial}"
            return self.async_create_entry(
                title=title,
                data={
                    CONF_EMAIL: self._email,
                    CONF_PASSWORD: self._password,
                    CONF_SERIAL: serial,
                    "device_info": dev,
                },
            )

        options = {
            (d.get("serial_number") or d.get("serial") or "?"):
            f"{d.get('name') or 'unnamed'} ({d.get('device_type', '?')})"
            for d in self._devices
        }
        return self.async_show_form(
            step_id="pick_device",
            data_schema=vol.Schema(
                {vol.Required(CONF_SERIAL): vol.In(options)}),
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return Z500OptionsFlow(config_entry)


class Z500OptionsFlow(config_entries.OptionsFlow):
    """Allow tweaking polling interval."""

    def __init__(self, entry: config_entries.ConfigEntry) -> None:
        self.entry = entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = self.entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_SEC)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {vol.Optional(CONF_SCAN_INTERVAL, default=current):
                 vol.All(int, vol.Range(min=15, max=900))}),
        )


def _looks_like_heatpump(d: dict[str, Any]) -> bool:
    t = str(d.get("device_type") or "").lower()
    n = str(d.get("name") or "").lower()
    for hay in (t, n):
        for needle in ("hpm", "heat", "hp_", "zs500", "zs550",
                        "z500", "z550", "z400"):
            if needle in hay:
                return True
    return False


def _looks_like_robot(d: dict[str, Any]) -> bool:
    t = str(d.get("device_type") or "").lower()
    n = str(d.get("name") or "").lower()
    if t in VRF_DEVICE_TYPES:
        return True
    for needle in ("robot", "alpha", "cleaner", "vacuum"):
        if needle in n:
            return True
    return False
