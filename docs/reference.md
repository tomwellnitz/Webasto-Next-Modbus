# Reference

Everything the integration creates, what each action does and how often data is updated. For setup, see the [README](../README.md).

## Entities

### Over Modbus (always)

| Platform | Entities |
| :--- | :--- |
| Sensors | Charge point state, charging state, EVSE state, cable state, fault code, current and power per phase, total energy, session energy and times, EV current limits, smart-vehicle detection |
| Numbers | Charging current limit (0–32 A), fail-safe current (6–32 A), fail-safe timeout (6–120 s) |
| Buttons | Start charging and stop charging (Next only), send keep-alive |
| Binary sensors | Connected (stays available while the wallbox is offline, useful in automations), Charging |
| Switches | Charging enabled (Unite only, with the *Charging control* option), three-phase charging (Unite only, see [limitations](support.md#known-limitations)) |

The Unite also reports the number of active phases, the charge point power and the L1/L2/L3 voltages. It reports the session RFID tag from firmware 3.156 on. It has no smart-vehicle detection. The diagnostic sensor *Installed phases* (disabled by default) shows how the wallbox is installed: single-phase or three-phase. A three-phase wallbox can show single-phase while it is stuck at single-phase.

On the Unite, the diagnostic sensor *Applied current limit* shows the charging current limit that the wallbox reports at each poll. This includes the values the wallbox sets by itself, for example 6 A after a 0 A write without a session, or the fail-safe current after a keep-alive gap. The *Charging current limit* number keeps showing the last value that was set.

The Unite has no start/stop command. Turn on the *Charging control* option (Configure on the integration) to get the *Charging enabled* switch, and to let the `start_session` and `stop_session` actions stop and start charging. The option is off by default. Leave it off if other software (for example evcc) controls the charging current. Keep free charging on, so that each plug-in starts a session. See [Unite charging control](unite-charging-control.md) for the tests on firmware 3.187.

- Turn the switch off to stop charging. The integration sets the charging current limit to 0 A and keeps it there. The wallbox can change the limit by itself, for example to 6 A when a car is connected without a session, or to its default current for about 1 s after an OCPP restart. The integration then writes 0 A again at the next poll, so a car can charge for up to one update interval.
- While the switch is off, a new charging current limit (from the number entity, the `set_current` action or a blueprint) is kept but not sent. Charging does not start. The integration writes a debug log entry for each kept limit.
- `stop_session` also stops charging, like a session on the Next: the hold ends when the car is unplugged, and the integration writes the last requested limit back as it is, also 0 A (for example from a solar automation). The switch shows off until then. The hold also ends when the session ended between two polls (a new session end time, or the session energy drops), for example when you unplug and plug in again within one poll or while Home Assistant is offline. With no car connected, `stop_session` does nothing, as on the Next. If you turn the switch off during such a hold, the hold stays after the unplug.
- Turn the switch on (or call `start_session`) to charge again. When nothing is held, this writes nothing, so a limit set elsewhere stays. The integration writes the last requested limit, or the limit the wallbox had before the stop. If neither is known or it is below 6 A, it writes the maximum current of the variant. Right after you turn on the option, a resume can come back at 6 A or at the fail-safe current, because the Unite sets these values by itself: set the charging current once in Home Assistant to prevent this.
- The hold and the requested limit are stored. They stay after a restart of Home Assistant, also when the wallbox was offline or the switch entity is disabled. If you turn the *Charging control* option off during a hold, or change the model to the Next, the integration writes the requested limit back and forgets the hold.
- When Home Assistant stops talking to the wallbox, the wallbox uses the fail-safe current after the fail-safe timeout, also when the switch is off.

Some niche entities start **disabled** and can be enabled on the device page: the EVSE, cable and EV current-limit diagnostics, session start and end time, the RFID tag of the last session and the *Send keep-alive* button. A fault code or state the vendor has not documented shows as *unknown*.

**Privacy:** the *User ID* sensor shows the RFID tag of the last charging session. Once you enable it, Home Assistant stores its state in the recorder, so the tags of past sessions stay in the history. If you don't want that, leave the sensor disabled or [exclude it from the recorder](https://www.home-assistant.io/integrations/recorder/#configure-filter).

### Over the REST API (when enabled)

| Platform | Next | Unite |
| :--- | :--- | :--- |
| Sensors | Comboard and powerboard firmware, plug cycles and error counter (diagnostic); signal voltages L1/L2/L3, active errors | Authorization mode; operation mode, installation current limit, load shedding minimum current, unbalanced load maximum current and load management mode (diagnostic, disabled) |
| Binary sensors | | Off-peak charging on weekends and unbalanced load detection (diagnostic, disabled) |
| Numbers | LED brightness (0–100 %) | Randomised start delay (0–1800 s) |
| Selects | | LED dimming level; authorization mode (disabled) |
| Switches | Free charging | Free charging; off-peak charging; cable locking, continue charging after power loss and Wi-Fi hotspot (disabled) |
| Text | Free charging tag ID | Free charging tag ID |
| Buttons | Restart wallbox | Restart wallbox |

*Cable locking* keeps a cable plugged into the Unite's socket locked while no car is connected (with a car connected, the cable is always locked). It changes the installer setting `installationSettings.lockableCable`. It appears only when the wallbox reports this setting, and it starts **disabled**: enable it on the device page.

On the Unite, Home Assistant can change four settings over REST: *Off-peak charging*, *Continue charging after power loss* and *Wi-Fi hotspot* are switches, and *Authorization mode* is also a select. The select and the switches except *Off-peak charging* start **disabled**: enable them on the device page. The hotspot opens an access point, and with *Autostart* anyone can charge. The *Authorization mode* sensor stays the default for dashboards. The REST sensors and binary sensors show the other settings, and Home Assistant cannot change them. Each entity appears only when the wallbox reports its field, so older firmware does not get entities that stay unknown. The installer settings stay read-only, so that a typo or an automation cannot raise the installation current limit, which protects the house connection. Leaving *Modbus TCP* as the load management mode can stop the Modbus control of this integration. With the *Authorization mode* *Accept all RFID cards* or *Autostart*, turning free charging off does not keep others from charging. The fields are listed in [`rest-api-unite.md`](rest-api-unite.md).

On the Next, the firmware and hardware version of the comboard and the MAC addresses also appear on the device page. On the Unite, the serial number, the firmware version and the brand appear on the device page, and the model code of the wallbox appears as the model ID. They are read over Modbus once, after the first successful poll.

## Actions

All actions are in the `webasto_next_modbus` domain. With a single wallbox, `config_entry_id` can be left out; with several, it is required and selects the wallbox.

| Action | Fields | What it does |
| :--- | :--- | :--- |
| `set_current` | `amps` (0–32) | Sets the charging current. `0` pauses charging; 1–5 A is rejected (the lowest valid current is 6 A); values above the variant's maximum are capped. |
| `set_failsafe` | `amps` (6–32), `timeout_s` (6–120, optional) | Sets the current the wallbox falls back to when Home Assistant stops talking to it, and after how long. |
| `start_session` | | Starts a charging session. On the Unite, ends the hold, like the *Charging enabled* switch (needs the *Charging control* option). |
| `stop_session` | | Stops the charging session. On the Unite, holds the current at 0 A until the car is unplugged (needs the *Charging control* option); does nothing with no car connected. |
| `send_keepalive` | | Sends a keep-alive. Not needed in normal use: the integration does this by itself. |
| `set_led_brightness` | `brightness` (0–100) | Sets the LED brightness (REST API, Next only). |
| `set_free_charging` | `enabled` | Turns free charging on or off (REST API). |
| `restart_wallbox` | | Restarts the wallbox (REST API). |

Examples are in [Automations](automations.md#yaml-examples).

## Options

Under ⋮ → **Configure** on the entry:

| Option | |
| :--- | :--- |
| Update interval (seconds) | How often the live data is read over Modbus. `10` by default. |
| Wallbox model | *Webasto Next* or *Webasto / Ampure Unite*. Decides which registers are read, so a wrong model shows wrong values or `0`. |
| Variant | 11 kW (up to 16 A) or 22 kW (up to 32 A). Limits the charging current you can set. |
| Name (optional) | Name of the wallbox in Home Assistant. Empty: host and unit ID. |
| Enable REST API | Adds the [REST API entities](#over-the-rest-api-when-enabled). Needs the login below. |
| REST API host (optional) | Only if the web interface has a different address than Modbus, for example behind a Modbus gateway. Hostname or IP address, without `https://` or a port. |
| REST API Username / Password | Login of the wallbox web interface; the user is usually `admin`. |
| Charging control (Unite only) | Adds the *Charging enabled* switch and makes `start_session` and `stop_session` work on the Unite. Off by default; leave it off if other software controls the current. |

Host, port, unit ID and name can be changed under ⋮ → **Reconfigure**.

## Discovery

| | Next | Unite |
| :--- | :--- | :--- |
| New wallbox | By its hostname, which starts with `NEXT-WS` | By a MAC address of its maker Vestel; the wallbox must then report the brand Webasto or Ampure over Modbus |
| New IP address of a wallbox you already added | By its MAC address | By its MAC address |

- Home Assistant sees the wallbox when it asks the router for an address. This needs Home Assistant's DHCP discovery, which is on by default.
- A new wallbox is offered only if it answers over Modbus TCP with the default port `502` and unit ID `255`. While another Modbus client such as evcc is connected, it is not.
- **The discovery of a new Unite is not confirmed on a real wallbox.** That a Unite uses one of Vestel's own MAC address ranges is an assumption. If yours is not found, add it by hand; [tell us](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues) the first six digits of its MAC address and its hostname from your router, without the rest of the MAC address or a serial number.
- The IP address is followed only if you entered an IP address as host, and after Home Assistant has seen the wallbox once at that address. A separate *REST API host* is not changed.

## Data updates

- **Modbus** values are read every **10 seconds**. Change it under ⋮ → **Configure** → *Update interval*.
- **REST API** values are read every **60 seconds**, independently of Modbus, so a slow web interface never delays the charging data. On the Next, firmware, MAC addresses, counters and LED brightness are re-read every 5 minutes and right after a change.
- **Keep-alive:** the wallbox drops to its fail-safe current when nobody writes to it for the fail-safe timeout. The integration writes a keep-alive every half of that timeout (at most every 30 s), so this never happens while Home Assistant is running.
- **When the wallbox is offline**, the entities become *unavailable* (except *Connected*) and come back by themselves. After a few failed polls in a row, a repair issue appears under **Settings → System → Repairs**; it disappears once the wallbox answers again.
- **When the web interface rejects the login**, Home Assistant asks for new credentials and stops trying until you enter them, because repeated failed logins can lock the account. Modbus keeps working.

## Removal

1. Under **Settings → Devices & services → Webasto Next / Unite**, open ⋮ on the entry and select **Delete**. This removes the device, its entities and the stored login.
1. Uninstall it in the Marketplace or HACS. For a manual install, delete `custom_components/webasto_next_modbus/` and restart Home Assistant.
