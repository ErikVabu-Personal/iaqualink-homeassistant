"""Sensor entities exposing read-only heat pump telemetry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL_FALLBACK
from .coordinator import Z500Coordinator


@dataclass(kw_only=True, frozen=True)
class Z500SensorDescription(SensorEntityDescription):
    value_fn: Callable[[Z500Coordinator], float | int | str | None]


_DESCRIPTIONS: tuple[Z500SensorDescription, ...] = (
    Z500SensorDescription(
        key="water_temperature",
        translation_key="water_temperature",
        name="Water temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda c: c.get_water_temp(),
    ),
    Z500SensorDescription(
        key="air_temperature",
        translation_key="air_temperature",
        name="Air temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda c: c.get_air_temp(),
    ),
    Z500SensorDescription(
        key="setpoint",
        translation_key="setpoint",
        name="Setpoint",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda c: c.get_setpoint(),
    ),
    Z500SensorDescription(
        key="power",
        translation_key="power",
        name="Power draw",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        value_fn=lambda c: c.get_power_watts(),
    ),
    Z500SensorDescription(
        key="compressor_speed",
        translation_key="compressor_speed",
        name="Compressor speed",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value_fn=lambda c: c.get_compressor_speed_pct(),
    ),
    Z500SensorDescription(
        key="running_hours",
        translation_key="running_hours",
        name="Running hours",
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=lambda c: c.get_running_hours(),
    ),
    Z500SensorDescription(
        key="mode",
        translation_key="mode",
        name="Mode",
        value_fn=lambda c: c.get_mode(),
    ),
    Z500SensorDescription(
        key="status",
        translation_key="status",
        name="Status",
        value_fn=lambda c: c.get_status(),
    ),
    Z500SensorDescription(
        key="reason",
        translation_key="reason",
        name="Running reason",
        value_fn=lambda c: c.get_reason(),
    ),
    Z500SensorDescription(
        key="error_code",
        translation_key="error_code",
        name="Error code",
        value_fn=lambda c: c.get_error_code(),
    ),
    # -------- Diagnostics (refrigerant circuit / firmware / network) --------
    Z500SensorDescription(
        key="eev_position",
        translation_key="eev_position",
        name="Expansion valve",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_eev_position(),
    ),
    Z500SensorDescription(
        key="refrigerant_sensor_3",
        translation_key="refrigerant_sensor_3",
        name="Refrigerant sensor 3",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_refrigerant_sensor(3),
    ),
    Z500SensorDescription(
        key="refrigerant_sensor_4",
        translation_key="refrigerant_sensor_4",
        name="Refrigerant sensor 4",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_refrigerant_sensor(4),
    ),
    Z500SensorDescription(
        key="refrigerant_sensor_5",
        translation_key="refrigerant_sensor_5",
        name="Refrigerant sensor 5",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_refrigerant_sensor(5),
    ),
    Z500SensorDescription(
        key="wifi_rssi",
        translation_key="wifi_rssi",
        name="WiFi signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_rssi(),
    ),
    Z500SensorDescription(
        key="reboot_count",
        translation_key="reboot_count",
        name="Reboot count",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_reboot_count(),
    ),
    Z500SensorDescription(
        key="mqtt_disconnect_count",
        translation_key="mqtt_disconnect_count",
        name="MQTT disconnects",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_mqtt_disconnect_count(),
    ),
    Z500SensorDescription(
        key="timer_queue_full",
        translation_key="timer_queue_full",
        name="Timer queue overflows",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_timer_queue_full_count(),
    ),
    Z500SensorDescription(
        key="local_ip",
        translation_key="local_ip",
        name="Local IP",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_local_ip(),
    ),
    Z500SensorDescription(
        key="compressor_firmware",
        translation_key="compressor_firmware",
        name="Compressor firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_compressor_firmware(),
    ),
    Z500SensorDescription(
        key="fan_firmware",
        translation_key="fan_firmware",
        name="Fan firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.get_fan_firmware(),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    bucket = hass.data[DOMAIN][entry.entry_id]

    # Heat-pump sensors.
    coordinator = bucket.get("coordinator")
    if coordinator is not None:
        async_add_entities(Z500Sensor(coordinator, d) for d in _DESCRIPTIONS)

    # Robot sensors (imported here to avoid circular deps at module level).
    robot_coordinator = bucket.get("robot_coordinator")
    if robot_coordinator is not None:
        from .robot_sensor import RobotSensor, _DESCRIPTIONS as ROBOT_DESCRIPTIONS
        async_add_entities(
            RobotSensor(robot_coordinator, d) for d in ROBOT_DESCRIPTIONS)


class Z500Sensor(CoordinatorEntity[Z500Coordinator], SensorEntity):
    _attr_has_entity_name = True
    entity_description: Z500SensorDescription

    def __init__(
        self,
        coordinator: Z500Coordinator,
        description: Z500SensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.serial}_{description.key}"
        meta = coordinator.device_info_raw or {}
        self._attr_device_info = {
            "identifiers": {(DOMAIN, coordinator.serial)},
            "manufacturer": MANUFACTURER,
            "model": coordinator.get_model_variant()
                      or str(meta.get("device_type") or MODEL_FALLBACK),
            "name": meta.get("name") or f"Z500 iQ {coordinator.serial}",
            "serial_number": coordinator.serial,
        }

    @property
    def native_value(self) -> float | int | str | None:
        return self.entity_description.value_fn(self.coordinator)
