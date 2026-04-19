"""Switches for the Z500 iQ: power + two aux-setting toggles.

* Power        — reads/writes the `state` field (0 = off, 1 = on), same
                 as HpmHomeViewModel.sendPowerOffRequest().
* Heating priority — writes `hp`  (HpmEquipmentSettingsViewModel
                 .onToggleHeatingPriorityChange). When this is on, the
                 heat pump is allowed to claim priority over other heat
                 sources (e.g. solar). Off = share with other sources.
* Allow cooling    — writes `cl`  (HpmEquipmentSettingsViewModel
                 .onToggleAllowCoolingChange). Required before the pump
                 will cool water below the setpoint.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL_FALLBACK
from .coordinator import Z500Coordinator


@dataclass(kw_only=True, frozen=True)
class Z500SwitchDescription(SwitchEntityDescription):
    is_on_fn: Callable[[Z500Coordinator], bool | None]
    set_fn: Callable[[Z500Coordinator, bool], Awaitable[None]]


_SWITCHES: tuple[Z500SwitchDescription, ...] = (
    Z500SwitchDescription(
        key="power",
        translation_key="power",
        name="Power",
        icon="mdi:heat-pump",
        is_on_fn=lambda c: c.get_power_on(),
        set_fn=lambda c, on: c.async_set_power(on),
    ),
    Z500SwitchDescription(
        key="heating_priority",
        translation_key="heating_priority",
        name="Heating priority",
        icon="mdi:priority-high",
        entity_category=EntityCategory.CONFIG,
        is_on_fn=lambda c: c.get_heating_priority(),
        set_fn=lambda c, on: c.async_set_heating_priority(on),
    ),
    Z500SwitchDescription(
        key="allow_cooling",
        translation_key="allow_cooling",
        name="Allow cooling",
        icon="mdi:snowflake",
        entity_category=EntityCategory.CONFIG,
        is_on_fn=lambda c: c.get_cooling_allowed(),
        set_fn=lambda c, on: c.async_set_cooling_allowed(on),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id].get("coordinator")
    if coordinator is None:
        return  # Not a heat-pump entry
    async_add_entities(Z500Switch(coordinator, d) for d in _SWITCHES)


class Z500Switch(CoordinatorEntity[Z500Coordinator], SwitchEntity):
    _attr_has_entity_name = True
    entity_description: Z500SwitchDescription

    def __init__(
        self,
        coordinator: Z500Coordinator,
        description: Z500SwitchDescription,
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
    def is_on(self) -> bool | None:
        return self.entity_description.is_on_fn(self.coordinator)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.entity_description.set_fn(self.coordinator, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.entity_description.set_fn(self.coordinator, False)
