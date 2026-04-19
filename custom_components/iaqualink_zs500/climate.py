"""Climate entity for the Z500 iQ heat pump.

Field mapping (corrected after decompiling HpmHomeViewModel):

    state  = user's desired power      → drives HVACMode.OFF vs everything else
    status = device's running state    → maps to the active HVACMode + Action
    st     = user's selected mode      → exposed as preset_mode (boost/silent/smart)

When the user picks an HVAC mode in HA, we drive the `state` field
(0 = off, 1 = on). The Z500 doesn't have a separate "select heating vs.
cooling" knob; the unit chooses based on setpoint vs. water temperature
and on the `cl` (allow-cooling) flag.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODE_MAP, MODEL_FALLBACK
from .coordinator import Z500Coordinator

PRESET_SMART = "smart"
PRESET_BOOST = "boost"
PRESET_SILENT = "silent"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id].get("coordinator")
    if coordinator is None:
        return  # Not a heat-pump entry
    async_add_entities([Z500Climate(coordinator)])


class Z500Climate(CoordinatorEntity[Z500Coordinator], ClimateEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "heat_pump"
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_preset_modes = [PRESET_SMART, PRESET_SILENT, PRESET_BOOST]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: Z500Coordinator) -> None:
        super().__init__(coordinator)
        serial = coordinator.serial
        self._attr_unique_id = f"{serial}_climate"
        meta = coordinator.device_info_raw or {}
        self._attr_device_info = {
            "identifiers": {(DOMAIN, serial)},
            "manufacturer": MANUFACTURER,
            "model": coordinator.get_model_variant()
                      or str(meta.get("device_type") or MODEL_FALLBACK),
            "name": meta.get("name") or f"Z500 iQ {serial}",
            "serial_number": serial,
            "sw_version": coordinator.get_firmware(),
            "hw_version": coordinator.get_sku(),
        }

    # --- Temperatures ------------------------------------------------------
    @property
    def current_temperature(self) -> float | None:
        return self.coordinator.get_water_temp()

    @property
    def target_temperature(self) -> float | None:
        return self.coordinator.get_setpoint()

    @property
    def min_temp(self) -> float:
        return self.coordinator.get_min_setpoint()

    @property
    def max_temp(self) -> float:
        return self.coordinator.get_max_setpoint()

    @property
    def target_temperature_step(self) -> float:
        return 0.5

    # --- HVAC mode & action ------------------------------------------------
    @property
    def hvac_modes(self) -> list[HVACMode]:
        # OFF is always available. HEAT_COOL is the "on, let the unit decide"
        # state. HEAT and COOL are reflective of what the unit is currently
        # doing — we keep them so HA's UI shows the right icon when the
        # device picks a direction.
        modes = [HVACMode.OFF, HVACMode.HEAT_COOL, HVACMode.HEAT]
        if self.coordinator.get_chill_available():
            modes.append(HVACMode.COOL)
        return modes

    @property
    def hvac_mode(self) -> HVACMode | None:
        # Authoritative source of "is the unit on" is the `state` field.
        power = self.coordinator.get_power_on()
        if power is False:
            return HVACMode.OFF
        # Reflect the device's *actual* running state where possible.
        status = self.coordinator.get_status()
        if status == "heating":
            return HVACMode.HEAT
        if status == "cooling":
            return HVACMode.COOL
        # Includes status == "standby" / "off-but-state-on" / unknown
        return HVACMode.HEAT_COOL

    @property
    def hvac_action(self) -> HVACAction | None:
        if self.coordinator.get_power_on() is False:
            return HVACAction.OFF
        status = self.coordinator.get_status()
        if status == "heating":
            return HVACAction.HEATING
        if status == "cooling":
            return HVACAction.COOLING
        if status == "standby":
            return HVACAction.IDLE
        if status == "off":
            return HVACAction.OFF
        return None

    # --- Preset (smart / silent / boost) -----------------------------------
    @property
    def preset_mode(self) -> str | None:
        return self.coordinator.get_mode()

    # --- Diagnostics on the entity -----------------------------------------
    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        attrs: dict[str, Any] = {
            "air_temperature": c.get_air_temp(),
            "power_w": c.get_power_watts(),
            "running_hours": c.get_running_hours(),
            "compressor_speed_pct": c.get_compressor_speed_pct(),
            "fan_on": c.get_fan_on(),
            "running_reason": c.get_reason(),
            "reason_code": c.get_reason_code(),
            "error_code": c.get_error_code(),
            "firmware": c.get_firmware(),
            "heating_capacity": c.get_heating_capacity(),
            "water_sensor_state": c.get_water_sensor_state(),
            "air_sensor_state": c.get_air_sensor_state(),
            "raw_state": c.get_power_code(),
            "raw_status": c.get_status_code(),
            "raw_mode": c.get_mode_code(),
        }
        return {k: v for k, v in attrs.items() if v is not None}

    # --- Setters -----------------------------------------------------------
    async def async_set_temperature(self, **kwargs: Any) -> None:
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is not None:
            await self.coordinator.async_set_setpoint(float(temp))

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        # We can only drive on/off via `state`. The unit picks heat/cool
        # automatically based on setpoint vs. water temperature.
        await self.coordinator.async_set_power(hvac_mode != HVACMode.OFF)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self.coordinator.async_set_mode_name(preset_mode)

    async def async_turn_on(self) -> None:
        await self.coordinator.async_set_power(True)

    async def async_turn_off(self) -> None:
        await self.coordinator.async_set_power(False)
