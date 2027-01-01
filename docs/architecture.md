# Webasto Next Home Assistant Integration

This document captures architectural goals, the communication protocols (Modbus TCP and REST API), and the high-level software design that powers the Webasto Next integration.

## Objectives

- Ship a resilient Home Assistant integration that surfaces telemetry and control surfaces for Webasto Next / Ampure Unite wallboxes via Modbus TCP.
- Provide rich entities and helper services without requiring users to handcraft YAML automations.
- Concentrate Modbus knowledge in a single place so new registers and behaviours can be added with minimal risk.
- Keep the codebase maintainable by favouring typed helpers, clear boundaries, and comprehensive automated tests.

## Functional requirements

- **Configuration flow** – Guided setup that collects host, port, unit ID, model (Next vs Unite), variant, and update interval, validating connectivity inline with a single read over a temporary unit (`async_get_temporary_unit`, which shares the connection of an entry already talking to that wallbox). Reconfigure tests new settings the same way before saving them. Optional REST API credentials.
- **Entry data and options** – `entry.data` holds what the Modbus connection needs (host, port, unit ID) and the learned `dhcp_mac` / `dhcp_hostname`; everything the options flow can change is in `entry.options` (since minor version 4).
- **Discovery** – `manifest.json` asks Home Assistant's DHCP discovery for three things: the hostname `next-ws*` (a new Next), the MAC prefixes registered to Vestel (a new Unite; the flow then reads brand and serial number over Modbus and drops everything that is not a Webasto or Ampure), and `registered_devices` (a known MAC of either model with a new IP address). After a successful poll the coordinator looks up the MAC of the entry's IP address in the DHCP data and stores it on the entry and the device (`_async_learn_mac`), without a reload. The flow changes the address only for that MAC, so the second network interface of a wallbox never replaces the first one.
- **Reconfigure & reauth flows** – `async_step_reconfigure` allows changing host, port, unit ID and entry name in place (no remove-and-readd). `async_step_reauth` is started automatically when the wallbox rejects REST credentials (HTTP 401) to walk the user through entering new ones; the Modbus side keeps working throughout.
- **Modbus communication** – A `ModbusUnit` on Home Assistant's shared Modbus connection (`async_get_unit`, modbus-connection with the tmodbus backend), with request batching and bounded retries on top. The connection is owned by HA's `modbus` integration: it reconnects by itself, serialises the requests of every integration talking to the same wallbox, and is released when the entry unloads. Modbus exception responses are distinguished from transport errors: an unsupported optional block is auto-detected and dropped from the read plan, while a required block raises a typed `WebastoModbusDeviceError`.
- **REST API communication** – Optional async HTTPS client (aiohttp) sharing Home Assistant's `async_get_clientsession`, with JWT authentication, auto token refresh, retry-with-backoff for transient errors, and graceful degradation.
- **Entities** – Sensors for live telemetry and metadata; numbers for writable settings; switches for free-charging and (Unite only) charging enabled and three-phase mode; buttons for manual keep-alive, session control, and (REST) restart; text for the free-charging tag ID; binary sensors for **Connected** (always-available connectivity) and **Charging** (`battery_charging` device class).
- **Services** – Dedicated helpers (`set_current`, `set_failsafe`, `send_keepalive`, `start_session`, `stop_session`) for Modbus, plus REST API services (`set_led_brightness`, `set_free_charging`, `restart_wallbox`). Registered in `async_setup` so they exist before any config entry is set up.
- **Device triggers** – `charging_started`, `charging_stopped`, `connection_lost`, `connection_restored`, `keepalive_sent`, `cable_connected`, `cable_disconnected`, `fault_occurred` (with English / German translations), used by the bundled blueprints and available for user automations.
- **Diagnostics** – Downloadable config-entry diagnostics with REST credentials redacted.
- **Quality scale** – Platinum: strict typing (`mypy --strict` + `py.typed`), `inject-websession` (HA shared aiohttp session), async-dependency, icon translations (`icons.json`), exception translations, action-setup, `PARALLEL_UPDATES` declared on every platform.
- **Extensibility** – Centralised register descriptions drive entity creation so new datapoints require minimal boilerplate.
- **Testing** – Pytest suite with virtual-wallbox fixtures covering the config flow (incl. reconfigure and reauth), coordinator, entities, services, and device triggers; Home Assistant's own `pytest-homeassistant` package provides a realistic Home Assistant core.
- **Documentation** – User-facing README and support/troubleshooting page, plus architecture and development guides for maintainers.

