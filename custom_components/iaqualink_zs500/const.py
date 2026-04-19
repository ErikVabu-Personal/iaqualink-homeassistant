"""Constants for the iAqualink Z500 iQ (ZS500) integration.

The shadow field semantics below were pinned by decompiling the iAquaLink
Android app (version 7.3.1) and observing live traffic against a real ZS500
on firmware 15.8.0. Notably:

    hp_0.state   = user's desired power flag (0 = off, 1 = on)
    hp_0.status  = device's actual running state
                   (0 = off, 1 = standby, 2 = heating, 3 = cooling)
    hp_0.st      = user-selected mode
                   (0 = boost, 1 = silent, 2 = smart)
    hp_0.tsp     = setpoint in tenths of a degree Celsius
    hp_0.sns_1   = {type:"water", value:<tenths °C>, state:"connected"}
    hp_0.sns_2   = {type:"air",   value:<tenths °C>, state:"connected"}
    hp_0.reason  = running-reason enum (see HPM_REASON below)
    hp_0.hp      = heat-pump-enabled self-report (read-only)
    hp_0.cl      = "allow cooling" license flag
"""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "iaqualink_zs500"
MANUFACTURER: Final = "Zodiac"
MODEL_FALLBACK: Final = "Z500 iQ (ZS500)"

CONF_EMAIL: Final = "email"
CONF_PASSWORD: Final = "password"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_SERIAL: Final = "serial"

DEFAULT_SCAN_INTERVAL_SEC: Final = 60  # used only for backup REST polling

# ----------------------------------------------------------------------------
# iAqualink REST (account + device list) — kept for login and enumeration.
# Shadow read/write is now done via AWS IoT MQTT, not REST.
# ----------------------------------------------------------------------------
IAQUALINK_API_KEY: Final = "EOOEMOW4YR6QNB07"
LOGIN_URL: Final = "https://prod.zodiac-io.com/users/v1/login"
REFRESH_URL: Final = "https://prod.zodiac-io.com/users/v1/refresh"
DEVICES_URL: Final = "https://r-api.iaqualink.net/devices.json"
SHADOW_URL: Final = "https://prod.zodiac-io.com/devices/v1/{serial}/shadow"

USER_AGENT: Final = "iAquaLink/7.3.1 (Linux; Android 14)"

# ----------------------------------------------------------------------------
# AWS IoT MQTT (shadow transport used by the mobile app, from prod config
# assets/prod/production_config.json inside the APK).
# ----------------------------------------------------------------------------
IOT_ENDPOINT: Final = "a1zi08qpbrtjyq-ats.iot.us-east-1.amazonaws.com"
IOT_REGION: Final = "us-east-1"

TOPIC_SHADOW_UPDATE: Final = "$aws/things/{serial}/shadow/update"
TOPIC_SHADOW_UPDATE_ACCEPTED: Final = "$aws/things/{serial}/shadow/update/accepted"
TOPIC_SHADOW_UPDATE_REJECTED: Final = "$aws/things/{serial}/shadow/update/rejected"
TOPIC_SHADOW_UPDATE_DOCUMENTS: Final = "$aws/things/{serial}/shadow/update/documents"
TOPIC_SHADOW_GET: Final = "$aws/things/{serial}/shadow/get"
TOPIC_SHADOW_GET_ACCEPTED: Final = "$aws/things/{serial}/shadow/get/accepted"
TOPIC_SHADOW_GET_REJECTED: Final = "$aws/things/{serial}/shadow/get/rejected"

# ----------------------------------------------------------------------------
# HPM shadow schema
# ----------------------------------------------------------------------------
EQUIPMENT_KEY: Final = "hp_0"

# --- The `state` field (user's desired power) ---
POWER_OFF: Final = 0
POWER_ON: Final = 1
POWER_MAP = {POWER_OFF: "off", POWER_ON: "on"}

