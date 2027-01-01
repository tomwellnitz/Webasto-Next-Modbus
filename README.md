# Webasto Next / Unite for Home Assistant

Monitor and control a [Webasto](https://www.webasto.com) Next or [Ampure](https://www.ampure.com) / Webasto Unite wallbox from Home Assistant, locally over Modbus TCP.

[![Release](https://img.shields.io/github/v/release/tomwellnitz/Webasto-Next-Modbus?display_name=release)](https://github.com/tomwellnitz/Webasto-Next-Modbus/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/tomwellnitz/Webasto-Next-Modbus/ci.yaml?branch=main)](https://github.com/tomwellnitz/Webasto-Next-Modbus/actions/workflows/ci.yaml)
[![License](https://img.shields.io/github/license/tomwellnitz/Webasto-Next-Modbus.svg)](LICENSE)

A community project, not affiliated with Webasto, Ampure or Home Assistant.

## What you get

- Live charging data: state, current and power per phase, session and total energy, faults.
- Control: set the charging current (or pause with `0`), start and stop sessions (on a Unite with the Charging control option), switch a Unite between one and three phases.
- Solar surplus charging, charge targets and notifications as ready-made [blueprints](#blueprints).
- Optional extras through the wallbox web interface: free charging, LED settings, restart, and firmware info on a Next.
- Runs on its own: keeps the wallbox out of fail-safe mode and recovers after power cuts or reboots.

The *User ID* sensor (disabled by default) shows the RFID tag of the last charging session; once enabled, its state is kept in the recorder history. See [privacy](docs/reference.md) before you turn it on.

## Before you start

- Home Assistant **2026.9** or newer. On older versions, use release [1.4.x](https://github.com/tomwellnitz/Webasto-Next-Modbus/releases) (2026.5 to 2026.8) or 1.1.5.
- **Modbus TCP must be switched on** in the wallbox web interface, under the expert / installer view. It is off by default.
- Give the wallbox a fixed IP address (a DHCP reservation in your router).

## Installation

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=tomwellnitz&repository=Webasto-Next-Modbus&category=integration)

1. Select the button above, or go to **Settings → Marketplace → Add from link** and enter `tomwellnitz/Webasto-Next-Modbus`.
1. Open **Webasto Next / Unite** and select **Install**.

<details>
<summary>HACS (Home Assistant 2026.9 and 2026.10) or manual installation</summary>

**HACS:** the button above opens HACS on these versions. Or open HACS → ⋮ → **Custom repositories**, add `https://github.com/tomwellnitz/Webasto-Next-Modbus` as an **Integration**, install it and restart Home Assistant. HACS installs move to the Marketplace by themselves when you update to Home Assistant 2026.11.

**Manual:** copy `custom_components/webasto_next_modbus/` into the `custom_components/` folder of your Home Assistant configuration and restart.

</details>

## Setup

Home Assistant can find the wallbox by itself and then offers it under **Settings → Devices & services → Discovered**: select **Add** and choose the variant. This needs Modbus TCP switched on and no other Modbus client connected. On a Unite it is new and not yet confirmed on a real wallbox ([details](docs/reference.md#discovery)).

If nothing is offered, go to **Settings → Devices & services → Add integration**, search for **Webasto Next** and enter:

| Field | |
| :--- | :--- |
| Host | IP address or hostname of the wallbox |
| Port / Unit ID | Leave at `502` / `255` unless you changed them on the wallbox |
| Update interval | Seconds between two readings of the live data, `10` by default |
| Wallbox model | *Webasto Next* or *Webasto / Ampure Unite* |
| Variant | 11 kW or 22 kW: the highest charging power of your wallbox |
| Name | Optional name of the wallbox in Home Assistant |

For the extras (LED, free charging, firmware, restart), open the entry → ⋮ → **Configure**, turn on **Enable REST API** and enter the login of the wallbox web interface. If the web interface has a different address than Modbus (for example behind a Modbus gateway), enter it in **REST API host**; leave it empty to use the Modbus host. Host and port can be changed later under ⋮ → **Reconfigure**, without losing history or automations. All settings are described in the [reference](docs/reference.md#options).

Several wallboxes: add the integration once per wallbox.

## Blueprints

Select **Import** to add a blueprint, then create an automation from it.

| Blueprint | What it does | |
| :--- | :--- | :--- |
| Solar surplus optimizer | Follows your grid export with the charging current. A Unite can drop to one phase to start charging from about 1.4 kW. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftomwellnitz%2FWebasto-Next-Modbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwebasto_next_modbus%2Fsolar_optimizer.yaml) |
| Charge target | Charges a set amount of energy (kWh), then stops. Unite: needs the Charging control option. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftomwellnitz%2FWebasto-Next-Modbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwebasto_next_modbus%2Fcharge_target.yaml) |
| Charge until full | Stops once the car draws almost no power anymore. Unite: needs the Charging control option. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftomwellnitz%2FWebasto-Next-Modbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwebasto_next_modbus%2Fcharge_until_full.yaml) |
| FastCharge / FullCharge | Starts or stops charging from two toggle helpers. Unite: needs the Charging control option. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftomwellnitz%2FWebasto-Next-Modbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwebasto_next_modbus%2Ffastcharge_fullcharge.yaml) |
| Event notifications | Sends a phone notification when charging starts or stops, the cable is plugged in, a fault occurs, and more. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ftomwellnitz%2FWebasto-Next-Modbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwebasto_next_modbus%2Fevent_notifications.yaml) |

For your own automations, see the [triggers and actions](docs/automations.md).

## Something not working?

- **Cannot connect:** is Modbus TCP on in the wallbox web interface? The wallbox accepts only one Modbus client: stop other tools that use it (EVCC, another add-on).
- **Stopped working after a router restart:** the wallbox probably got a new IP address. Home Assistant usually notices this by itself; if not, run ⋮ → **Reconfigure**.
- **Still stuck:** download the diagnostics (⋮ → **Download diagnostics**) and [open an issue](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues).

More in [Troubleshooting and limitations](docs/support.md).

## Documentation

- [Entities, actions and data updates](docs/reference.md)
- [Automations: triggers, actions, YAML examples](docs/automations.md)
- [Troubleshooting and known limitations](docs/support.md)
- [Development](docs/development.md) and [architecture](docs/architecture.md)

To remove the integration, delete the entry under **Settings → Devices & services → Webasto Next / Unite**, then uninstall it in the Marketplace or HACS ([details](docs/reference.md#removal)).

## License and credits

[MIT](LICENSE). Thanks to [@cdrfun](https://github.com/cdrfun) for the blueprint inspiration and to everyone on [#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37) for the Unite register readouts.
