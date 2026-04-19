"""Push-driven coordinator for the Z500 iQ.

Shadow reads now arrive as MQTT messages pushed from AWS IoT; shadow writes
are published on the same persistent MQTT connection. There is no periodic
polling — `update_interval` is None. Entities get refreshed the moment the
device (or the mobile app) updates the shadow.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    DEFAULT_MAX_TEMP_C,
    DEFAULT_MIN_TEMP_C,
    DOMAIN,
    EQUIPMENT_KEY,
    HP_FIELD_CMPR_SPEED,
    HP_FIELD_CMPR_VR,
    HP_FIELD_COOL_ALLOWED,
    HP_FIELD_DEBUG,
    HP_FIELD_DIAGNOSTIC,
    HP_FIELD_EEV,
    HP_FIELD_ERROR_CODE,
    HP_FIELD_FAN,
    HP_FIELD_FAN_VR,
    HP_FIELD_HEATING_PRIORITY,
    HP_FIELD_HS,
    HP_FIELD_MD,
    HP_FIELD_MODE,
    HP_FIELD_POWER,
    HP_FIELD_POWER_W,
    HP_FIELD_REASON,
    HP_FIELD_RUNNING_HOURS,
    HP_FIELD_STATUS,
    HP_FIELD_TSP,
    HP_FIELD_VR,
    HPM_REASON,
    MODE_MAP,
    MODE_MAP_INV,
    POWER_MAP,
    POWER_OFF,
    POWER_ON,
    REPORTED_FIELD_IP,
    REPORTED_FIELD_OTA_PROGRESS,
    REPORTED_FIELD_OTA_STATUS,
    REPORTED_FIELD_RSSI,
    STATUS_MAP,
)
from .mqtt_client import AwsIotShadowClient

_LOGGER = logging.getLogger(__name__)


class Z500Coordinator(DataUpdateCoordinator[dict[str, Any]]):
    """One coordinator per heat-pump device. Data flows in via MQTT."""

    def __init__(
        self,
        hass: HomeAssistant,
        serial: str,
        device_info: dict[str, Any],
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{serial}",
            update_interval=None,  # push-driven; no polling
        )
        self.serial = serial
        self.device_info_raw = device_info
        self._mqtt: AwsIotShadowClient | None = None

    def attach_mqtt(self, client: AwsIotShadowClient) -> None:
        self._mqtt = client

    # ------------------------------------------------------------------
    # Push entry point (called from AwsIotShadowClient on every shadow
    # message it receives for this serial).
    # ------------------------------------------------------------------
    async def async_handle_shadow(self, shadow: dict[str, Any]) -> None:
        """Merge an incoming shadow payload into self.data and notify
        listeners. Accepts either a full shadow document (
        `{state:{reported:{...}}}`) or a post-write echo (
        `{state:{desired:{...}}, metadata:{...}}`) — we only care about
        ``state.reported``; writes that echo only ``desired`` are ignored
        here and handled optimistically at the write call site."""
        reported = (((shadow.get("state") or {}).get("reported")) or None)
        if reported is None:
            _LOGGER.debug("Shadow had no reported section; ignoring")
            return

        # Detect whether the device has rebooted (or hit an MQTT anomaly
        # that caused one) since our previous snapshot. The HpmDebug
        # sub-object carries running counters that only increment.
        self._log_reboot_deltas(reported)

        # Deep-merge with the last known shadow so we don't lose fields
        # that aren't in this particular delta payload.
        merged = _deep_merge(self.data or {}, {"state": {"reported": reported}})
        self.async_set_updated_data(merged)

    def _log_reboot_deltas(self, new_reported: dict[str, Any]) -> None:
        """If the `debug.reboot` or `debug.NbRebootDuToMQTTIssue` counters
        went up since the last snapshot, emit a warning. This is our
        objective signal that a write we issued caused a device reboot."""
        prev_hp = self._hp()
        new_hp = ((new_reported.get("equipment") or {})
                  .get(EQUIPMENT_KEY) or {})
        prev_dbg = prev_hp.get("debug") or {}
        new_dbg = new_hp.get("debug") or {}
        for key in ("reboot", "NbRebootDuToMQTTIssue"):
            before = prev_dbg.get(key)
            after = new_dbg.get(key)
            if before is not None and after is not None and after > before:
                _LOGGER.warning(
                    "ZS500 %s counter went up: %s → %s (device rebooted "
                    "since last shadow snapshot)", key, before, after)

    def apply_optimistic(self, patch: dict[str, Any]) -> None:
        """Patch the in-memory shadow's reported state with a desired-state
        write so HA entities update instantly. The real value from the
        device catches up a few seconds later via the MQTT push."""
        if not self.data:
            return
        self.data.setdefault("state", {}).setdefault("reported", {}) \
            .setdefault("equipment", {}) \
            .setdefault(EQUIPMENT_KEY, {}) \
            .update(patch)
        self.async_set_updated_data(self.data)

    # ------------------------------------------------------------------
    # Shadow field accessors
    # ------------------------------------------------------------------
    def _reported(self) -> dict[str, Any]:
        return (((self.data or {}).get("state") or {}).get("reported") or {})

    def _hp(self) -> dict[str, Any]:
        eq = (self._reported().get("equipment") or {})
        return eq.get(EQUIPMENT_KEY) or {}

    # --- Power (state field: 0 = off, 1 = on — user's desired) ---
    def get_power_code(self) -> int | None:
        v = self._hp().get(HP_FIELD_POWER)
        return int(v) if isinstance(v, (int, float)) else None

    def get_power_on(self) -> bool | None:
        code = self.get_power_code()
        return None if code is None else code == POWER_ON

    # --- Status (actual running state: off/standby/heating/cooling) ---
    def get_status_code(self) -> int | None:
        v = self._hp().get(HP_FIELD_STATUS)
        return int(v) if isinstance(v, (int, float)) else None

    def get_status(self) -> str | None:
        code = self.get_status_code()
        return STATUS_MAP.get(code) if code is not None else None

    # --- Mode (user's selected boost/silent/smart) ---
    def get_mode_code(self) -> int | None:
        v = self._hp().get(HP_FIELD_MODE)
        return int(v) if isinstance(v, (int, float)) else None

    def get_mode(self) -> str | None:
        code = self.get_mode_code()
        return MODE_MAP.get(code) if code is not None else None

    # --- Reason (why standby / not running) ---
    def get_reason_code(self) -> int | None:
        v = self._hp().get(HP_FIELD_REASON)
        return int(v) if isinstance(v, (int, float)) else None

    def get_reason(self) -> str | None:
        code = self.get_reason_code()
        return HPM_REASON.get(code) if code is not None else None

    # --- Setpoint & temperatures (tenths °C → float °C) ---
    def get_setpoint(self) -> float | None:
        return _tenths_to_c(self._hp().get(HP_FIELD_TSP))

    def get_water_temp(self) -> float | None:
        sns = self._hp().get("sns_1") or {}
        return _tenths_to_c(sns.get("value")) if isinstance(sns, dict) else None

    def get_air_temp(self) -> float | None:
        sns = self._hp().get("sns_2") or {}
        return _tenths_to_c(sns.get("value")) if isinstance(sns, dict) else None

    def get_water_sensor_state(self) -> str | None:
        sns = self._hp().get("sns_1") or {}
        return sns.get("state") if isinstance(sns, dict) else None

    def get_air_sensor_state(self) -> str | None:
        sns = self._hp().get("sns_2") or {}
        return sns.get("state") if isinstance(sns, dict) else None

    def get_power_watts(self) -> float | None:
        v = self._hp().get(HP_FIELD_POWER_W)
        return float(v) if v is not None else None

    def get_running_hours(self) -> int | None:
        v = self._hp().get(HP_FIELD_RUNNING_HOURS)
        return int(v) if v is not None else None

    def get_compressor_speed_pct(self) -> float | None:
        v = self._hp().get(HP_FIELD_CMPR_SPEED)
        return float(v) if v is not None else None

    def get_fan_on(self) -> bool | None:
        v = self._hp().get(HP_FIELD_FAN)
        return bool(int(v)) if v is not None else None

    def get_chill_available(self) -> bool | None:
        v = self._hp().get(HP_FIELD_COOL_ALLOWED)
        return bool(int(v)) if v is not None else None

    def get_error_code(self) -> str | None:
        v = self._hp().get(HP_FIELD_ERROR_CODE)
        return str(v) if v is not None else None

    def get_firmware(self) -> str | None:
        return self._reported().get(HP_FIELD_VR) or self._hp().get(HP_FIELD_VR)

    def get_model_variant(self) -> str | None:
        return self._hp().get(HP_FIELD_MD)

    def get_heating_capacity(self) -> str | None:
        return self._hp().get(HP_FIELD_HS)

    def get_sku(self) -> str | None:
        return self._reported().get("sku")

    def get_min_setpoint(self) -> float:
        return DEFAULT_MIN_TEMP_C

    def get_max_setpoint(self) -> float:
        return DEFAULT_MAX_TEMP_C

    # --- Aux toggles (writable flags on hp_0) ---
    def get_heating_priority(self) -> bool | None:
        v = self._hp().get(HP_FIELD_HEATING_PRIORITY)
        return bool(int(v)) if v is not None else None

    def get_cooling_allowed(self) -> bool | None:
        v = self._hp().get(HP_FIELD_COOL_ALLOWED)
        return bool(int(v)) if v is not None else None

    # --- Refrigerant-circuit sensors (tenths °C, purpose not officially
    # documented — empirically sns_3 ≈ suction, sns_4 ≈ discharge,
    # sns_5 ≈ compressor outlet based on their running magnitudes) ---
    def get_refrigerant_sensor(self, n: int) -> float | None:
        return _tenths_to_c(self._hp().get(f"sns_{n}_value"))

    # --- Electronic Expansion Valve position (%) ---
    def get_eev_position(self) -> float | None:
        v = self._hp().get(HP_FIELD_EEV)
        return float(v) if v is not None else None

    def get_diagnostic_flag(self) -> int | None:
        v = self._hp().get(HP_FIELD_DIAGNOSTIC)
        return int(v) if v is not None else None

    # --- Debug counters (inside equipment.hp_0.debug) ---
    def _debug(self) -> dict[str, Any]:
        d = self._hp().get(HP_FIELD_DEBUG)
        return d if isinstance(d, dict) else {}

    def get_reboot_count(self) -> int | None:
        v = self._debug().get("reboot")
        return int(v) if v is not None else None

    def get_mqtt_disconnect_count(self) -> int | None:
        v = self._debug().get("mqtt_disc")
        return int(v) if v is not None else None

    def get_timer_queue_full_count(self) -> int | None:
        v = self._debug().get("timer_queue_full")
        return int(v) if v is not None else None

    # --- Top-level reported diagnostics ---
    def get_rssi(self) -> int | None:
        v = self._reported().get(REPORTED_FIELD_RSSI)
        return int(v) if v is not None else None

    def get_local_ip(self) -> str | None:
        v = self._reported().get(REPORTED_FIELD_IP)
        return str(v) if v else None

    def get_ota_progress(self) -> int | None:
        v = self._reported().get(REPORTED_FIELD_OTA_PROGRESS)
        return int(v) if v is not None else None

    def get_ota_status(self) -> int | None:
        v = self._reported().get(REPORTED_FIELD_OTA_STATUS)
        return int(v) if v is not None else None

    # --- Component firmware versions ---
    def get_compressor_firmware(self) -> str | None:
        v = self._hp().get(HP_FIELD_CMPR_VR)
        if v is None:
            return None
        # Stored as integer like 10 → render as "1.0"
        try:
            i = int(v)
            return f"{i // 10}.{i % 10}"
        except (TypeError, ValueError):
            return str(v)

    def get_fan_firmware(self) -> str | None:
        v = self._hp().get(HP_FIELD_FAN_VR)
        if v is None:
            return None
        try:
            i = int(v)
            return f"{i // 10}.{i % 10}"
        except (TypeError, ValueError):
            return str(v)

    # ------------------------------------------------------------------
    # Writers (all go through the persistent MQTT connection)
    # ------------------------------------------------------------------
    async def _write_desired(self, patch: dict[str, Any]) -> None:
        if self._mqtt is None:
            raise RuntimeError("MQTT client not attached to coordinator")
        desired = {"equipment": {EQUIPMENT_KEY: patch}}
        await self._mqtt.write_desired(self.serial, desired)
        # Optimistic UI: apply the patch locally right away. The device's
        # ack comes back on /update/accepted within a second or two and
        # overwrites this with the authoritative value.
        self.apply_optimistic(patch)

    async def async_set_setpoint(self, setpoint_c: float) -> None:
        # Shadow stores tsp as tenths of a degree; the mobile app sends it
        # as a float (e.g. 305.0), so we mirror that.
        tenths = float(round(float(setpoint_c) * 10))
        await self._write_desired({HP_FIELD_TSP: tenths})

    async def async_set_power(self, on: bool) -> None:
        # `state` is the authoritative on/off field (0 = off, 1 = on).
        await self._write_desired({HP_FIELD_POWER: POWER_ON if on else POWER_OFF})

    async def async_set_mode_name(self, mode_name: str) -> None:
        code = MODE_MAP_INV.get(mode_name.lower())
        if code is None:
            raise ValueError(
                f"Unknown mode {mode_name!r}; expected one of {list(MODE_MAP_INV)}")
        await self._write_desired({HP_FIELD_MODE: code})

    async def async_set_heating_priority(self, on: bool) -> None:
        """Toggle the 'heating priority' aux setting (hp field).

        Mirrors HpmEquipmentSettingsViewModel.onToggleHeatingPriorityChange.
        """
        await self._write_desired({HP_FIELD_HEATING_PRIORITY: 1 if on else 0})

    async def async_set_cooling_allowed(self, on: bool) -> None:
        """Toggle the 'allow cooling' aux setting (cl field).

        Mirrors HpmEquipmentSettingsViewModel.onToggleAllowCoolingChange.
        """
        await self._write_desired({HP_FIELD_COOL_ALLOWED: 1 if on else 0})


def _tenths_to_c(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v) / 10.0
    except (TypeError, ValueError):
        return None


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Return a new dict where `overlay` is merged into `base` recursively.
    Non-dict leaves in `overlay` overwrite those in `base`."""
    # Operate on a shallow copy so we don't mutate callers' data.
    out = dict(base) if isinstance(base, dict) else {}
    for k, v in overlay.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out
