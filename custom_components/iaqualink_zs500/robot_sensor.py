"""Sensor entities for VRF pool robot diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .robot_coordinator import RobotCoordinator


@dataclass(kw_only=True, frozen=True)
class RobotSensorDescription(SensorEntityDescription):
    value_fn: Callable[[RobotCoordinator], float | int | str | None]


_DESCRIPTIONS: tuple[RobotSensorDescription, ...] = (
    RobotSensorDescription(
        key="robot_state",
        translation_key="robot_state",
        name="State",
        value_fn=lambda c: {0: "idle", 1: "cleaning", 2: "returning"}.get(
            c.get_state() or 0, f"unknown ({c.get_state()})"),
    ),
    RobotSensorDescription(
        key="robot_cycle",
        translation_key="robot_cycle",
        name="Cleaning mode",
        value_fn=lambda c: c.get_cycle_name(),
    ),
    RobotSensorDescription(
        key="robot_canister",
        translation_key="robot_canister",
        name="Canister",
        icon="mdi:basket-outline",
        value_fn=lambda c: {0: "full", 1: "ok"}.get(
            c.get_canister()) if c.get_canister() is not None else None,
    ),
    RobotSensorDescription(
        key="robot_error_code",
        translation_key="robot_error_code",
        name="Error code",
        value_fn=lambda c: c.get_error_code(),
    ),
    RobotSensorDescription(
        key="robot_error_state",
        translation_key="robot_error_state",
        name="Error state",
        value_fn=lambda c: c.get_error_state(),
    ),
    RobotSensorDescription(
        key="robot_total_hours",
        translation_key="robot_total_hours",
        name="Total hours",
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=lambda c: c.get_total_hours(),
    ),
    RobotSensorDescription(
        key="robot_firmware",
        translation_key="robot_firmware",
        name="Robot firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_firmware(),
    ),
    RobotSensorDescription(
        key="robot_device_firmware",
        translation_key="robot_device_firmware",
        name="Device firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_device_firmware(),
    ),
    RobotSensorDescription(
        key="robot_equipment_id",
        translation_key="robot_equipment_id",
        name="Equipment ID",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_equipment_id(),
    ),
)


class RobotSensor(CoordinatorEntity[RobotCoordinator], SensorEntity):
    _attr_has_entity_name = True
    entity_description: RobotSensorDescription

    def __init__(
        self,
        coordinator: RobotCoordinator,
        description: RobotSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.serial}_{description.key}"
        meta = coordinator.device_info_raw or {}
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.serial)},
            "manufacturer": MANUFACTURER,
            "model": meta.get("name") or "Alpha iQ Robot",
            "name": meta.get("name") or f"Robot {coordinator.serial}",
            "serial_number": coordinator.serial,
        }

    @property
    def native_value(self) -> float | int | str | None:
        return self.entity_description.value_fn(self.coordinator)
