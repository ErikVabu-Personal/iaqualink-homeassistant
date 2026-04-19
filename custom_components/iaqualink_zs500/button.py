"""Button entities for VRF robot steering and lift controls.

Remote steering directions (rmt_ctrl / setRemoteSteeringControl):
    0 = stop
    1 = forward
    2 = backward
    3 = left
    4 = right

Lift control (liftControl / setLiftSteeringControl):
    0 = stop
    1 = up (out of water)
    2 = down (into water)

These are momentary commands — press to move, press stop to halt.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .robot_coordinator import RobotCoordinator


@dataclass(kw_only=True, frozen=True)
class RobotButtonDescription(ButtonEntityDescription):
    press_fn: Callable[[RobotCoordinator], Awaitable[None]]


_BUTTONS: tuple[RobotButtonDescription, ...] = (
    # --- Remote steering ---
    RobotButtonDescription(
        key="steer_forward",
        name="Steer forward",
        icon="mdi:arrow-up-bold",
        press_fn=lambda c: c.async_set_remote_control(1),
    ),
    RobotButtonDescription(
        key="steer_backward",
        name="Steer backward",
        icon="mdi:arrow-down-bold",
        press_fn=lambda c: c.async_set_remote_control(2),
    ),
    RobotButtonDescription(
        key="steer_left",
        name="Steer left",
        icon="mdi:arrow-left-bold",
        press_fn=lambda c: c.async_set_remote_control(3),
    ),
    RobotButtonDescription(
        key="steer_right",
        name="Steer right",
        icon="mdi:arrow-right-bold",
        press_fn=lambda c: c.async_set_remote_control(4),
    ),
    RobotButtonDescription(
        key="steer_stop",
        name="Steer stop",
        icon="mdi:stop",
        press_fn=lambda c: c.async_set_remote_control(0),
    ),
    # --- Lift control ---
    RobotButtonDescription(
        key="lift_up",
        name="Lift up",
        icon="mdi:arrow-up-bold-outline",
        press_fn=lambda c: c.async_set_lift_control(1),
    ),
    RobotButtonDescription(
        key="lift_down",
        name="Lift down",
        icon="mdi:arrow-down-bold-outline",
        press_fn=lambda c: c.async_set_lift_control(2),
    ),
    RobotButtonDescription(
        key="lift_stop",
        name="Lift stop",
        icon="mdi:stop-circle-outline",
        press_fn=lambda c: c.async_set_lift_control(0),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    bucket = hass.data[DOMAIN][entry.entry_id]
    coordinator = bucket.get("robot_coordinator")
    if coordinator is None:
        return  # Not a robot entry
    async_add_entities(RobotButton(coordinator, d) for d in _BUTTONS)


class RobotButton(CoordinatorEntity[RobotCoordinator], ButtonEntity):
    _attr_has_entity_name = True
    entity_description: RobotButtonDescription

    def __init__(
        self,
        coordinator: RobotCoordinator,
        description: RobotButtonDescription,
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

    async def async_press(self) -> None:
        await self.entity_description.press_fn(self.coordinator)
