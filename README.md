# iAqualink Z500 iQ & VRF Robot — Home Assistant Integration

Custom Home Assistant integration for Zodiac pool equipment connected via the iAqualink cloud, including:

- **Zodiac Z500 iQ (ZS500) heat pumps** — full climate control (temperature, mode, power)
- **Zodiac Alpha iQ / VRF pool robots** — vacuum entity with start/stop, cleaning modes, steering & lift controls

## Features

### Heat Pump (ZS500)
- Climate entity with heating/cooling modes and presets (boost, silent, smart)
- Temperature setpoint control (15-32 C)
- Sensors: water/air temperature, power draw, compressor speed, running hours, error codes, WiFi signal, firmware versions
- Switches: power, heating priority, allow cooling
- Push-driven via AWS IoT MQTT (no polling, instant updates)

### Pool Robot (Alpha iQ / VRF)
- Vacuum entity with start/stop and return-to-base
- Cleaning modes: floor (quick), smart, floor+walls (deep), waterline, custom
- Steering controls: forward, backward, left, right, stop
- Lift controls: up, down, stop
- Sensors: state, cleaning mode, canister status, error code, total hours, firmware
- Push-driven via Zodiac WebSocket relay

## Installation

1. Copy the `custom_components/iaqualink_zs500/` folder into your Home Assistant `config/custom_components/` directory.
2. Restart Home Assistant.
3. Go to **Settings > Integrations > Add Integration** and search for **iAqualink**.
4. Sign in with your iAqualink app credentials.
5. Select the device to add (heat pump or robot). You can add multiple devices.

## Requirements

- Home Assistant 2024.1+
- An iAqualink account with a connected Zodiac device
- Internet access (cloud-based integration)

## Protocol Details

This integration was built by reverse-engineering the iAqualink Android app (v7.3.1). It uses two transport mechanisms:

- **Heat pumps**: AWS IoT MQTT over WebSocket with SigV4 authentication, communicating via the AWS IoT Device Shadow protocol.
- **Pool robots**: Zodiac WebSocket relay (`wss://prod-socket.zodiac-io.com/devices`) with IdToken authentication, using a custom subscribe/command protocol.

## Disclaimer

This is an unofficial integration. It is not affiliated with, endorsed by, or supported by Zodiac/Fluidra/Jandy. Use at your own risk.
