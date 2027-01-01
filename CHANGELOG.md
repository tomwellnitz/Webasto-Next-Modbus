# Changelog

## [Unreleased]

### Added

- **Home Assistant finds the wallbox by itself.** A new Next is recognised by its hostname (`NEXT-WS…`). A new Unite is recognised by a MAC address of its maker Vestel, and offered only after it reports the brand Webasto or Ampure over Modbus. The Unite part is not confirmed on a real wallbox yet ([details](docs/reference.md#discovery)).
- **A changed IP address is followed automatically**, on the Next and the Unite. The integration remembers the MAC address of the wallbox and updates the host when the router gives it a new address. It does not need the REST API. Entries set up with a hostname are not changed.
- Every field in the setup, options, reconfigure and login forms has a short explanation.

### Changed

- The update interval, model, variant and name are now stored only as options of the entry, and the connection settings only as its data. Existing entries are converted on the first start; nothing changes for you.
- The *Randomised start delay* number (Unite) has the device class *duration*.

### Documentation

- The README and the reference describe every setup field and every option, with the names shown in Home Assistant.

## [2.4.0] - 2026-12-31 - More Unite settings and device details

### Added

- **Unite settings from the REST API, read-only.** *Authorization mode* is a sensor (RFID list, any RFID card, autostart or the OCPP backend); with *Accept all RFID cards* or *Autostart*, turning free charging off does not keep others from charging. Disabled by default: the operation mode, installation current limit, load shedding minimum current, unbalanced load maximum current and load management mode as sensors; off-peak charging on weekends and unbalanced load detection as binary sensors. Home Assistant cannot change these settings ([#195](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/195), thanks to [@beschoenen](https://github.com/beschoenen)).
- **Change four Unite settings from Home Assistant.** *Off-peak charging* is a switch. *Continue charging after power loss* and *Wi-Fi hotspot* are switches that start disabled, so nobody opens an access point by accident. *Authorization mode* is also a select that starts disabled, because *Autostart* lets anyone charge. Each value is written in the form the wallbox reports it, and the REST client refuses every other field, so installer settings, network fields and secrets cannot be written. Each entity appears only when the wallbox reports its field Tested on a Unite with firmware 3.187 using an earlier version of this change ([#196](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/196), thanks to [@beschoenen](https://github.com/beschoenen)).
- **Applied current limit sensor on the Unite** (diagnostic). It shows the charging current limit (register 5004) that the wallbox reports at each poll, as evcc and unite_ev_charger read it, also when the wallbox changes it by itself (for example 6 A after a 0 A write without a session, or the fail-safe current after a keep-alive gap). The *Charging current limit* number is unchanged and keeps showing the last value that was set. The Next is unchanged ([#194](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/194), thanks to [@beschoenen](https://github.com/beschoenen)).
- **Unite session RFID and identity over Modbus.** The *User ID* sensor (disabled by default) now shows the RFID tag of the session on the Unite, read from input register 1516 (firmware 3.156 or newer). The serial number and firmware version appear on the device page; they are read once, in the background after the first successful poll, so a firmware that does not answer them never delays a poll. The registers and their UTF-16BE text decoding are the ones evcc uses for the same wallbox ([#193](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/193), thanks to [@beschoenen](https://github.com/beschoenen)).
- **Brand and model of the Unite on the device page.** The brand (input register 190) becomes the manufacturer and the model code (input register 210) the model ID. They are read once, with the serial number and the firmware. Registers and decoding match evcc's Vestel driver.
- **Installed phases sensor on the Unite** (diagnostic, disabled by default), from input register 404: single-phase or three-phase. evcc offers phase switching only when it reads three-phase ([#193](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/193), thanks to [@beschoenen](https://github.com/beschoenen)).

### Changed

- README and `docs/reference.md` say that the *User ID* sensor stores the RFID tag of each session in the recorder history once enabled, and how to exclude it.

### Documentation

- **New [`docs/rest-api-unite.md`](docs/rest-api-unite.md)** lists the 133 REST configuration fields of a Unite, with their allowed values and notes on authorization mode, off-peak charging, installation limits and the Wi-Fi hotspot ([#195](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/195), thanks to [@beschoenen](https://github.com/beschoenen)).

## [2.3.0] - 2026-12-17 - Start and stop charging on the Unite

### Added

- **Start and stop charging on the Unite.** A new *Charging control* option (Unite only, off by default) adds the *Charging enabled* switch and makes `start_session` and `stop_session` work on the Unite, so the three session blueprints work there too. Like a session on the Next, a hold from `stop_session` ends when the car is unplugged, also when the unplug fell between two polls, and `stop_session` does nothing with no car connected; a hold from the switch stays until the switch is turned on. The switch stops charging by holding the charging current limit (register 5004) at 0 A, and starts it again with the last requested limit. The Unite has no start/stop command (5006), and it can change the limit by itself (for example 0 A to 6 A for a car without a session), so the integration writes 0 A again after each poll while the switch is off. Limits set while it is off are kept for the restart, with a debug log entry. The hold and the requested limit are stored, so they survive a restart of Home Assistant, also while the wallbox is offline. Keep free charging on, so that each plug-in starts a session. Leave the option off if other software (for example evcc) controls the current. Tested on a Unite with firmware 3.187; see `docs/unite-charging-control.md` ([#184](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/184), thanks to [@beschoenen](https://github.com/beschoenen)).

### Fixed

- **"Charge until full" and "Charge target" work without a phone.** With the optional notification device left empty, Home Assistant rejected the whole automation (`value should be a string ... device_id`). They now call the phone's notify action only when a phone is selected ([#186](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/186), thanks to [@beschoenen](https://github.com/beschoenen)).
- Blueprints "Event notifications" and "Solar surplus optimizer" now state the minimum Home Assistant version, like the others.
- **`set_failsafe` says what was set when the timeout write fails.** The current (register 2000) and the timeout (2002) cannot be written in one request. When the timeout write fails, the error now says that the current was already set, so you know what to retry ([#187](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/187), thanks to [@beschoenen](https://github.com/beschoenen)).

## [2.2.0] - 2026-12-17 - Unite cable locking, Modbus reliability

### Added

- **Cable locking switch on the Unite** (REST API). On the Unite's Type 2 socket, it keeps a cable plugged into the wallbox locked while no car is connected; with a car connected the cable is always locked. It shows and changes the wallbox setting `installationSettings.lockableCable`. The switch appears only when the wallbox reports this setting. It is an installer setting, so it starts disabled: enable it on the device page ([#175](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/175), thanks to [@beschoenen](https://github.com/beschoenen)).

### Fixed

- **No `connection_lost` trigger on every setup retry.** If the wallbox was unreachable when Home Assistant started, every setup retry fired `connection_lost`, and `connection_restored` never followed. The connection triggers now fire only after the wallbox was reachable once. A reload while the wallbox is offline (for example after an options change) no longer loses the state: `connection_restored` still follows a `connection_lost` from before the reload ([#180](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/180), thanks to [@beschoenen](https://github.com/beschoenen)).
- **A wallbox that is offline when Home Assistant starts gets the connection repair issue.** Every setup retry starts a new poll counter, so the count of failed polls started at 0 again and never reached the threshold. The count now survives the retries and reloads. It is cleared after a successful poll, when the entry is disabled and when it is removed ([#180](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/180), thanks to [@beschoenen](https://github.com/beschoenen)).
- **The keep-alive is no longer held up by reading the fail-safe timeout.** Before each keep-alive write, the integration read the fail-safe timeout (register 2002). With retries, that read could take up to 30 seconds, longer than a short fail-safe timeout, so the wallbox dropped to its fail-safe current. The keep-alive now takes the timeout from the regular poll and only writes, so each write is due one interval after the previous one ([#182](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/182), thanks to [@beschoenen](https://github.com/beschoenen)).
- **Wider keep-alive margin on the Unite.** The Unite gets the keep-alive every quarter of the fail-safe timeout instead of every half. Until the timeout is known, the integration assumes the Unite default of 20 seconds instead of 60 seconds. Before, that meant a write every 30 seconds, longer than the timeout itself. The Next is unchanged ([#182](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/182), thanks to [@beschoenen](https://github.com/beschoenen)).
- **A timeout on an optional register no longer fails the whole poll.** On a firmware that does not answer an optional register, for example the Unite phase switch register, all entities became unavailable although the core registers worked. The optional values now show as unknown for that poll. If the register does not answer in 3 polls in a row, the integration stops reading it until the entry reloads and logs a warning, so a missing register does not slow down every poll ([#183](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/183), thanks to [@beschoenen](https://github.com/beschoenen)).

## [2.1.1] - 2026-12-17 - Settings and REST fixes

### Fixed

- **Settings no longer show a value the wallbox did not apply.** After a change, the free charging switch, the phase switch, LED brightness, the randomised start delay and the LED dimming level show the requested value until the wallbox reports it. When the wallbox accepted the change but did not apply it, they showed the requested value until Home Assistant restarted. They now show the real value again within about two minutes ([#176](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/176), thanks to [@beschoenen](https://github.com/beschoenen)).
- **`set_led_brightness` on a Unite now reports a usage error.** The Unite has no 0–100 LED brightness, only the LED dimming level. The action reported a failed write ("Failed to set the LED brightness: ..."). It now rejects the call as invalid, with a message that points to the LED dimming level. The action description says that it is for the Next ([#179](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/179), thanks to [@beschoenen](https://github.com/beschoenen)).
- **Signing in again with the same REST password resumes REST updates.** After a rejected login, for example a temporary account lock, REST polling stops until the entry reloads. Reauthentication, or saving the options without a change, did not reload the entry, so the REST entities stayed stale until a restart. Both now reload it ([#178](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/178), thanks to [@beschoenen](https://github.com/beschoenen)).
- **A malformed item in a REST answer no longer fails the whole REST update.** Items that are not objects, for example `null`, are skipped. Before, one such item made every REST entity unavailable until the next good answer. An answer with no usable item at all still counts as failed, so the previous values stay ([#178](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/178), thanks to [@beschoenen](https://github.com/beschoenen)).

## [2.1.0] - 2026-12-17 - Separate REST API host, for evcc's Modbus proxy

### Added

- **The REST API can use a different host than Modbus.** Under ⋮ → **Configure**, the new optional *REST API host* field sets the address of the wallbox web interface, for example when Modbus goes through a gateway. Leave it empty to use the Modbus host, as before. It takes a hostname or IP address only; a scheme, port or path is rejected. Use it with evcc's Modbus proxy (see `docs/support.md`). The device page links to this host, and diagnostics redact it ([#171](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/171), thanks to [@beschoenen](https://github.com/beschoenen)).

## [2.0.2] - 2026-12-13 - REST login on newer Unite firmware

### Fixed

- **REST API login works on wallboxes that answer with HTTP 201.** Some firmware answers a successful login with `201 Created` instead of `200 OK`. The integration treated that as a failed login, so the REST API could not be set up ("Login failed with HTTP 201"). Every 2xx answer now counts as success ([#168](https://github.com/tomwellnitz/Webasto-Next-Modbus/pull/168), thanks to [@beschoenen](https://github.com/beschoenen)).

### Documentation

- **Shorter README**: install, setup, blueprints and the most common problems on one page. Entities, actions and data updates moved to [`docs/reference.md`](docs/reference.md), troubleshooting and limitations to [`docs/support.md`](docs/support.md).
- **New [`docs/automations.md`](docs/automations.md)** describes every device trigger, when it fires and the variables it passes (such as `trigger.fault_code`), with YAML examples.

### Development

- **The `virtual_wallbox` TCP simulator runs on tmodbus' Modbus server** instead of pymodbus' datastore API, which pymodbus 3.15 deprecated and v4 removes ([#109](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/109)). `serve_tcp` and the `virtual-wallbox` CLI work as before; `VirtualWallboxRegisters` and `build_router` replace the pymodbus data block and device context.
- `AGENTS.md` rewritten for coding agents: rules and pitfalls only, including the Next / Unite split. Removed outdated files (`info.md`, the REST roadmap, an unused markdownlint config, the vendor register PDF). Renovate also updates the optional pre-commit hooks.
- Renovate no longer bumps the `modbus-connection` / `tmodbus` / `pymodbus` dev pins. Home Assistant usually pins older releases than PyPI's newest, so the grouped Home Assistant PR would have stayed red and blocked the monthly Home Assistant updates. `tests/test_dependency_pins.py` flags the HA update that changes them.
- The weekly *Upstream compatibility* canary works again: it read the `modbus` manifest by importing that package, which needs the requirements it was about to install, so it failed before checking anything. The real-HA smoke test now waits until the recorder has written the wallbox states before stopping Home Assistant, which made it fail now and then on slow runners.
- The `pymodbus<3.12` hold is gone. The dev group pins pymodbus to what Home Assistant's `modbus` integration requires (it still imports pymodbus), and `tests/test_dependency_pins.py` checks it like the other Modbus pins.

## [2.0.1] - 2026-11-30 - Ready for the Home Assistant Marketplace

### Changed

- **Ready for the Home Assistant Marketplace** (Home Assistant 2026.11 replaced HACS with it). The integration ships its icon and logo in its own `brand/` folder, so the Marketplace shows them before install. The README explains installing through the Marketplace; HACS on Home Assistant 2026.9 and 2026.10 still works as before, and HACS installations move to the Marketplace by themselves.

### Fixed

- **Blueprints no longer use the deprecated `config_entries` device attribute** (warning since Home Assistant 2026.8, error from 2027.8). *Charge target*, *Charge until full* and *FastCharge / FullCharge control* now read `config_entry_id` and require Home Assistant 2026.9, like the integration. Re-import them to get the update.
- The *LED brightness* number uses `UnitOfRatio.PERCENTAGE` instead of the deprecated `PERCENTAGE` constant. The unit is still `%`, so history and statistics are unchanged.

### Development

- **Dependency updates come from Renovate instead of Dependabot** (`.github/renovate.json5`, [#145](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/145)). Same rules as before (weekly, 7-day release age, 2 days for patches, auto-merge for patch and minor), plus a *Dependency Dashboard* issue.
- `pytest-homeassistant` and the `modbus-connection` / `tmodbus` dev pins are updated in one PR, and `tests/test_dependency_pins.py` fails while the pins and Home Assistant's `modbus` manifest disagree.

## [2.0.0] - 2026-11-30 - Home Assistant's shared Modbus connection

### Upgrade notes

- **Requires Home Assistant 2026.9 or newer.** HACS offers 2.0.0 only from that version on; older installations stay on 1.4.0.
- No reconfiguration is needed: config entries, devices, entity IDs, history and automations stay as they are.
- **Ampure Unite: the *Charge point state* `unavailable` is now `out_of_service`** (shown as *Out of service* / *Außer Betrieb*). Automations, templates or dashboards that check this sensor for `unavailable` on a Unite must use `out_of_service` instead. The Next is not affected.

### Changed

- **The Modbus connection now comes from Home Assistant's `modbus` integration** (`async_get_unit`, backed by `modbus-connection` / tmodbus) instead of a pymodbus client of our own. Home Assistant owns the connection: it reconnects by itself, and anything in Home Assistant that talks to the same wallbox through it shares its single Modbus TCP slot instead of competing for it.
- **The integration no longer installs pymodbus.** `manifest.json` has no requirements left, so a Home Assistant release that bumps pymodbus (as 2026.7 did, see [#88](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/88)) can no longer block it from loading.
- **Reconfigure tests the new host, port and unit ID before saving them** and shows *cannot connect* (keeping what you typed) instead of saving settings that then fail on the reload. This was not possible before because the running entry held the wallbox's only Modbus TCP slot.
- A timed-out Modbus request drops the connection, so the next attempt does not wait on a dead peer. Each request asks for a 5 s timeout where modbus-connection supports it (4.11 or newer, as shipped with Home Assistant 2026.10); Home Assistant 2026.9 ships 4.10, whose own 10 s default applies. Either way an operation, retries included, stays within 30 s.
- `integration_type` is now `device` (one config entry per wallbox).
- **Enable debug logging** on the integration's page now also logs the Modbus connection (`modbus_connection`, `tmodbus`); `docs/support.md` lists the loggers for `configuration.yaml`.

### Fixed

- **A Unite that reports the OCPP state "Unavailable" no longer looks offline.** The state was stored as `unavailable`, which is Home Assistant's own "entity unavailable": the sensor looked disconnected, history showed a gap, and automations could not tell this state from a lost connection.

### Development

- Tests run Home Assistant's real shared connection against the virtual wallbox TCP simulator (`tests/test_shared_connection.py`); transport tests use `modbus_connection.mock.MockModbusConnection` or a scripted unit.
- The dev group pins `modbus-connection[tmodbus]` / `tmodbus` to what Home Assistant's `modbus` integration requires in the HA version the tests run against. pymodbus is only left in the dev group for the simulator.
- **Tests run against Home Assistant 2026.11 with Home Assistant's own test package.** From 2026.11 on, Home Assistant publishes `pytest-homeassistant` with every release. It replaces `pytest-homeassistant-custom-component`, which gets no 2026.11 release. The test environment now pulls in Home Assistant's own pins, among them Pillow 13.0.0.
- The weekly upstream check installs the requirements of Home Assistant's `modbus` integration and checks that `async_get_unit`, `async_get_temporary_unit` and the `ModbusUnit` methods the bridge uses still exist.

## [1.4.0] - 2026-10-04 - Unite REST API, stable device IDs, hardened Modbus and REST

### Upgrade notes

- **Make a Home Assistant backup before updating.** Device and entity IDs move from the host to the config entry (see *Fixed*). The migration runs once on the first start and keeps your entity IDs, history and automations, but it cannot be undone by downgrading.
- **Charging currents of 1–5 A are now rejected** by the *Charging current limit* number and the `set_current` service (IEC 61851 minimum is 6 A; `0` still pauses). Automations that set such values now fail with an error instead of being sent to the wallbox.
- *Charged energy* changes from `state_class: total` to `total_increasing`. The existing statistics continue; from now on the reset at the start of a session counts as a new cycle instead of negative energy.
- A few niche diagnostic entities are now disabled by default on **new** installations; existing entities stay as they are.

### Added

- **REST API support for the Ampure / Webasto Unite** ([#97](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/97), thanks @lonkhuijzen for the reverse-engineering). The Unite serves a different REST surface than the Next — a single flat `/api/configuration-fields/` endpoint with its own dotted field keys, and writes that take only `{fieldKey, value}` — so the REST client is now model-aware. On a Unite, enabling the REST API exposes the **Free charging** switch and **tag ID**, a new **LED dimming level** select (`veryLow`/`low`/`mid`/`high`/`timeBased`, since the Unite has no 0-100 brightness), and a **Randomised start delay** number (0-1800 s). The Next's firmware/diagnostic REST sensors have no Unite equivalent and are not created on a Unite; live telemetry is unaffected — it comes over Modbus.
- **Repair issue** when the wallbox stays unreachable; it clears itself on recovery.
- Devices left over from earlier IP changes can be deleted from their device page.
- **Solar surplus optimizer: phase-aware, with optional phase switching.** With the *Number of phases* sensor the blueprint converts watts to amps for the active phase mode (230 W/A single-phase, 690 W/A three-phase) instead of a fixed factor. On a Unite it can also switch to single-phase charging when the surplus can't carry 6 A on three phases, and back once it can (with headroom and a minimum interval between changes). The current is always lowered before a third phase is added, and while the phase sensor is unknown the blueprint falls back to the fixed factor and never switches. A new option chooses between keeping the minimum current and pausing (0 A) when the surplus is too small; with "keep", a current of 0 A set by hand is left alone.

### Changed

- **Setup** makes one connection attempt and leaves retrying to Home Assistant, instead of blocking startup for up to ~90 s with five attempts. The untranslated (German-only) persistent notifications are gone; a translated error explains a failed setup.
- Service names and descriptions are translated (English, German) and have icons; numeric sensors have a suggested display precision; current/duration numbers get their device class and the fail-safe numbers the *configuration* category.
- Config entries are migrated once (to version 1.3) instead of being rewritten on every setup.
- **`pymodbus` requirement without upper bound** (`>=3.11.2`, previously `<4`): Home Assistant decides the installed version, and a fixed ceiling blocks the integration whenever HA moves past it ([#88](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/88)).
- Tested against Home Assistant 2026.9 and 2026.10 (Probatio validation, new device registry types).

### Fixed

#### Device identity

- **Changing the wallbox's IP address no longer creates new entities.** Device and entity IDs were derived from the host, so *Reconfigure* after an IP change created a second device and `_2` entities, and history, dashboards, automations and device triggers lost their link. IDs are now based on the config entry; existing installations are migrated automatically (same entity IDs, same device).

#### Modbus

- **No more leaked Modbus connections after a network hiccup.** A client that failed mid-request was dropped without being closed, and pymodbus kept reconnecting it in the background, so one Wi-Fi drop could leave several sockets open and lock Home Assistant (or evcc) out of the wallbox's single Modbus TCP slot. Failed clients are now closed right away and pymodbus' auto-reconnect is disabled.
- **Service calls and number changes no longer hang for up to ~2 minutes** when the wallbox stops answering: pymodbus' hidden per-request retries are off, writes are attempted twice and reads three times, and every operation is bounded to 30 s.
- **The keep-alive follows the Modbus specification** ("writes 1 every 1/2 of comTimeout"). It used to wait for the wallbox to clear the bit before writing again, which could exceed short fail-safe timeouts, and after a long outage it could stay silent for up to 5 minutes while polling already worked again. The bit is no longer read back either: a Next on firmware 3.1.16 clears it about comTimeout/2 after each write, so the read only produced a misleading "Life bit still set" debug message.
- **Repeated start/stop commands take effect.** Register 5006 only reacts to a change, so a second *Start charging* after an earlier one was ignored. The command is now preceded by `0`, as the Modbus specification requires.
- **Unite firmwares without register 405 are polled again.** The optional phase-mode register was read first, and an unsupported first register made every poll report the wallbox as offline. Optional registers are now read after the core telemetry, and only dropped from polling when the wallbox reports them as unsupported (exception codes 1/2), not on a transient *busy*.
- Unload and timeouts are no longer swallowed while a Modbus request is in flight (pymodbus turns the cancellation into an I/O error, which the bridge used to retry), and closing the connection during a request no longer crashes it with an `AttributeError`.
- Changing options reloads the entry once instead of twice (two Modbus reconnects on a single-connection device).

#### REST API

- **The REST API can no longer stall Modbus updates.** REST was fetched inside the Modbus poll, so an unreachable web interface delayed every Modbus value by up to ~5 minutes. REST now has its own coordinator (every 60 s) and is fetched in the background at startup.
- **A slow or failing REST endpoint no longer makes every REST entity unavailable.** The Next's web server can take well over 10 s for the *system* section; a timeout there failed the whole poll, so e.g. *Active errors* and *Free charging* showed *unavailable* while the wallbox was reachable. Each endpoint now fails on its own (keeping its last values), the request timeout is 30 s again, timeouts are not retried, and a failed *system* section is tried again on the next poll instead of after 5 minutes.
- **REST entities are created even if the web interface is down at startup** (typical after a power cut) and recover on their own; before, they only appeared after a manual reload.
- **A failed REST poll keeps the last good values** instead of replacing them with empty ones, and *Active errors* shows *unknown* instead of *ok* when the errors couldn't be read.
- **A changed web-interface password starts the reauth flow** at runtime too (HTTP 401 and 403), and polling stops until new credentials are entered instead of retrying the login every few seconds (repeated failed logins can lock the account).
- *Restart wallbox* is sent once (it was retried up to 3×, often after the restart had already started), and a dropped connection while the wallbox goes down counts as success. Configuration writes are not retried either.
- Firmware, hardware versions and MAC addresses now actually appear on the device page; their values are always strings, which the device registry requires from HA 2026.12.
- Concurrent REST calls with an expired token log in only once; the token lifetime comes from the token itself.
- The options flow reports a wrong REST password as such instead of "cannot connect", and REST timeouts surface as translated errors.
- Free charging on the Next is parsed strictly (a `"false"` string read as on).
- The Next-only REST diagnostic sensors are no longer created (permanently unknown) on the Unite.
- IPv6 hosts work for the REST API.
- **Unite REST writes send only the payload verified on hardware** (`{fieldKey, value}`, FW 3.187, [#97](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/97)); the unconfirmed `configurationFieldUpdateType` property is dropped. The Next path is unchanged.

#### Entities, services and triggers

- **Device triggers now pass their data to automations.** The trigger variables were handed over in the wrong shape, so `trigger.id`, `trigger.fault_code`, `trigger.charging_state` etc. were empty. This also broke the bundled *event notifications* blueprint, which filters on `trigger.id`.
- **Enum sensors no longer break on undocumented values** (for example a fault code above 16): they report *unknown* instead of raising on every poll. Fault code 1 now shows its translated name.
- **Session energy statistics**: *Charged energy* resets every session and now uses `state_class: total_increasing`, so long-term statistics and the energy dashboard no longer count the reset as negative consumption.
- **Service calls accept rendered templates** such as `amps: "{{ states('input_number.x') }}"` (`16.0`) and normal booleans for `enabled`; an unknown `config_entry_id` is reported instead of silently ignored.
- A failed phase switch no longer leaves the switch showing a mode that was never applied.
- Writing the charging current via a service no longer updates the number entity from a worker thread, which Home Assistant flags as unsafe.

#### Blueprints

- **Three blueprints could not be used at all.** *Solar surplus optimizer*, *Charge target (kWh)* and *Charge until full* used `unit_of_measurement` in an entity selector, which Home Assistant does not accept, so it rejected the whole blueprint ("Invalid blueprint"). Every blueprint is now validated against Home Assistant's blueprint schema in the tests.
- The solar surplus optimizer now raises the current to the maximum when the surplus exceeds it; before, it kept the old current.

#### Diagnostics

- Diagnostics no longer contain the wallbox address (it was part of the last error message) or the RFID tag of the last session; a REST section with redacted network identifiers was added.

### Development

- **Every release has a title again.** Each CHANGELOG heading carries a short title (`## [X.Y.Z] - YYYY-MM-DD - Title`, `## [Unreleased] - Title` for pre-releases); the release workflow uses it as the release name (`vX.Y.Z - Title`, as shown by HACS and the releases page) and refuses a tag whose heading has none. Releases made by the workflow since 1.1.7 were named after the tag only.
- `uv.lock` is committed and CI installs with `uv sync --locked`; Dependabot uses the `uv` ecosystem and now also bumps `pytest-homeassistant-custom-component` patch releases (every HA release is one), so the tests follow Home Assistant.
- CI runs `./scripts/check.sh --check`, the same read-only script contributors run locally. The script no longer reformats Markdown inside `.venv`, and gained `mdformat`, `actionlint` and a coverage gate (80 % line + branch).
- End-to-end tests in a real Home Assistant; snapshot tests cover every entity (registry entry and state), the device and the diagnostics for both models; a static test checks every register's device class, state class and entity category. The global `pymodbus` / `voluptuous` test stubs are gone.
- **`upstream-compat.yml`** — a weekly canary against the latest Home Assistant: smoke-imports every module and re-runs hassfest, so an upcoming HA release that breaks the integration is caught ~1-2 weeks before users hit it.
- The release workflow refuses a tag that doesn't match the `manifest.json` / `pyproject.toml` version or (for a final release) has no `CHANGELOG.md` section, and runs the full check script.
- Workflows: least-privilege `permissions`, superseded PR runs are cancelled, CodeQL also scans the workflows (`actions`), and `.github/` is linted by yamllint and actionlint.
- Ruff additionally enforces `BLE`, `RUF`, `SIM` and `PT`; one codespell configuration in `pyproject.toml`; pre-commit hooks run the locked tools via `uv run`.
- `webasto-smoke` finds the entities by config entry (it failed with an `ImportError` after the identity change).

## [1.3.1] - 2026-07-02 - Home Assistant 2026.7 compatibility

### Fixed

- **Home Assistant 2026.7 compatibility** ([#88](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/88)) — HA 2026.7 pins `pymodbus==3.13.1`, but the 1.3.0 manifest required `pymodbus>=3.11.2,<3.12`. Home Assistant refused to load the integration with `Setup failed … Requirements for webasto_next_modbus not found: ['pymodbus>=3.11.2,<3.12']`. The manifest and the `pyproject.toml` runtime constraint are widened to `pymodbus>=3.11.2,<4` to cover all HA-Core-shipped pymodbus 3.x versions. No user-side changes required; a Home Assistant restart after updating is enough.

### Added

- `docs/rest-api-reverse-engineering.md` — a short guide explaining how to authenticate against the wallbox's web API, discover endpoints by watching the web UI's network calls, and identify the writes. Intended for contributors adding Unite-specific REST support, since the existing REST mapping was reverse-engineered against a Webasto Next.

### Changed

- Documentation aligned with the HA quality scale Gold/Platinum doc rules: new **Data updates** section (10 s Modbus / 60 s REST / Life Bit cadence) and a consolidated **Known limitations** section in the README; a copy-paste-ready custom YAML automation example using a service action and a device trigger; the Configuration list now documents the *Model* selector (Next vs Unite) and the *Reconfigure* / *Configure* entry points. A stale "a repair issue is raised" note in the README was replaced with the actual reauth-flow behaviour shipped in 1.3.0.
- `docs/architecture.md` updated to reflect the 1.3.0 surface: reconfigure & reauth flows, the Charging binary sensor, the eight device triggers, the Unite-specific register differences confirmed in [#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37), and the Platinum quality scale rules (strict typing, `inject-websession`, icon/exception translations, action-setup).
- `docs/support.md`: the duplicated "Known limitations" subsection now defers to the README (which is now the single, sourced reference).
- HACS card (`info.md`) refreshed to reflect the 1.3.0 surface (Unite model selector, reconfigure/reauth flows, Charging binary sensor, device triggers, Platinum quality scale).

### Removed

- Stale `release_notes.md` from the repository root. The release workflow has long published from the matching `CHANGELOG.md` section instead.
- `webinterface_analysis.json` — one-off endpoint probe artifact from the original Next reverse-engineering session. Its information is already distilled into `docs/rest-api.md`, and the methodology is now captured in `docs/rest-api-reverse-engineering.md`. Kept in git history if needed.

## [1.3.0] - 2026-05-27 - Reconfigure and reauth flows, Platinum quality scale

### Added

- **Reconfigure flow**: change a wallbox's host, port, unit ID or name from *Settings → Devices & Services → ⋮ → Reconfigure* without removing and re-adding the integration.
- **Reauthentication flow**: when the wallbox rejects the REST API credentials, Home Assistant now starts a guided reauth dialog to enter new ones (replacing the previous repair issue). The Modbus side keeps working throughout.
- **Charging binary sensor** (`device_class: battery_charging`) — a simple on/off entity for dashboards and automations, alongside the existing Connected sensor.
- **New device triggers**: *cable connected*, *cable disconnected* and *fault occurred* (in addition to charging started/stopped, connection lost/restored and keep-alive sent). All device triggers are now translated (English/German), and the event-notification blueprint can fire on them.

### Changed

- **Quality scale raised to Platinum.** Every Bronze→Platinum rule is now met or exempt (tracked in `quality_scale.yaml`): the REST client uses Home Assistant's shared aiohttp session (`inject-websession`), the code is strictly typed (`strict` mypy + `py.typed`), entity icons and user-facing exceptions are translated, `PARALLEL_UPDATES` is declared on every platform, and service actions are registered in `async_setup`.

### Fixed

- **Forward-compatibility (HA 2026.6)**: the reconfigure/reauth flows update the entry and rely on the existing update listener for a single reload, avoiding the now-deprecated config-entry-listener-plus-reloading-method combination that becomes an error in 2026.12.
- **Example blueprints**: fixed the FastCharge/FullCharge, Charge-Target and Charge-Until-Full blueprints, which referenced blueprint inputs in templates in a way that failed at runtime; all four blueprints were modernised to the current `triggers`/`conditions`/`actions` syntax and are now guarded by a lint test.
- **REST API logging**: request timeouts are now retried like other transient errors instead of bubbling up as a blank `Failed to fetch <section> section:` warning, and per-section fetch failures (which keep partial/stale data) log at debug instead of repeating a warning every poll. Per-attempt retries also log at debug now (only the final outcome matters). Genuine REST outages are still surfaced once via the throttled coordinator warning.
- **Quieter startup**: the one-time "integration loaded from \<path>" message is now logged at debug instead of warning.

### Internal

- Dependabot tuned: monthly pip cadence, a 7-day cooldown, and auto-merge for low-risk (patch/minor) updates once CI passes.
- Entity icons moved to `icons.json`; exceptions carry translation keys.

## [1.2.0] - 2026-05-24 - Webasto / Ampure Unite support

### Added

- **Webasto / Ampure Unite support**: the config and options flows now have a *model* selector ("Webasto Next" / "Webasto / Ampure Unite"). Existing installs default to "Webasto Next" so nothing changes for current users. Selecting "Unite" switches to a corrected register map: the telemetry block (~100-1513) is read as input registers instead of holding registers, `energy_total_kwh` (1036) is scaled for the Unite's 0.1 kWh units, `charged_energy_wh` (1502) is read as a uint32, `charge_point_state` (1000) uses the Unite's 9-state enum, the Next-only registers (session user id 1600, smart-vehicle-detected 1620, start/stop-session command 5006) are dropped, and the Unite-only registers are added: per-phase voltage (1014/1016/1018), chargepoint power (400) and the active phase mode (405). Fixes the long-standing "all sensor values read 0 on a Unite" reports.
- **Unite phase switching**: a "Three-phase charging" switch (Unite only) toggles the wallbox between single- and three-phase via holding register 405 (`on` = three-phase). The register is undocumented and firmware-dependent (confirmed on FW 3.187, issue #37), so the entity is assumed-state. The "Number of Phases" sensor and the switch readback both reflect the active mode from register 405 (register 404 reports the installed phase count, which stays at 3 on a three-phase install).

### Changed

- The integration is now named **"Webasto Next / Unite"** to reflect that it supports both wallbox models. This is a display-name change only: the integration `domain` (`webasto_next_modbus`), all entity IDs and existing configurations are unchanged.

### Internal

- The virtual wallbox simulator is now model-aware: a Unite simulator serves its telemetry only on input registers (no holding mirror), so the test suite reproduces the real Next-vs-Unite behaviour and guards the Unite register map against regressions.

## [1.1.7] - 2026-05-12 - Offline wallbox handling, modern config entries

### Added

- A diagnostic **"Connected"** binary sensor (`device_class: connectivity`) that reports whether the integration is currently reaching the wallbox. Unlike the regular entities (which go `unavailable` when the wallbox is offline) it stays available and reads `off`, so it can be used directly in automations and dashboards.

### Changed

- **Modern config entry handling**: Runtime data is now stored on `entry.runtime_data` (typed `ConfigEntry[RuntimeData]`) instead of `hass.data[DOMAIN][entry.entry_id]`. Platforms (`button`, `sensor`, `number`, `switch`, `text`) and diagnostics read it directly from the entry.
- **Options flow**: No longer assigns `self.config_entry` explicitly; the base class injects it automatically (Home Assistant 2024.12+). Removes a deprecation warning that would otherwise become an error.
- **Config flow**: `_abort_if_unique_id_configured(reload_on_update=False)` is now passed explicitly to opt out of the implicit reload-on-update path. Combined with the existing update listener this future-proofs us against the deprecation that turns into an error in Home Assistant 2026.12.
- **Service resolver**: Looks up loaded entries via `hass.config_entries.async_loaded_entries(DOMAIN)` and reads each entry's `runtime_data`, removing the last direct dependency on `hass.data[DOMAIN]`.
- `manifest.json` no longer lists `aiohttp` as a requirement: it is part of Home Assistant core, and a `>=` requirement in the manifest can interfere with pip resolving the core pin. It stays in `pyproject.toml` for the test environment.
- The **charging current limit** number is seeded from the wallbox's current register value (rather than starting blank on a fresh install); if the wallbox doesn't answer that read it falls back to the previously stored value. The read now runs as a background task after the entity is added, so a slow-to-respond wallbox can no longer delay the `number` platform setup (previously this could trip the "setup is taking over 10 seconds" warning).
- When the wallbox rejects the configured REST API credentials (HTTP 401), the integration now raises a **repair issue** ("REST API authentication failed") instead of only logging a warning, so it's visible and you know to update the password. The Modbus side keeps working regardless. A non-401 REST login failure (e.g. the wallbox web server still booting) is treated as a transient connection error and retried, not flagged as a credentials problem.

### Fixed

- **Diagnostics**: The REST API username and password are now redacted from the config-entry diagnostics download (previously only `host` was redacted, so the password stored in entry options was exposed).
- **Graceful handling of an offline / booting wallbox**: a Modbus *exception response* (the wallbox answered and rejected the request — common while it boots, or for a register a given firmware doesn't implement) is now distinguished from a transport error. Device exceptions no longer trigger a reconnect-and-retry storm (which caused pymodbus transaction-id desyncs and connection-refused floods), the bulk read bails out after the first failing block with a single "wallbox not responding" message instead of one warning per block, and error logs now include the actual Modbus exception code (e.g. "Illegal Data Address") instead of an opaque object reference.
- **Life-bit loop**: now backs off exponentially (up to 5 minutes) while the wallbox is unreachable — whether it's powered off (connection refused) or still booting (register writes rejected) — logging the failure once and then at debug level, and recovering automatically once the wallbox is up. The keep-alive window is still clamped to a sane minimum with a one-second floor between cycles.
- **REST client**: the aiohttp session is closed when `connect()` fails (no more "Unclosed client session"), and the TLS context is built without `load_default_certs()` so it no longer trips Home Assistant's blocking-call detector. If the initial REST connect fails because the wallbox is still booting, it is now retried automatically (about every 5 minutes) once the Modbus side reconnects, instead of staying disabled until the integration reloads. Repeated "failed to fetch REST data" messages are logged once and then at debug level.
- **REST-controlled entities revert after a few seconds**: setting **LED brightness**, toggling **Free charging** or changing the **Free charging tag ID** now forces an immediate REST re-fetch (the regular REST poll is throttled to 60 s) and the entity keeps the optimistic value until the wallbox confirms it. Previously the value bounced back to the last cached one on the next Modbus poll. The matching `set_led_brightness` / `set_free_charging` services do the same now.
- **Stale Modbus socket after a failed setup**: if the first data poll fails (e.g. the wallbox is still booting), the Modbus connection is now closed before Home Assistant retries. These wallboxes typically accept only one Modbus TCP connection, so a leftover socket made the retry fail with "connection refused".

### Internal

- Removed the unused, stale `INTEGRATION_VERSION` constant from `const.py` (the integration version lives in `manifest.json` / `pyproject.toml`).
- Removed a redundant `available` override on the Modbus register entity base class (it just returned the coordinator-entity default).
- The **Free charging tag ID** text entity now uses the same `unique_id` scheme as the other REST entities (`<slug>-rest-free_charging_tag_id`); the old `host_unit_key` id is migrated automatically in the entity registry, so history and customisations are preserved.
- Replaced a few private-attribute accesses with public accessors: external code now uses `WebastoDataCoordinator.rest_client` and `ModbusBridge.host` / `ModbusBridge.unit_id`.
- Bumped README maintenance badge to 2026.
- Documented the dependency-pinning conventions in `AGENTS.md` (`manifest.json` lists only packages HA core does not provide; `pymodbus` stays pinned to `<3.12`).
- CI: third-party GitHub Actions are pinned to commit SHAs (with `# vX.Y.Z` comments so Dependabot still tracks them), and `dependabot.yml` was tightened (direct deps only, `pymodbus` major/minor held, grouped updates).
- Release workflow: pre-release tags (`v*-beta.*`, `v*-rc.*`, …) are now published as GitHub pre-releases so HACS only offers them under "Show beta versions".

## [1.1.6] - 2026-05-11 - Home Assistant 2026.5 compatibility

### Changed

- **Home Assistant 2026.5 compatibility**: Bumped minimum Python to 3.14.2 (now required by HA core), raised the minimum `aiohttp` to `3.13.5` to match HA core, and updated test dependencies (`homeassistant>=2026.5.1`, `pytest-homeassistant-custom-component==0.13.330`).
- **CI**: Pinned GitHub Actions matrix to Python 3.14.2 (CI and release workflows).

## [1.1.5] - 2025-12-19 - Fix HACS validation

### Fixed

- **HACS Validation**: Fixed a JSON syntax error (trailing comma) in `manifest.json` that caused HACS validation to fail.

## [1.1.4] - 2025-12-19 - Fix charged energy and translations

### Fixed

- **Active Errors**: Fixed "Aktive Fehler" showing "None" in German translation. It now correctly shows "Keine Fehler" (or "No Error" in English) when no errors are present.

## [1.1.3] - 2025-12-16 - Major reconnection fix

### Fixed

- **Major Reconnection Fix**: Completely reworked Modbus connection handling to fix persistent reconnection issues after network interruptions.
  - Old client is now properly closed before creating a new connection, preventing orphaned TCP connections.
  - Added explicit timeout handling for connection attempts.
  - Connection errors (`OSError`, `ConnectionError`) now properly invalidate the client, forcing a clean reconnect.
  - Added pymodbus `reconnect_delay` parameters for automatic reconnection support.
  - Increased retry attempts from 3 to 5 with longer backoff (2s instead of 1s).

______________________________________________________________________

## [1.1.2] - 2025-12-15 - Remove non-functional auto-discovery

### Changed

- **Zeroconf/Auto-Discovery**: Removed non-functional mDNS configuration - Webasto Next wallboxes do not advertise discoverable services. Manual configuration via IP address is required.

______________________________________________________________________

## [1.1.1] - 2025-12-15 - Bug fixes

### Fixed

- **Connection Handling**: Improved error handling for network disconnections - OSError is now properly caught during connection attempts, enabling the retry mechanism.
- **REST API**: Fixed potential crash when making requests without valid token - added proper token validation.
- **Free Charging Switch**: Fixed entity state updates by adding missing `super()._handle_coordinator_update()` call.

______________________________________________________________________

## [1.1.0] - 2025-12-15 - Optional REST API

### Added

- **REST API Integration**: Optional connection for LED control, firmware info, diagnostics, and more.
- **Community Standards**: Added CODE_OF_CONDUCT.md and SECURITY.md.
- **Quality Scale**: Declared "silver" quality scale in manifest.json.
- **Translations**: Full English and German support for all entities.

### Fixed

- **REST API**: Robust retry and error handling, fixed HTTP 405/400 errors on updates.
- **Signal Voltage**: Improved parsing for various firmware formats (comma-separated, labeled).
- **Free Charging Tag ID**: Fixed API field name typos and converted to editable text entity.
- **Charge Point State**: Corrected mapping per Webasto specification.

### Changed

- **Integration Name**: Renamed to "Webasto Next" to reflect multi-protocol support.
- **Documentation**: Updated to cover both Modbus TCP and REST API.
- **Time Formatting**: Session times now formatted as `HH:MM:SS`.

______________________________________________________________________

## [1.0.0] - 2024-03-20 - Initial release

### Added

- Initial release with Modbus TCP support.