## Domain model

- Integration domain: `webasto_next_modbus`.
- Device unique ID: `<host>-<unit_id>`.
- Units of measure: ampere (A), volt (V), watt (W), kilowatt-hour (kWh), second (s). Enumerations map integer states to human-readable labels.

## Register map

The register ranges are derived from community research and vendor documentation. Values are batched into segments of up to 110 registers to minimise Modbus overhead.

### Sensor Registers (Read-Only)

| Key | Address | Type | Description |
| --- | --- | --- | --- |
| `charge_point_state` | 1000 | uint16 | Charge Point State (enum) |
| `charging_state` | 1001 | uint16 | Charging State (idle/charging) |
| `equipment_state` | 1002 | uint16 | EVSE State (starting/running/fault/disabled) |
| `cable_state` | 1004 | uint16 | Cable State |
| `fault_code` | 1006 | uint16 | EVSE Fault Code |
| `current_l1_a` | 1008 | uint16 | Phase 1 Current (mA scale) |
| `current_l2_a` | 1010 | uint16 | Phase 2 Current (mA scale) |
| `current_l3_a` | 1012 | uint16 | Phase 3 Current (mA scale) |
| `active_power_total_w` | 1020 | uint32 | Total Active Power (W) |
| `active_power_l{1,2,3}_w` | 1024/1028/1032 | uint32 | Per-Phase Power (W) |
| `energy_total_kwh` | 1036 | uint32 | Total Energy (Wh scale) |
| `session_max_current_a` | 1100 | uint16 | Session Max Current (A) |
| `evse_min/max_current_a` | 1102/1104 | uint16 | EVSE Current Limits (A) |
| `cable_max_current_a` | 1106 | uint16 | Cable Max Current (A) |
| `ev_max_current_a` | 1108 | uint16 | EV Reported Max Current (A) |
| `charged_energy_wh` | 1502 | uint16 | Session Charged Energy (Wh) |
| `session_start_time` | 1504 | uint32 | Session Start Time (hhmmss) |
| `session_duration_s` | 1508 | uint32 | Session Duration (s) |
| `session_end_time` | 1512 | uint32 | Session End Time (hhmmss) |
| `session_user_id` | 1600 | string | User ID (20 chars) |
| `smart_vehicle_detected` | 1620 | uint32 | Smart Vehicle Detection |

### Number Registers (Read/Write)

| Key | Address | Type | Range | Description |
| --- | --- | --- | --- | --- |
| `failsafe_current_a` | 2000 | uint16 | 6–32 A | Fallback current when EMS offline |
| `failsafe_timeout_s` | 2002 | uint16 | 6–120 s | Time before failsafe activates |
| `set_current_a` | 5004 | uint16 | 0–32 A | Dynamic charging current limit (write-only) |

### Button/Control Registers (Write-Only)

| Key | Address | Value | Description |
| --- | --- | --- | --- |
| `send_keepalive` | 6000 | 1 | Life Bit – must be written regularly |
| `start_session` | 5006 | 1 | Start charging session |
| `stop_session` | 5006 | 2 | Stop charging session |

*Note: Voltage sensors and some other registers from the vendor PDF are not exposed on the Next as they returned invalid data in testing.*

### Webasto / Ampure Unite differences (v1.2.0+)

