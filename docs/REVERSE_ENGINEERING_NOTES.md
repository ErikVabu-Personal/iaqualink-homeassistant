# Reverse-engineering notes — iAqualink Z500 iQ

Captured from iAquaLink Android 7.3.1 (`iAquaLink_7.3.1_APKPure.xapk`,
package `com.zodiac.iaqualink`). Only static analysis was performed — no
live traffic capture — so a few values below are marked *(best guess)*
until confirmed against a real shadow dump.

## Bundle

```
iAquaLink_7.3.1_APKPure.xapk  (xapk_version 2)
├── com.zodiac.iaqualink.apk  (base)
│   ├── classes.dex, classes2..5.dex
│   ├── assets/{dev,test,stage,prod}/*_config.json
│   ├── assets/mock_iq20_home_api.json
│   └── assets/mock_icl_info.json
├── config.arm64_v8a.apk
├── config.en.apk
└── config.mdpi.apk
```

Interesting configs: `assets/prod/production_config.json` (extracted verbatim
below). No obfuscated secret keys — the only "API key" is the long-known
public client id `EOOEMOW4YR6QNB07`.

### Endpoint map (prod)

```jsonc
{
  "base": {
    "legacy":  "p-api.iaqualink.net",     // iAqualink 2.0 rev-1 devices
    "api":     "r-api.iaqualink.net",     // account / device list
    "fw_api":  "r-api.iaqualink.net",
    "shadow":  "prod.zodiac-io.com",      // device shadow v2 (HPM lives here)
    "aws_iot": "a1zi08qpbrtjyq-ats.iot.us-east-1.amazonaws.com",
    "web_socket": "prod-socket.zodiac-io.com",
    "wifi": "http://192.168.0.1"          // on-board WiFi hotspot
  },
  "relative": {
    "api_relative": {
      "login":           "/users/v1/login",
      "refresh":         "/users/v1/refresh",
      "sign_up":         "/users",
      "forgot_password": "/users/password",
      "devices":         "/devices.json",
      "devices_v2":      "/v2/devices.json",
      "new_add_system":  "/devices/v2/%s/add",
      "device_details":  "/devices/v2/%s/shadow",
      "firmware_update": "/devices/v1/%s/ota",
      "hpm_aux_services":"/devices/v2/%s/systemSetup",
      "robot_features":  "/devices/v2/%s/features",
      "system_address":  "/devices/v2/%s/site",
      "validate_sn":     "/devices/%s/validate",
      "device_sub_type": "/devices/v1/details"
    }
  }
}
```

### Auth flow

```
POST https://prod.zodiac-io.com/users/v1/login
Content-Type: application/json

{ "apikey": "EOOEMOW4YR6QNB07", "email": "...", "password": "..." }

200 OK
{
  "id": "...",
  "email": "...",
  "api_key": "EOOEMOW4YR6QNB07",
  "authentication_token": "<legacy cookie for r-api.iaqualink.net>",
  "userPoolOAuth": {
    "IdToken":      "<jwt>",     // Authorization: Bearer <IdToken> for prod.zodiac-io.com
    "AccessToken":  "<jwt>",
    "RefreshToken": "<string>",
    "ExpiresIn":    3600,
    "TokenType":    "Bearer"
  }
}
```

### Device list

```
GET https://r-api.iaqualink.net/devices.json?api_key=<api_key>&authentication_token=<authentication_token>

[
  {
    "id": 123456,
    "name": "Pool heat pump",
    "serial_number": "QP...........",
    "device_type":   "hpm",       // ←  this is how z500iq registers
    "created_at": "...",
    "online":     true,
    ...
  }
]
```

### Shadow (read)

```
GET https://prod.zodiac-io.com/devices/v2/{serial}/shadow
Authorization: Bearer <IdToken>

{
  "deviceId": "...",
  "ts": 1712345678,
  "state": {
    "reported": {
      "dt":  "hpm",
      "vr":  "1.2.3",          // firmware
      "equipment": {
        "hp_0": {              //  ← HPM device sub-object (best-guess key)
          "mode":   "heat",    //  heat | chill | auto | off
          "state":  "idle",    //  off | idle | heating | cooling | standby | boost
          "sp":     27,        //  setpoint
          "sp_min": 15,
          "sp_max": 32,
          "temp":    25,       //  water temperature
          "air_temp":18,       //  ambient
          "units":   "C"
        }
      },
      "aws":    { ... },       // IoT metadata
      "debug":  { ... }
    },
    "desired": { ... }          // echo of last desired state
  }
}
```

DEX evidence for the class graph (in `classes4.dex`):

```
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmReported
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmPostDesired
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmEquipment
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmSensorOne   (Sns1)
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmSensorTwo   (Sns2)
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpZero         ← hp_0 sub-object
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/Fw             ← firmware object
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/Hmi            ← HMI firmware
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/Pg             ← prog (?) state
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmDebug
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmAws
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmAuxRequest
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmAuxResponse
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmTempResponse
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmServiceInformationModel
com/zodiac/iaqualink/infinity/networkmodule/model/hpm/HpmAuxConfigurationModel
com/zodiac/iaqualink/infinity/iaqualinkandroid/aws/model/HpmModel
```

Setter/getter evidence (sample from DEX strings):

```
setChillAvailable / getChillAvailable / isChillAvailable
setChillSetPoint   / getChillSetPoint
setAirTemp         / getAirTemp
setHPMmode / getHPMmode  → "heat" / "chill" / "auto" / "off"
setHPMstatus / getHPMstatus → running state
setIsHPMPresent / getIsHPMPresent
setSilentModeStatus / getSilentModeStatus
heatPumpModeSelectionViewModelProvider
activity_heat_pump_mode_selection
```

### Shadow (write)

```
POST https://prod.zodiac-io.com/devices/v2/{serial}/shadow
Authorization: Bearer <IdToken>
Content-Type: application/json

{ "state": { "desired": { "equipment": { "hp_0": {
      "mode": "heat",       // heat | chill | auto | off
      "sp":   28            // setpoint (Celsius if units == "C")
} } } } }
```

### AWS IoT shadow (optional — for push updates)

- Endpoint: `a1zi08qpbrtjyq-ats.iot.us-east-1.amazonaws.com:443`
- WebSocket URL signed via SigV4 (Cognito Identity credentials obtained
  from the login response). Topics:
  - `$aws/things/{serial}/shadow/get`
  - `$aws/things/{serial}/shadow/get/accepted`
  - `$aws/things/{serial}/shadow/update`
  - `$aws/things/{serial}/shadow/update/accepted`

### On-device LAN endpoints (during WiFi join)

When the Z500 iQ is placed in hotspot mode it also exposes a plain HTTP
REST surface at `http://192.168.0.1`:

```
GET  /serialnumber/read
GET  /alldata/read
GET  /wifiscan/read
GET  /schedule/read
POST /wifijoin/write
POST /utctime/write
POST /timezone/write
POST /hotspottimer/write
```

Not used by this integration (it talks to the cloud), but handy for
debugging WiFi provisioning.
