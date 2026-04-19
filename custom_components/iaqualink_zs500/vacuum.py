"""Vacuum entity for the Zodiac Alpha iQ / VRF pool robot.

Maps the robot's state and cleaning modes to Home Assistant's
StateVacuumEntity interface.

Robot state field values (from live observation + APK analysis):
    state=0 → idle (docked / not running)
    state=1 → cleaning
    state=2 → returning to dock / lifting

Cleaning cycle (prCyc) values:
    0 → floor (quick clean)
    1 → smart
    2 → floor_walls (deep clean)
    3 → waterline
    4 → custom
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.vacuum import (
    StateVacuumEntity,
    VacuumEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .robot_coordinator import RobotCoordinator

# Map robot state integers to HA vacuum states.
_STATE_MAP = {
    0: "docked",
    1: "cleaning",
    2: "returning",
}

# Fan speed labels = cleaning mode names for the UI.
FAN_SPEED_LIST = ["floor", "smart", "floor_walls", "waterline", "custom"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    bucket = hass.data[DOMAIN][entry.entry_id]
    coordinator = bucket.get("robot_coordinator")
    if coordinator is None:
        return  # Not a robot entry
    async_add_entities([RobotVacuum(coordinator)])


class RobotVacuum(CoordinatorEntity[RobotCoordinator], StateVacuumEntity):
    """Pool robot represented as a vacuum entity."""

    _attr_has_entity_name = True
    _attr_name = "Robot"
    _attr_supported_features = (
        VacuumEntityFeature.START
        | VacuumEntityFeature.STOP
        | VacuumEntityFeature.RETURN_HOME
        | VacuumEntityFeature.FAN_SPEED
        | VacuumEntityFeature.STATE
    )
    _attr_fan_speed_list = FAN_SPEED_LIST

    def __init__(self, coordinator: RobotCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.serial}_vacuum"
        meta = coordinator.device_info_raw or {}
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.serial)},
            "manufacturer": MANUFACTURER,
            "model": meta.get("name") or "Alpha iQ Robot",
            "name": meta.get("name") or f"Robot {coordinator.serial}",
            "serial_number": coordinator.serial,
            "sw_version": coordinator.get_firmware(),
        }

    @property
    def state(self) -> str | None:
        s = self.coordinator.get_state()
        if s is None:
            return None
        return _STATE_MAP.get(s, "cleaning" if s > 0 else "idle")

    @property
    def fan_speed(self) -> str | None:
        return self.coordinator.get_cycle_name()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        attrs: dict[str, Any] = {}
        if c.get_error_state() is not None:
            attrs["error_state"] = c.get_error_state()
        if c.get_error_code() is not None:
            attrs["error_code"] = c.get_error_code()
        if c.get_canister() is not None:
            attrs["canister"] = c.get_canister()
        if c.get_total_hours() is not None:
            attrs["total_hours"] = c.get_total_hours()
        if c.get_cycle_start_time() is not None:
            attrs["cycle_start_time"] = c.get_cycle_start_time()
        if c.get_equipment_id() is not None:
            attrs["equipment_id"] = c.get_equipment_id()
        durations = c.get_durations()
        if durations:
            attrs["durations"] = durations
        return attrs

    async def async_start(self, **kwargs: Any) -> None:
        """Start cleaning (SET_CLEANER_STATE with state=1)."""
        await self.coordinator.async_start()

    async def async_stop(self, **kwargs: Any) -> None:
        """Stop cleaning (SET_CLEANING_MODE with prCyc=0)."""
        await self.coordinator.async_stop()

    async def async_return_to_base(self, **kwargs: Any) -> None:
        """Stop cleaning — the robot returns to its start position."""
        await self.coordinator.async_stop()

    async def async_set_fan_speed(self, fan_speed: str, **kwargs: Any) -> None:
        """Change the cleaning mode."""
        code = RobotCoordinator.CYCLE_MAP_INV.get(fan_speed)
        if code is not None:
            await self.coordinator.async_set_cleaning_mode(code)
