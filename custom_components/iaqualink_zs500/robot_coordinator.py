"""Push-driven coordinator for VRF pool robots.

State arrives via the Zodiac WebSocket relay (not AWS IoT MQTT).
``update_interval`` is None — entities are refreshed the moment
a StateStreamer or Authorization message arrives.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DOMAIN
from .socket_client import ZodiacSocketClient

_LOGGER = logging.getLogger(__name__)


class RobotCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """One coordinator per VRF robot device."""

    def __init__(
        self,
        hass: HomeAssistant,
        serial: str,
        device_info: dict[str, Any],
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_robot_{serial}",
            update_interval=None,  # push-driven
        )
        self.serial = serial
        self.device_info_raw = device_info
        self._ws: ZodiacSocketClient | None = None

    def attach_ws(self, client: ZodiacSocketClient) -> None:
        self._ws = client

    # ------------------------------------------------------------------
    # Push entry point (called from ZodiacSocketClient)
    # ------------------------------------------------------------------
    async def async_handle_state(self, state: dict[str, Any]) -> None:
        """Merge an incoming state payload and notify listeners."""
        reported = (((state.get("state") or {}).get("reported")) or None)
        if reported is None:
            _LOGGER.debug("Robot state had no reported section; ignoring")
            return

        merged = _deep_merge(self.data or {}, {"state": {"reported": reported}})
        self.async_set_updated_data(merged)

    def apply_optimistic(self, patch: dict[str, Any]) -> None:
        """Patch in-memory robot state for instant UI feedback."""
        if not self.data:
            return
        self.data.setdefault("state", {}).setdefault("reported", {}) \
            .setdefault("equipment", {}) \
            .setdefault("robot", {}) \
            .update(patch)
        self.async_set_updated_data(self.data)

    # ------------------------------------------------------------------
    # State accessors
    # ------------------------------------------------------------------
    def _reported(self) -> dict[str, Any]:
        return (((self.data or {}).get("state") or {}).get("reported") or {})

    def _robot(self) -> dict[str, Any]:
        eq = self._reported().get("equipment") or {}
        return eq.get("robot") or {}

    # --- Running state ---
    def get_state(self) -> int | None:
        """Robot state: 0=idle, 1=cleaning, 2=returning, etc."""
        v = self._robot().get("state")
        return int(v) if v is not None else None

    def is_cleaning(self) -> bool:
        """True if the robot is actively running a cycle."""
        s = self.get_state()
        return s is not None and s > 0

    # --- Cleaning cycle / mode ---
    CYCLE_MAP = {
        0: "floor",        # Quick / floor only
        1: "smart",        # Smart clean
        2: "floor_walls",  # Deep / floor+walls
        3: "waterline",    # Waterline
        4: "custom",       # Custom cycle
    }
    CYCLE_MAP_INV = {v: k for k, v in CYCLE_MAP.items()}

    def get_cycle_code(self) -> int | None:
        v = self._robot().get("prCyc")
        return int(v) if v is not None else None

    def get_cycle_name(self) -> str | None:
        code = self.get_cycle_code()
        return self.CYCLE_MAP.get(code) if code is not None else None

    # --- Canister / filter ---
    def get_canister(self) -> int | None:
        """Canister/filter status: 1=ok, 0=needs attention (likely)."""
        v = self._robot().get("canister")
        return int(v) if v is not None else None

    # --- Error state ---
    def get_error_state(self) -> int | None:
        v = self._robot().get("errorState")
        return int(v) if v is not None else None

    def get_error_code(self) -> int | None:
        v = self._robot().get("errorCode")
        return int(v) if v is not None else None

    def has_error(self) -> bool:
        return (self.get_error_state() or 0) != 0

    # --- Steering controls ---
    def get_lift_control(self) -> int | None:
        v = self._robot().get("liftControl")
        return int(v) if v is not None else None

    def get_remote_control(self) -> int | None:
        v = self._robot().get("rmt_ctrl")
        return int(v) if v is not None else None

    # --- Sensors ---
    def get_sensor(self, n: int) -> dict[str, Any] | None:
        sensors = self._robot().get("sensors") or {}
        return sensors.get(f"sns_{n}")

    # --- Durations (minutes) ---
    def get_durations(self) -> dict[str, int]:
        return self._robot().get("durations") or {}

    # --- Total runtime ---
    def get_total_hours(self) -> int | None:
        v = self._robot().get("totalHours")
        return int(v) if v is not None else None

    # --- Firmware ---
    def get_firmware(self) -> str | None:
        return self._robot().get("vr")

    def get_device_firmware(self) -> str | None:
        return self._reported().get("vr")

    # --- Equipment ID ---
    def get_equipment_id(self) -> str | None:
        return self._robot().get("equipmentId")

    # --- Misc ---
    def get_stepper(self) -> int | None:
        v = self._robot().get("stepper")
        return int(v) if v is not None else None

    def get_cycle_start_time(self) -> int | None:
        v = self._robot().get("cycleStartTime")
        return int(v) if v is not None else None

    def get_custom_cycle_type(self) -> int | None:
        v = self._robot().get("customCyc")
        return int(v) if v is not None else None

    def get_custom_intensity(self) -> int | None:
        v = self._robot().get("customIntensity")
        return int(v) if v is not None else None

    def get_diagnostic(self) -> int | None:
        v = self._robot().get("diagnostic")
        return int(v) if v is not None else None

    # --- EBox data (serial numbers / part numbers) ---
    def get_ebox_data(self) -> dict[str, Any]:
        return self._reported().get("eboxData") or {}

    # ------------------------------------------------------------------
    # Writers (go through the WebSocket relay)
    # ------------------------------------------------------------------
    async def _send(self, action: str, payload: dict[str, Any]) -> None:
        if self._ws is None:
            raise RuntimeError("WebSocket client not attached to coordinator")
        await self._ws.send_command(self.serial, action, payload)

    def _shadow_robot(self, robot_fields: dict[str, Any]) -> dict[str, Any]:
        """Wrap robot fields in the shadow desired structure that the server
        expects: ``{state:{desired:{equipment:{robot:{...}}}}}``
        (matches VrfPostRequest → Gson().toJson() from the app)."""
        return {
            "state": {
                "desired": {
                    "equipment": {
                        "robot": robot_fields,
                    }
                }
            }
        }

    async def async_start(self) -> None:
        """Start the robot (mirrors onStartClick → SET_CLEANER_STATE
        with getPostObject(1))."""
        await self._send(
            "setCleanerState",
            self._shadow_robot({"state": 1}),
        )
        self.apply_optimistic({"state": 1})

    async def async_stop(self) -> None:
        """Stop the robot (mirrors stopRobot → SET_CLEANING_MODE
        with getPostObject(0))."""
        await self._send(
            "setCleaningMode",
            self._shadow_robot({"prCyc": 0}),
        )
        self.apply_optimistic({"state": 0})

    async def async_set_cleaning_mode(self, cycle_code: int) -> None:
        """Set the cleaning cycle mode (0=floor, 1=smart, 2=floor_walls,
        3=waterline, 4=custom).
        Mirrors SET_CLEANING_MODE with getPostObject(CleanMode)."""
        await self._send(
            "setCleaningMode",
            self._shadow_robot({"prCyc": cycle_code}),
        )
        self.apply_optimistic({"prCyc": cycle_code})

    async def async_set_lift_control(self, direction: int) -> None:
        """Lift steering: 0=stop, 1=up, 2=down."""
        await self._send(
            "setLiftSteeringControl",
            self._shadow_robot({"liftControl": direction}),
        )

    async def async_set_remote_control(self, direction: int) -> None:
        """Remote steering: 0=stop, 1=forward, 2=back, 3=left, 4=right."""
        await self._send(
            "setRemoteSteeringControl",
            self._shadow_robot({"rmt_ctrl": direction}),
        )


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    out = dict(base) if isinstance(base, dict) else {}
    for k, v in overlay.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out
