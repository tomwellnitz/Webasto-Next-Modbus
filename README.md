# Webasto Next / Unite for Home Assistant

Monitor and control Webasto Next and Ampure / Webasto Unite wallboxes in Home Assistant over Modbus TCP, with an optional REST API connection for extras such as LED control and firmware diagnostics.

[![Release](https://img.shields.io/github/v/release/tomwellnitz/Webasto-Next-Modbus?display_name=release)](https://github.com/tomwellnitz/Webasto-Next-Modbus/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/tomwellnitz/Webasto-Next-Modbus/ci.yaml?branch=main)](https://github.com/tomwellnitz/Webasto-Next-Modbus/actions/workflows/ci.yaml)
[![Marketplace](https://img.shields.io/badge/Marketplace-custom_repository-orange)](https://www.home-assistant.io/integrations/marketplace/)
[![License](https://img.shields.io/github/license/tomwellnitz/Webasto-Next-Modbus.svg)](LICENSE)
[![Maintenance](https://img.shields.io/maintenance/yes/2026.svg)](https://github.com/tomwellnitz/Webasto-Next-Modbus/commits/main)

> This is a community-maintained integration. It is not affiliated with, endorsed by, or supported by Webasto, Ampure, or the Home Assistant project.

## Supported hardware

- **Webasto Next** — fully supported in the current release.
- **Ampure / Webasto Unite** — fully supported since v1.2.0. The Unite uses a different register layout (telemetry on input registers, a few rescaled/widened registers, plus a three-phase switch); pick **Webasto / Ampure Unite** in the model selector during setup. Confirmed on firmware 3.156 and 3.187 ([#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37)).

The wallbox must be reachable over Modbus TCP (default port `502`). The REST API features additionally need the wallbox web-interface credentials.

## Features

- Local polling over Modbus TCP through an async update coordinator.
- Sensors for charge point and charging state, currents, power, energy, session data, fault codes and EV limits.
- Controls: dynamic charging current, fail-safe current and timeout, start/stop/keep-alive buttons and, on the Unite, a three-phase switch.
- A **Connected** binary sensor that reports reachability even while the wallbox is offline (useful in automations).
- Services for current limit, fail-safe, charging sessions and keep-alive frames.
- Optional REST API integration: LED brightness (Next) or LED dimming level and randomised start delay (Unite), free-charging toggle and tag ID, firmware/diagnostics sensors and a restart button.
- Device triggers (charging started/stopped, connection lost/restored, keep-alive sent) and ready-to-use blueprints.
- Automatic "Life Bit" keep-alive handling and resilient reconnect with back-off, so a power-cycled or still-booting wallbox recovers on its own.
- Tested against a virtual wallbox simulator.

## Requirements

- **Home Assistant** 2026.9.0 or newer (requires Python 3.14.2). On Home Assistant 2026.5–2026.8 stay on release `1.4.x`, on older versions on `1.1.5`.
- A supported wallbox (see [Supported hardware](#supported-hardware)) reachable over Modbus TCP.

## Installation

### Marketplace (Home Assistant 2026.11 or newer, recommended)

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=tomwellnitz&repository=Webasto-Next-Modbus&category=integration)

Or add it by hand:

1. Go to **Settings → Marketplace** and select **Add from link** in the upper-right corner.
1. Enter `tomwellnitz/Webasto-Next-Modbus` under **GitHub link** and select **Add**. Adding a repository that is not in the Marketplace catalog needs a GitHub connection.
1. Open **Webasto Next / Unite**, select **Install** and confirm. No restart is needed: the setup opens right away. Updates appear under **Settings → Updates** and need a restart.

To test upcoming changes, enable the **Pre-release** switch on the repository's device under **Settings → Devices & services → Marketplace** (the entity is disabled by default, so enable it first).

Installations made with HACS move to the Marketplace by themselves when you update Home Assistant to 2026.11.

### HACS (Home Assistant 2026.9 and 2026.10)

The button above opens HACS on these versions. Or, in HACS, open the three-dot menu, choose **Custom repositories**, add `https://github.com/tomwellnitz/Webasto-Next-Modbus` with category **Integration**, install **Webasto Next / Unite** and restart Home Assistant. For upcoming changes, enable **Show beta versions** on the integration.

### Manual

1. Copy `custom_components/webasto_next_modbus/` from this repository into your Home Assistant `config/custom_components/` directory.
1. Restart Home Assistant.

### Removal

1. Go to **Settings → Devices & Services → Webasto Next / Unite**, open the **⋮** menu on the entry and choose **Delete**. This removes the device, its entities and stored credentials.
1. If you installed via the Marketplace or HACS, remove it there as well; for a manual install, delete `custom_components/webasto_next_modbus/`. Restart Home Assistant.

## Configuration

### Before you start: enable Modbus on the wallbox

Modbus TCP is **disabled by default** on the Webasto Next / Unite. Enable it first in the wallbox web interface: switch to the **expert/installer view**, then turn on **Modbus TCP** (default port `502`). Without this the integration cannot connect ([#36](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/36)).

1. Go to **Settings → Devices & Services → Add Integration** and search for **Webasto Next**.
1. Enter your wallbox details:
   - **Host** — IP address or hostname (e.g. `192.168.1.50`).
   - **Port** — default `502`.
   - **Unit ID** — default `255`.
   - **Model** — *Webasto Next* (default) or *Webasto / Ampure Unite*. Existing installs stay on Next; pick Unite for an Ampure / Webasto Unite (see [Supported hardware](#supported-hardware) — the Unite uses a different register layout).
   - **Variant** — your hardware power rating (11 kW or 22 kW).

> The wallboxes do not advertise themselves on the network, so they are added manually by IP address; there is no auto-discovery.

The host, port, unit ID and entry name can be changed later without removing the integration via *Settings → Devices & Services → Webasto Next / Unite → ⋮ → **Reconfigure***. Model, variant, scan interval and REST settings live under *⋮ → **Configure***. Entities and the device keep their IDs, history and automations when the host changes.

### Optional: REST API

The REST API exposes features that are not available over Modbus (LED control, free charging, firmware info, diagnostics, restart).

1. Open the integration entry → three-dot menu → **Configure**.
1. Enable **REST API features** and enter the wallbox web-interface credentials (username default `admin`).

Credentials are stored in the Home Assistant config entry and redacted from downloaded diagnostics. If the wallbox later rejects them, Home Assistant starts a guided **reauthentication** dialog so you can enter new ones; the Modbus side keeps working regardless. The wallbox's web interface uses a self-signed certificate, so the integration disables TLS verification for that local HTTPS endpoint.

## Data updates

- **Modbus telemetry** is polled every **10 seconds** by default. The interval is configurable via *⋮ → **Configure** → Scan interval*.
- **REST API data** (free charging, active errors, Unite settings) is fetched every **60 seconds**, independently of Modbus: a slow or unreachable web interface never delays the Modbus values. On the Next, the slower *system* section (firmware, MAC addresses, counters, LED brightness) is re-read every 5 minutes and right after a change. While the web interface is unreachable the REST entities show *unavailable* and recover on their own. If the wallbox rejects the stored credentials, Home Assistant asks you to re-enter them and stops trying until you do (repeated failed logins can lock the web-interface account).
- Firmware and hardware versions and the MAC addresses from the REST API appear on the **device page**.
- The **"Life Bit" keep-alive** runs continuously in the background: as the Modbus specification requires, the integration writes `1` to the keep-alive register every half of the configured **fail-safe timeout** (at most every 30 s, at least every 2 s), so the wallbox never drops into fail-safe mode while Home Assistant is running. While the wallbox is unreachable it backs off and resumes as soon as a poll succeeds again.
- Each Modbus operation is retried a few times (reads 3×, writes 2×) and bounded to 30 s in total, so a wallbox that stops answering can't block a service call for minutes.

## Entities

### Modbus (always available)

| Platform | Entities |
| :--- | :--- |
| Sensors | Charge point state, charging state, EVSE state, cable state, fault code, per-phase current and power, total energy, session energy and times, EV current limits, smart-vehicle detection. |
| Numbers | Charging current limit (0–32 A), fail-safe current (6–32 A), fail-safe timeout (6–120 s). |
| Buttons | Start charging, Stop charging (Webasto Next only), Send keep-alive. |
| Binary sensors | Connected (`device_class: connectivity`), Charging (`device_class: battery_charging`). |
| Switches | Three-phase charging (Unite only; firmware-dependent, see [Known limitations](#known-limitations)). |

The Unite additionally reports the number of active phases, the charge-point power and the L1/L2/L3 voltages over Modbus; it has no session RFID tag or smart-vehicle detection.

A few niche entities start **disabled** and can be enabled per device: the EVSE/cable/EV current-limit diagnostics, session start/end time, the RFID tag of the last session and the *Send keep-alive* button (the keep-alive already runs automatically). Undocumented enum values (for example a fault code added by a firmware update) show as *unknown* instead of breaking the sensor.

### REST API (when enabled)

| Platform | Entities |
| :--- | :--- |
| Sensors | Comboard/Powerboard firmware (SW & HW), plug cycles, error counter, signal voltages L1/L2/L3, active errors (Webasto Next only). |
| Numbers | LED brightness (0–100 %, Webasto Next); randomised start delay (0–1800 s, Unite). |
| Selects | LED dimming level (Unite). |
| Switches | Free charging. |
| Text | Free charging tag ID. |
| Buttons | Restart wallbox. |

## Services

All services live under the `webasto_next_modbus` domain.

| Service | Description |
| :--- | :--- |
| `set_current` | Set the dynamic charging current: `0` pauses charging, otherwise 6–32 A (1–5 A is rejected, values above the variant's maximum are capped). Rendered templates such as `16.0` are accepted. |
| `set_failsafe` | Set the fail-safe current (6–32 A) and optional timeout (6–120 s). |
| `start_session` | Start a charging session (Webasto Next only). |
| `stop_session` | Stop the active charging session (Webasto Next only). |
| `send_keepalive` | Send a keep-alive frame manually. |

REST API services (when enabled):

| Service | Description |
| :--- | :--- |
| `set_led_brightness` | Set the LED brightness (0–100 %). |
| `set_free_charging` | Enable or disable free charging. |
| `restart_wallbox` | Restart the wallbox. |

> The "Life Bit" keep-alive is handled automatically in the background to keep the wallbox out of fail-safe mode; `send_keepalive` is only needed for manual control.

## Automations and blueprints

The repository ships five blueprints. The Marketplace (like HACS) does not install blueprints, so import the ones you want with the **Import** links (or *Settings → Automations & Scenes → Blueprints → Import blueprint* with the file's GitHub URL); they then appear under **Blueprints**:

- **FastCharge / FullCharge control** — start or stop charging from `input_boolean` toggles. [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftomwellnitz%2FWebasto-Next-Modbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwebasto_next_modbus%2Ffastcharge_fullcharge.yaml)
- **Charge target (kWh)** — charge a set amount of energy, then stop. [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftomwellnitz%2FWebasto-Next-Modbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwebasto_next_modbus%2Fcharge_target.yaml)
- **Charge until full** — stop automatically once charging power drops below a threshold. [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftomwellnitz%2FWebasto-Next-Modbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwebasto_next_modbus%2Fcharge_until_full.yaml)
- **Solar surplus optimizer** — adjust the charging current to grid export to maximise self-consumption. Below 6 A (the lowest valid charging current) it keeps charging at the minimum or pauses, as you choose. With the *Number of phases* sensor it converts watts to amps for the active phase mode, and on a Unite it can switch to single-phase charging when the surplus is too small for three phases (charging from ~1.4 kW instead of ~4.1 kW). [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftomwellnitz%2FWebasto-Next-Modbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwebasto_next_modbus%2Fsolar_optimizer.yaml)
- **Event notifications** — send a mobile notification on wallbox events (charging started/stopped, connection lost/restored, keep-alive sent, cable connected/disconnected, fault occurred). [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftomwellnitz%2FWebasto-Next-Modbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwebasto_next_modbus%2Fevent_notifications.yaml)

Device triggers for charging start/stop, connection state, cable connected/disconnected and fault occurred are available for your own automations.

### Custom YAML example

For fully custom logic the integration's services and device triggers are usable directly. Replace `<your wallbox device id>` with the device ID from *Developer Tools → States → your wallbox* (or pick it interactively in the automation editor).

```yaml
automation:
  - alias: Webasto — cap charging current at night
    triggers:
      - trigger: time
        at: "23:00:00"
    actions:
      - action: webasto_next_modbus.set_current
        data:
          amps: 6

  - alias: Webasto — fault alert
    triggers:
      - trigger: device
        domain: webasto_next_modbus
        device_id: <your wallbox device id>
        type: fault_occurred
    actions:
      - action: notify.mobile_app_my_phone
        data:
          title: Webasto fault
          message: "Fault code {{ trigger.fault_code }}"
```

## Known limitations

- **One Modbus client at a time** — the Webasto Next / Unite accepts only one Modbus TCP connection. Inside Home Assistant the connection is shared: integrations that use Home Assistant's Modbus connection for the same wallbox (host and port) share one socket. A client outside Home Assistant (EVCC, another add-on) holding the slot still keeps this integration from connecting.
- **Modbus is off by default on the wallbox** — it must be enabled once in the wallbox web interface (expert / installer view) before setup will succeed ([#36](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/36)).
- **No auto-discovery** — the wallboxes do not advertise themselves over mDNS / zeroconf, so they are added manually by IP address or hostname.
- **Use a static address** — configure a DHCP reservation or use a hostname so the wallbox stays reachable; if the address changes, run the integration's *Reconfigure* flow.
- **Unite three-phase switching is firmware-dependent** — the holding register used by the switch (`405`) is not in the vendor's Modbus spec. Switching and read-back are confirmed on firmware **3.187** ([#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37)); on other Unite firmwares the behavior is unverified.
- **REST API uses a self-signed certificate** — TLS verification is disabled for the wallbox's local web interface (required by the embedded HTTPS endpoint). REST credentials are stored in the config entry and redacted from diagnostics.
- **Optional registers vary by firmware** — registers a given firmware doesn't implement are auto-detected and dropped from the read plan; the corresponding entities become unavailable rather than spamming errors.
- **Firmware downgrades are blocked by the vendor** — community reports indicate Webasto does not allow rolling back to an older firmware once updated ([#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37)).
- **One device per config entry** — to manage several wallboxes, add the integration multiple times (one config entry per wallbox).

## Troubleshooting

- **Cannot connect** — verify host, port (`502`) and unit ID (`255`), and that the wallbox is reachable. Make sure **Modbus TCP is enabled on the wallbox** (expert view) — it is off by default. These wallboxes also accept only one Modbus TCP connection at a time, so make sure no client outside Home Assistant (e.g. EVCC) holds it.
- **Values stuck or stale** — check the logs; transient errors are retried automatically, and a booting wallbox recovers on its own within a few minutes. If polling keeps failing, a **repair issue** appears under *Settings → System → Repairs*; it disappears by itself once the wallbox answers again.
- **Diagnostics** — integration entry → three-dot menu → **Download diagnostics** (secrets are redacted).

See [`docs/support.md`](docs/support.md) for more.

## Development

```bash
uv sync                     # install the locked dependencies
./scripts/check.sh          # all checks (fixes formatting in place)
./scripts/check.sh --check  # the same, read-only (what CI runs)
```

A virtual wallbox simulator lets you develop without hardware. See [`docs/development.md`](docs/development.md) and [`docs/architecture.md`](docs/architecture.md).

## License and credits

Released under the [MIT License](LICENSE). Thanks to [@cdrfun](https://github.com/cdrfun) for the advanced-blueprint inspiration, and to the contributors on [#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37) for the Unite register readouts.
