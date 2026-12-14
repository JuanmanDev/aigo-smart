# AigoSmart for Home Assistant (unofficial)

<p align="center">
  <img src="docs/logo.png" width="120" alt="AigoSmart logo (extracted from the official Android app)">
</p>

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg?style=for-the-badge)](https://github.com/hacs/integration)
[![Validate](https://img.shields.io/github/actions/workflow/status/JuanmanDev/aigo-smart/validate.yml?branch=master&style=for-the-badge)](https://github.com/JuanmanDev/aigo-smart/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)
[![GitHub Release](https://img.shields.io/github/v/release/JuanmanDev/aigo-smart?style=for-the-badge)](https://github.com/JuanmanDev/aigo-smart/releases)
[![Tests](https://img.shields.io/github/actions/workflow/status/JuanmanDev/aigo-smart/validate.yml?branch=master&label=tests&style=for-the-badge)](python_client/tests)

Control your **Aigostar smart-home devices** (lights, plugs, heaters, air
conditioners, fans, fan-lights, air fryers, pet fountains and feeders...) directly
from Home Assistant — via the **AigoSmart cloud** and, where the device allows
it, **locally over your LAN**.

Everything here was built by **reverse engineering the AigoSmart Android app**
(v2.15.6) — the full protocol documentation lives in
[`analysis/REVERSE_ENGINEERING.md`](analysis/REVERSE_ENGINEERING.md).

> **Fun fact:** AigoSmart is *not* a Tuya system. Despite Tuya-OEM chips in some
> devices, the cloud is **Alibaba Cloud IoT** and the local protocol is
> **ALCS** (Alibaba Local Channel Service, CoAP over UDP).

## Screenshots

<p align="center">
  <img src="screenshots/list.jpeg" width="320" alt="AigoSmart shown in the Home Assistant integrations list">
  &nbsp;&nbsp;
  <img src="screenshots/devices.jpeg" width="600" alt="AigoSmart device list — 3 CCT panel lights across 3 rooms">
</p>
<p align="center">
  <img src="screenshots/add.jpeg" width="260" alt="Login / config-flow dialog — enter your AigoSmart email and password">
  &nbsp;&nbsp;
  <img src="screenshots/ccr.jpeg" width="200" alt="CCT light control card — colour temperature (warm) mode">
  &nbsp;&nbsp;
  <img src="screenshots/level.jpeg" width="200" alt="CCT light control card — brightness / level mode">
  &nbsp;&nbsp;
  <img src="screenshots/aquarium.png" width="200" alt="Smart Aquarium device page — controls and sensors (tested by @bduartept1)">
</p>

## Features

- **Account login** — the same email + password you use in the AigoSmart app
  (with automatic email verification-code handling)
- **Automatic device discovery** — devices you add to the app appear in Home
  Assistant within minutes, no reload needed
- **Add devices from Home Assistant** — guided Add-Device flow that finds devices
  in pairing mode via **Bluetooth** and **WiFi**, and **provisions them over BLE**
  (sends WiFi credentials to the device + binds it to your AigoSmart account).
  Works through **ESPHome bluetooth proxy** — HA doesn't need its own BLE adapter.
- **Local reads** (experimental, off by default) — reads each device's state
  directly over your LAN (ALCS: encrypted CoAP, the same protocol as
  Alibaba's device SDK) and falls back to the cloud whenever the device
  doesn't answer locally. Commands keep going through the cloud, so the
  AigoSmart app stays in sync. See [Local control](#local-control-experimental)
- **Full colour support** — colour property detected by *shape* from each
  device TSL model (Wi-Fi HSVColor and BLE Mesh RGB/HSL structs both work,
  with per-product 16-bit ranges) — colour engine from
  [hass-aigosmart](https://github.com/andreazllin/hass-aigosmart)
- **Fans done right** — speed 1-3, preset modes (Normal/Natural/Sleep),
  oscillation, auto-off timer (number), key-beep switch
- **Ceiling fan-lights** (`fanLight`, e.g. `a180PpkuyP6` / `a1aeYLqeLsb`) —
  separate Fan (6 speeds, Normal/Natural/Sleep/Fresh, direction) and Light
  (brightness, colour temperature, colour on RGBCCT) entities, timer in minutes
- **Kettles** — exposed as water_heater (target temperature, on/off)
- **Air fryers** (`a1MqVKrp9JA`) — start/stop, program, temperature, cook
  time, flip reminder and delay start, plus status / error / flip / lid
  sensors. ⚠️ Turning **Cooking** on starts the heating element remotely,
  exactly like the app does — only automate it with the basket in place.
- **Pet water fountains** (`petWaterFountain`, e.g. `a163VQp0e0e` / Nobleza
  S40101N34) — pump on/off, mode (continuous / intermittent), flow
  (low / medium / high), water level, days until filter change and cleaning,
  reset buttons for both, editable filter / cleaning intervals, and on/off
  alerts **Water low**, **Filter change due** and **Cleaning due**. Some
  fountains apply changes but never report them back, so the AigoSmart app
  keeps showing the old settings; Home Assistant shows what it last set until
  the fountain reports a new value
- **Pet feeders** (`petFeeder`, e.g. `a1xEttfYqF2`) — **Feed** button with a
  portions setting, last feeding, portions fed today, an editable feeding
  schedule (per meal: on/off switch, time and portions; the
  `aigosmart.set_feeding_plan` action adds or removes meals), a **Feeding**
  event for every feed (`scheduled` or `manual`), on/off alerts **Food low**,
  **Food jammed**, **Battery low**, **Feeding** and **Mains power**,
  indicator light, slow-feed and voice switches, battery
- **Smart Aquariums** — full controls (power, RGB lighting color wheel & 12 scenes, 3-speed water pump selector, buzzer, child lock, feeding protection/reminder) and sensors (temperature, feeding state, error telemetry)
- **Repairs** — devices that aren't supported yet show up under
  Settings → System → Repairs with a link to request support
- **Diagnostics** — native Download-diagnostics button on the integration
  and every device page, with cloud metadata, live properties, full TSL model,
  ALCS local keys and connection info
- **Platforms:** light, switch, climate, fan, sensor, number, water_heater, select
- **Standalone Python client + CLI** — test everything without Home Assistant

## Credits / related projects

This project stands on the shoulders of two earlier reverse-engineering efforts
and extends them:

| Project | What it contributed here |
|---|---|
| [MarcoM1993/ha-aigostar](https://github.com/MarcoM1993/ha-aigostar) | The original AigoSmart cloud reverse engineering: the complete 5-step login flow, x-ca-signature, TSL property mapping for TG7100C bulbs |
| [andreazllin/hass-aigosmart](https://github.com/andreazllin/hass-aigosmart) | Colour-by-TSL-shape engine (Wi-Fi + BLE Mesh), full fan support (presets/oscillation/timer/buzzer), kettle as water_heater, gateway exclusion |

**This repo adds:** the standalone Python client/CLI (test without HA),
autodiscovery coordinator, LAN ALCS listener + local control, BLE/WiFi
add-device flows, diagnostics with device detail, climate/switch/sensor/select
platforms, the 498-product PK catalog, and the full
[reverse-engineering documentation](analysis/REVERSE_ENGINEERING.md).

### Community Contributors & Helpers

- [@emanuelrg123](https://github.com/emanuelrg123) — for issue [#4](https://github.com/JuanmanDev/aigo-smart/issues/4): diagnostics and app screenshots of a **pet water fountain** and **pet feeder**.
- [@davidpla7](https://github.com/davidpla7) — for issue [#2](https://github.com/JuanmanDev/aigo-smart/issues/2): diagnostics, testing and the diagnosis of the **fan-light** speed control.
- [@jazzvivi2](https://github.com/jazzvivi2) — for issue [#5](https://github.com/JuanmanDev/aigo-smart/issues/5): the **Aigostar Air Fryer** support, written and tested on a real device.
- [@bduartept1](https://github.com/bduartept1) — for reporting issue [#1](https://github.com/JuanmanDev/aigo-smart/issues/1), testing multiple releases, providing device diagnostics, TSL models, and screenshots to make the **AigoSmart Aquarium** fully supported in Home Assistant!

## Installation

**Requirements:** Home Assistant **2024.11 or newer** and an AigoSmart (Aigostar)
app account.

> **Heads-up: Home Assistant 2026.11 will be required soon.** An upcoming
> release (planned as v0.11.0) moves climate devices and kettles to Home
> Assistant's new temperature API, which only exists from **2026.11**. The old
> API stops working in Home Assistant 2027.11, so this change is needed. If you
> are on an older Home Assistant, please plan to update; until then, v0.10.x
> keeps working on 2024.11 or newer. HACS won't offer the new release to older
> Home Assistant versions.

### HACS (recommended)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=JuanmanDev&repository=aigo-smart&category=integration)

Click the button above, or manually:

1. Open **HACS** in Home Assistant
2. Go to **Integrations** → **⋮** (top right) → **Custom repositories**
3. Add `https://github.com/JuanmanDev/aigo-smart` with category **Integration**
4. Find **AigoSmart** in the list and install it
5. Restart Home Assistant

### Manual

1. Download or clone this repository
2. Copy `custom_components/aigosmart/` into `/config/custom_components/`
3. Copy `python_client/` into `/config/custom_components/` (the integration
   imports the shared client from there)
4. Restart Home Assistant

## Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=aigosmart)

Or manually:

1. **Settings → Devices & Services → Add Integration**
2. Search for **AigoSmart (unofficial)**
3. Enter your AigoSmart app email and password
4. If the server requests a verification code, it's sent to your email automatically — just type it in (tick **Send a new code** if it expired)
5. All devices bound to your account appear automatically

To change the account email or password later, open the integration and choose **Reconfigure**.

<p align="center">
  <img src="screenshots/add.jpeg" width="340" alt="Config-flow login dialog — enter your AigoSmart email and password">
  &nbsp;&nbsp;
  <img src="screenshots/devices.jpeg" width="580" alt="Device list in Home Assistant after successful login">
</p>

### Adding devices (full BLE provisioning)

Yes — you can add devices **directly from Home Assistant**, without the phone app:

1. Put the device in **pairing mode** (usually hold its power button ~5 seconds)
2. Run the `aigosmart.add_device` service (Settings → Devices → AigoSmart → ⋮, or
   Developer Tools → Actions (or Services))
3. Pick the device from the discovered list (BLE pairing devices advertise the
   Breeze service `0xFEB3`)
4. Enter your **WiFi credentials** when prompted
5. The integration provisions the device over Bluetooth (Breeze protocol:
   TLV handshake → cloud bind `/awss/ble/user/bind` → device secret → WiFi
   credentials) and the new device appears via autodiscovery within seconds

**Bluetooth without a local adapter:** the flow runs on top of HA's `bluetooth`
integration, so an **ESPHome bluetooth proxy** works out of the box — bleak
connects through HA's remote adapters transparently. Just make sure the proxy
is near the new device.

Standalone (no HA):

```
python aigo_cli.py blescan                        # find pairing devices
python aigo_cli.py bleprovision AA:BB:CC:DD:EE:FF "MyWiFi" "wifipassword"
```

### Services

| Service | Description |
|---|---|
| `aigosmart.sync_devices` | Force an immediate cloud re-sync |
| `aigosmart.add_device` | Start the guided Add-Device flow (Bluetooth + WiFi) |
| `aigosmart.discover_local` | One-shot ALCS multicast discovery sweep |
| `aigosmart.discover_bluetooth` | Scan BLE for Aigostar pairing devices (needs the `bluetooth` integration) |
| `aigosmart.set_properties` | Advanced, admin only: write raw TSL properties to a device, e.g. `{"WaterGear": 3}` (for testing devices; names are in the device diagnostics) |

### Standalone CLI (no Home Assistant required)

```powershell
cd python_client
pip install cryptography

python aigo_cli.py login EMAIL PASSWORD    # login (may ask for email code)
python aigo_cli.py devices                 # list all devices
python aigo_cli.py props <IOT_ID>          # read current state
python aigo_cli.py set <IOT_ID> LightSwitch=1 Brightness=80
python aigo_cli.py tsl <IOT_ID>            # full device data model
python aigo_cli.py discover                # LAN ALCS discovery
python aigo_cli.py enrollees               # devices in pairing mode
python aigo_cli.py blescan                 # Bluetooth scan (needs bleak)
```

## How it works

The integration implements the exact same login flow as the Android app
(reverse-engineered via APK decompilation and validated against the live
servers):

1. **UC Login** — authenticate with Aigostar's User Center
2. **UC Authorize** — obtain an authorization code
3. **Region Discovery** — resolve the correct regional gateway
4. **OAuth Login** — exchange the authCode for a session
5. **IoT Session** — obtain the iotToken used for all device API calls

Device control uses the Alibaba IoT API Gateway (`/thing/properties/get|set`,
`/thing/service/invoke`) with the same `x-ca-signature` HMAC-SHA1 signing as
the app. Local control speaks **ALCS** (CoAP over UDP, multicast
`224.0.1.187:5683` for discovery) with per-device keys provisioned from the
cloud (`/alcs/device/accessInfo/get`).

Full technical details: [`analysis/REVERSE_ENGINEERING.md`](analysis/REVERSE_ENGINEERING.md)

Cloud calls re-use kept-alive HTTPS connections (one TLS handshake instead of
one per call), and devices are polled four at a time instead of one after
the other.

### Local control (experimental)

Turn it on in **Settings → Devices & services → AigoSmart → Configure →
Read device state over the local network**. For each device, Home Assistant
then:

1. finds it on the LAN (multicast discovery, repeated in the background);
2. gets the device's local key from the cloud (`/alcs/device/accessInfo/get`);
3. opens an encrypted session (`core/service/auth`, AES-128 session key) and
   reads the properties straight from the device.

If any step fails, that device is read from the cloud as before and local is
retried 10 minutes later. Writes always use the cloud: a local write is
applied by the device but often doesn't reach the cloud, so the app would show
old values.

To check a device, download its diagnostics (device page → ⋮ → Download
diagnostics) and look at `local_control.check`: `seen_on_lan`, `local_key`,
`auth` and `result` show where it stops. It contains no IP addresses or keys.
Local control needs Home Assistant on the same network as the devices (host
networking for Docker) and UDP port 5683 not blocked. Devices whose cloud
account has no local key can only be used through the cloud.

## Supported devices

The bundled [`analysis/pk_catalog.json`](analysis/pk_catalog.json) lists the
**498 products** known to the AigoSmart app (productKey → category, extracted
from the APK). About 480 of them belong to a category this integration maps
to Home Assistant entities. That is not the same as tested: lights and plugs
use common properties and usually just work, while appliances often have
model-specific properties.

**Confirmed by users**

| Device | Entities |
|---|---|
| Wi-Fi (TG7100C) and BLE Mesh lights, e.g. Downlight RGB CCT `a1uh0UxUu3Z` | light: on/off, brightness, colour temperature, colour |
| Ceiling fan-lights `a180PpkuyP6` (RGBCCT), `a1aeYLqeLsb` (CCT) | fan + light + timer + key beep |
| Tower fan `a1mZFNZz7pq` | fan, timer, key beep |
| Sockets / plugs / switches (`PowerSwitch`, `Switch`, `LightSwitch`) | switch |
| Smart aquarium `a191KWgv5BZ` | light, switches, pump speed, scenes, sensors |
| Air fryer `a1MqVKrp9JA` | cooking switch, program, temperature/times, sensors |
| Heater `a1SiH7M3puN` | climate: heat/off, target temperature 5–50 °C, presets Normal / ECO / Defrost |
| Pet water fountain `a163VQp0e0e` | pump, mode, flow, water level, filter/cleaning days and intervals, alerts |
| Pet feeder `a1xEttfYqF2` | last feeding, portions today, editable schedule, feeding events, alerts, switches, battery |
| Cat litter box `a10e9XKy2d2` | clean mode, clean now / empty / level, delay, do-not-disturb, schedule, visits, weights, faults |

**Mapped but less tested:** air conditioners, other heaters, dehumidifiers,
oil-filled radiators (climate: power and target temperature), kettles
(water_heater), door/smoke sensors, other air fryers, fountains and feeders.

**Not supported yet:** cameras, robot vacuums, humidifiers,
air purifiers, ovens, drying ovens and steam fryers. These are listed in the
log as *not supported yet* at startup.

Something missing or wrong? Open a
[device support request](https://github.com/JuanmanDev/aigo-smart/issues/new/choose)
and attach the device's diagnostics.

## Troubleshooting

- **Login fails** — use the exact credentials that work in the AigoSmart app; check the verification-code email (including spam).
- **"Re-authentication required"** — the cloud refused the stored login (password changed, or the server wants a new verification code). Click **Re-authenticate** on the notification, leave the password blank to keep it, and enter the code emailed to you if asked. Short session drops (e.g. logging into the phone app) are recovered automatically and don't need this.
- **Devices unavailable** — the device must be online in the AigoSmart app first.
- **Changes in the app not reflected in HA** — HA re-reads the cloud shadow every 30 s, so external changes appear within ~30 s. Availability uses `/thing/status/get`, because the device-list `status` field is unreliable.
- **New device not appearing** — wait ≤ 5 minutes for autodiscovery, or call `aigosmart.sync_devices`.
- **BLE add-device finds nothing** — make sure the Home Assistant `bluetooth` integration is active and the device is in pairing mode (FEB3 advertisement).

## 💕 Support this project
If you found this project helpful, please consider supporting it!

[![GitHub Sponsor](https://img.shields.io/badge/Sponsor-JuanmanDev-ea4aaa?style=for-the-badge&logo=github)](https://github.com/sponsors/JuanmanDev) [![Ko-fi](https://img.shields.io/badge/Ko--fi-F16061?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/juanmandev) [![PayPal](https://img.shields.io/badge/PayPal-00457C?style=for-the-badge&logo=paypal&logoColor=white)](https://paypal.me/juanmandev)

<br>

## Attribution

This project was created using the **GLM 5.3 Free** model from
[Token Router](https://tokenrouter.io/) — the reverse engineering, protocol
implementation, integration architecture, and documentation were all produced
with it as the coding assistant. If you're curious about AI-assisted reverse
engineering of IoT protocols, this repo is a fully worked example.

## Disclaimer

Unofficial and not affiliated with Aigostar or Alibaba. Developed through
reverse engineering of the AigoSmart Android app for personal and educational
use. Use at your own risk.

## License

[MIT](LICENSE)