# --- The `status` field (device's actual running state) ---
STATUS_OFF: Final = 0
STATUS_STANDBY: Final = 1
STATUS_HEATING: Final = 2
STATUS_COOLING: Final = 3
STATUS_MAP = {
    STATUS_OFF: "off",
    STATUS_STANDBY: "standby",
    STATUS_HEATING: "heating",
    STATUS_COOLING: "cooling",
}

# --- The `st` field (user's selected mode) ---
MODE_BOOST: Final = 0
MODE_SILENT: Final = 1
MODE_SMART: Final = 2
MODE_MAP = {MODE_BOOST: "boost", MODE_SILENT: "silent", MODE_SMART: "smart"}
MODE_MAP_INV = {v: k for k, v in MODE_MAP.items()}

# --- The `reason` field (running-reason enum from APK strings) ---
HPM_REASON = {
    0: "none",
    1: "no_flow",
    2: "defrosting",
    3: "temp_buffer",
    4: "cool_mode_off",
    5: "too_hot_or_too_cold",
    6: "starting_or_stopping_cycle",
    7: "remote_contact_off",
    8: "compressor_buffer",
}

# Per-field locations
HP_FIELD_POWER: Final = "state"      # 0 / 1  (desired on/off)
HP_FIELD_STATUS: Final = "status"    # 0 / 1 / 2 / 3 (running)
HP_FIELD_MODE: Final = "st"          # 0 / 1 / 2 (boost/silent/smart)
HP_FIELD_REASON: Final = "reason"
HP_FIELD_TSP: Final = "tsp"          # tenths of °C
HP_FIELD_HEATING_PRIORITY: Final = "hp"  # writable toggle (aux setting)
HP_FIELD_COOL_ALLOWED: Final = "cl"      # writable toggle (aux setting)
HP_FIELD_FAN: Final = "fan"
HP_FIELD_POWER_W: Final = "power"
HP_FIELD_CMPR_SPEED: Final = "cmprSpd"
HP_FIELD_RUNNING_HOURS: Final = "runningHours"
HP_FIELD_ERROR_CODE: Final = "errorCode"
HP_FIELD_MD: Final = "md"
HP_FIELD_HS: Final = "hs"
HP_FIELD_VR: Final = "vr"
HP_FIELD_CMPR_VR: Final = "cmpVr"
HP_FIELD_FAN_VR: Final = "fanVr"
HP_FIELD_EEV: Final = "EEV"
HP_FIELD_DIAGNOSTIC: Final = "diagnostic"
HP_FIELD_DEBUG: Final = "debug"      # nested object

# Top-level reported fields
REPORTED_FIELD_RSSI: Final = "rssi"
REPORTED_FIELD_IP: Final = "ip"
REPORTED_FIELD_SKU: Final = "sku"
REPORTED_FIELD_OTA_PROGRESS: Final = "otaProgress"
REPORTED_FIELD_OTA_STATUS: Final = "otaStatus"

# Setpoint bounds — matches the mobile app's slider.
DEFAULT_MIN_TEMP_C: Final = 15.0
DEFAULT_MAX_TEMP_C: Final = 32.0

# ----------------------------------------------------------------------------
# Zodiac WebSocket relay (for VRF robots / non-HPM devices)
# ----------------------------------------------------------------------------
SOCKET_URL: Final = "wss://prod-socket.zodiac-io.com/devices"

# VRF robot device types (as returned in the device list)
VRF_DEVICE_TYPES: Final = frozenset({"vr", "vrf", "cyc", "cyclonext", "cb"})

# Robot cleaning cycle codes
ROBOT_CYCLE_FLOOR: Final = 0       # Quick / floor only
ROBOT_CYCLE_SMART: Final = 1       # Smart clean
ROBOT_CYCLE_FLOOR_WALLS: Final = 2 # Deep / floor + walls
ROBOT_CYCLE_WATERLINE: Final = 3   # Waterline
ROBOT_CYCLE_CUSTOM: Final = 4      # Custom