Picking the **Unite** model in the config flow switches to a corrected register map (community readouts from issue [#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37), confirmed on firmware 3.156 and 3.187):

- The telemetry block (~100–1513) is read as **input registers** on the Unite; the Next answers on both holding and input, the Unite only on input. This is why a Unite configured as "Next" reads all sensors as `0`.
- `energy_total_kwh` is decoded as a 32-bit value across registers `1036`+`1037` in **0.1 kWh** units.
- `charged_energy_wh` (`1502`) is a `uint32` on the Unite.
- `charge_point_state` (`1000`) uses the Unite's 9-state enum.
- Next-only registers (smart-vehicle-detected `1620`, start/stop-session command `5006`) are not read on the Unite.
- Start/stop on the Unite is the "Charging enabled" switch, a charging hold in `ModbusBridge`, behind the `charging_control` option (off by default, because the hold conflicts with other software that writes `5004`, for example evcc). `start_session`/`stop_session` resume and pause the same hold on the Unite; a `stop_session` hold has `until_unplug` set and ends after `cable_state` showed a car (2 or 3) and then none, or when the session markers stored with the hold show that the session ended between two polls (`session_end_time` changed, or `charged_energy_wh` dropped; both change when a session ends on firmware 3.187, while the start time stays `0` in a 0 A session); a switch hold stays. `stop_session` with no car connected (last poll) is a no-op, as on the Next. Off writes `0` to `5004` and redirects later writes of `5004` (the requested limit is kept, with a debug log). The Unite can change `5004` by itself (0 A becomes 6 A for a car without a session, an OCPP restart, the fail-safe; see `unite-charging-control.md`), so the coordinator calls `async_reassert_charging_hold()` after each successful poll: it reads `5004` and writes `0` when the value is not `0`. On writes the requested limit back (fallback: the limit read before the pause, then the variant maximum). The hold (`ChargingHold`: paused, requested limit, `until_unplug`, `vehicle_seen`, the session markers) is stored per entry in a `Store` (`webasto_next_modbus.<entry_id>.charging_hold`). Setup loads it before the first poll and the platforms, so a restart, an offline wallbox or a disabled switch entity does not lose it; the switch only shows the bridge state. One lock in `ModbusBridge` serialises pause, resume, the unplug release (`async_release_after_unplug`, which decides and writes under the lock and writes the requested limit as it is, 0 included), the re-assert and every `5004` write. A resume without a hold writes nothing. The store is saved at once as an entry task (unload waits for it). The store is loaded for every model: when charging control is not in effect (option off, or the model changed to the Next), setup writes the requested limit of a stored active hold back and removes the store. evcc (Vestel driver) and unite_ev_charger use the same `5004` method.
- On the Unite, the current limit `5004` is also read back (optional), as evcc and unite_ev_charger do, into the diagnostic sensor `applied_current_limit_a`. The number `set_current_a` stays write-only on both models, so it keeps showing what was set: automations that compare their target with it (the solar optimizer) do not write again when the Unite changes the limit by itself. During a charging hold the sensor shows what the wallbox set (for example 6 A); the re-assert after the poll writes `0` again, and the requested limit of the hold does not change.
- The session RFID tag is input register `1516` (15 registers) on the Unite, not `1600`. It needs firmware 3.156 or newer, so it is optional.
- The Unite's serial number (input `100`, 25 registers), firmware version (input `230`, 50 registers), brand (input `190`, 10 registers) and model (input `210`, 5 registers) are read in a background task that starts after the charging hold update of a successful poll, so the 0 A re-assert never waits behind them, and pushed to the device registry. Each register gets one attempt with no retry (`async_read_register_single_attempt`). It has no budget of its own: the connection queues requests, and only the connection's request timeout (`REQUEST_TIMEOUT`, counted once the request is sent) ends it and drops the link. A rejected register is not asked again. A timeout ends the round, keeps what was read, and the next round asks only for what is missing. Three rounds, then the integration stops asking. The brand becomes the manufacturer and the model the `model_id`. Entities do not send a manufacturer (`build_device_info`), so an entity added later, for example on the first REST refresh, does not reset the brand. Setup sets the default manufacturer `Webasto`: on the Next always, on the Unite only while the device has none.
- The Unite's text registers hold one UTF-16BE character per register (encoding `utf-16-be`), as evcc's Vestel driver reads them.
- Unite-only optional registers: per-phase voltage `1014`/`1016`/`1018` (volts), chargepoint power `400`, installed phases `404` (`0` = single-phase, `1` = three-phase; evcc offers phase switching only on `1`; `3` also maps to three-phase, in case a firmware reports a phase count), and the active phase mode at `405` — written by the "Three-phase charging" switch (`0` = single-phase, `1` = three-phase) and read back from the same register. Register `405` is undocumented in the vendor spec; phase switching has been confirmed on firmware 3.187 (#37) and the switch carries `_attr_assumed_state = True` because behaviour on other Unite firmwares is unverified.

## Software components

- `__init__.py` – Integration setup/teardown, service registration in `async_setup` (action-setup rule), and coordinator bootstrap. Gets the Modbus unit from Home Assistant's shared connection (`async_get_unit`, no I/O; an unreachable wallbox surfaces from the first refresh as `ConfigEntryNotReady`) and starts the Life Bit loop.
- `const.py` – Constants, register descriptions (including the Unite-specific layout), and enum mappings. The integration version lives in `manifest.json` / `pyproject.toml`, not here.
- `hub.py` – `ModbusBridge` on a `ModbusUnit` from Home Assistant's shared connection: register map, decoding, bounded retries, read/write helpers and the background "Life Bit" loop.
- `rest_client.py` – `RestClient` for optional REST API communication. Handles JWT authentication, token refresh, and API calls for features not available via Modbus; uses Home Assistant's shared aiohttp session.
- `coordinator.py` – Modbus `DataUpdateCoordinator`: schedules read cycles, emits the dispatcher-based device triggers when relevant state changes are detected, and raises/clears the connection repair issue.
- `rest_coordinator.py` – Separate `DataUpdateCoordinator` for the optional REST API, so the web interface never delays Modbus. Keeps the last good data when a poll fails, raises `ConfigEntryAuthFailed` on rejected credentials (reauth flow, polling stops), and pushes firmware/hardware versions and MACs to the device registry.
- `config_flow.py` – User, DHCP discovery, options, **reconfigure** and **reauth** flows with validation and duplicate protection. Includes optional REST API credential configuration.
- `device_trigger.py` – Device-trigger registry and helpers used by `coordinator.py` to fire triggers (`async_fire_device_trigger`) for charging / connection / cable / fault events.
- `diagnostics.py` – Config-entry diagnostics download (REST username and password are redacted).
- Platform modules (`sensor.py`, `number.py`, `button.py`, `switch.py`, `binary_sensor.py`, `text.py`) – Entity classes backed by static descriptions. `binary_sensor.py` exposes the always-available **Connected** sensor and a **Charging** sensor (`device_class: battery_charging`); the `switch`/`text` platforms provide REST-backed entities (free-charging toggle and tag ID) plus the Unite-only three-phase switch.
- `services.yaml` – Service schemas surfaced to Home Assistant.
- `icons.json` – Entity icons (icon-translations rule).
- `quality_scale.yaml` – Per-rule status for the HA integration quality scale (Platinum).
- `translations/en.json`, `translations/de.json` – Entity, state, exception, device-trigger, config-flow and options-flow translations.

## Data flow

1. The config flow collects user input, performs a probe read, and stores a unique ID.
1. `async_setup_entry` creates the `ModbusBridge`, optionally the `WebastoRestClient`, and the `DataUpdateCoordinator`.
1. After the coordinator completes its first refresh, the `ModbusBridge` starts a background "Life Bit" task.
1. The Life Bit task writes `1` to register `6000` every `comTimeout / 2` seconds (register `2002`, clamped to 2–30 s), as the Modbus specification requires. On the Unite it writes every `comTimeout / 4` seconds and assumes 20 s (the Unite default) when register `2002` is not known. The task takes `comTimeout` from the regular data poll (and from `set_failsafe` writes) and sends only the write, so each write is due one interval after the previous one began. A change to `comTimeout` outside Home Assistant (in the web interface or by another Modbus client) takes effect at the next poll, up to one scan interval later; until then the task writes at the old interval. The wallbox clears it to `0` (a Next on firmware 3.1.16 does so about `comTimeout / 2` after each write). This prevents failsafe mode. While the wallbox is unreachable the loop backs off (2 s doubling to 30 s) and is woken early by the next successful data poll.
1. The coordinator batches register reads, decodes values via helpers in `const.py`, and caches structured dictionaries.
1. If REST API is enabled, the coordinator also fetches data from the wallbox web interface (firmware info, LED brightness, diagnostics, etc.).
1. Entities subscribe to the coordinator and expose the relevant keys to Home Assistant.
1. Write operations (`set_current`, `set_failsafe`) call `ModbusBridge.async_write_register`, clamp inputs, and request an immediate refresh.
1. REST API write operations (LED brightness, free charging, restart) call `WebastoRestClient` methods.
1. All Modbus operations share a single TCP connection protected by an asyncio lock. REST operations use a separate aiohttp session.

## Error handling

- **Setup**: one connection attempt; on failure a translated `ConfigEntryNotReady` lets Home Assistant retry with its own backoff.
- **Operation retries**: reads are attempted 3×, writes 2×, with a 30 s total budget per operation. A timed-out request drops the link, so the next attempt opens a fresh one instead of waiting on a dead peer. Modbus exception responses are not retried. After unload the bridge sends nothing, not even a retry of a request that was in flight. Cancellation (unload, timeouts) is propagated, not retried.
- **Lasting outages**: after 3 failed polls a repair issue is raised; it is removed on the next successful poll.
- **Communication errors**: Raise `UpdateFailed`, automatically retried by the coordinator on the next polling interval.
- **Individual register errors**: Logged and surfaced as `None` without blocking the entire payload.
- **Write helpers**: Clamp values to safe ranges and surface validation errors back to the UI.
- **Persistent connectivity failures**: Publish Home Assistant notifications to alert the user.

## Testing strategy

- Config flow tests covering happy path, connection failures, and duplicate detection.
- Coordinator tests that validate decoding, delta handling, and retry behaviour under simulated Modbus failures.
- Entity snapshot tests to guard the number of exposed entities and their metadata.
- Service tests asserting register writes, clamping, and refresh behaviour using the virtual wallbox simulator.
- `pytest-homeassistant` fixtures (Home Assistant's official test package) provide a realistic Home Assistant core for integration-level tests.

## Assumptions and open items

- Defaults assume TCP port `502` and unit ID `255`; both are user-configurable during onboarding.
- The wallbox accepts a **single** Modbus TCP client at a time. Inside Home Assistant, every user of the shared connection to the same host/port shares that slot (the config flow's test read included), and the connection holds it for the lifetime of the config entry. A booting wallbox or a stale socket from another client therefore manifests as transient connection errors that are retried automatically.
- Registers a given firmware doesn't implement are handled automatically: optional blocks are dropped from the read plan after the first error response that says the register does not exist, and the corresponding entities become unavailable rather than spamming warnings. An optional block that times out is not dropped: it keeps its last good values, the rest of that poll skips the other optional blocks (the bulk read shares one `OPERATION_TIMEOUT`; skipped blocks keep their values too), and blocks that failed before are read last, after the blocks that answer. After 3 timeouts in a row the block is skipped for 10 minutes (its values are `None`), then read again.
- The Unite three-phase switch (holding register `405`) is undocumented in the vendor Modbus spec and confirmed on firmware 3.187 ([#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37)); on other Unite firmwares the behaviour is unverified.
- The wallbox web interface uses a self-signed TLS certificate, so the REST client is built on `async_get_clientsession(hass, verify_ssl=False)`.

## Future enhancements

- **Additional translations**: Expand language support beyond English and German (e.g., French, Spanish, Dutch).
- **Off-Peak Charging**: Leverage the REST API to control off-peak charging schedules and time windows.
- **Skip Random Delay**: Add button entity to skip the randomized charging delay via REST API.
- **Network diagnostics**: Surface additional network interface information from the REST API.
