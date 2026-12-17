# Unite charging control on firmware 3.187

The *Charging enabled* switch stops and starts charging on the Unite. On firmware 3.187 it works only when free charging stays on all the time. With free charging on, each plug-in starts a session, and the switch holds that session at 0 A until you turn it on. The car does not have to be disconnected.

These findings come from tests on one Unite (EVC04 platform, firmware 3.187, OCPP 1.6J backend) on 2026-12-17. The sources are the wallbox log files (`hmi.log`, `modbusTCP-*.log`, `ocpp-*.log`), the Home Assistant history and the REST API. Other firmware versions can behave differently.

## Recommended setup

1. Turn on the *Charging control* option (Settings > Devices & services > Webasto Next Modbus > Configure). The option is off by default.
1. Set free charging to on, and keep it on.
1. Use the *Charging enabled* switch to stop and start charging. The `start_session` and `stop_session` actions also start and stop charging, but a hold from `stop_session` ends when the car is unplugged.
1. Do not change free charging while a car is connected.

| Switch state | Result |
| --- | --- |
| Off | The integration holds the current limit (register 5004) at 0 A. Each new plug-in starts a session, but the wallbox supplies no current. |
| On | The integration writes the last requested current. The session that is open starts to charge. |

When the switch is off, no person can charge. A person who connects a car, or who uses an RFID card, gets a session at 0 A.

## Findings

### The wallbox changes 0 A to 6 A when no session is open

The wallbox accepts a 0 A write to register 5004 only when a session is open. The status changes to SuspendedEVSE, and the wallbox supplies no current. A 0 A limit that was written during a session stays 0 A after the session ends (test 17:41:06 and test 19:22:48).

The wallbox changes a 0 A write to 6 A when no session is open. The value 6 A is the minimum current of the wallbox (`dlmMinMaxStep`, `minCurrentP1` = 6). This occurs in these conditions:

- A car is connected and no session is open (status Preparing).
- No car is connected and the cable is in the socket (status Available, cable state `cable_only`). Test 19:16:39 showed this. The tests did not check a wallbox without a cable in the socket.

The integration then writes 0 A again after each poll, and the wallbox changes it to 6 A again. When a car is connected next, free charging starts a session at 6 A. The next poll writes 0 A in that session, so the car can charge at 6 A for up to one scan interval. To prevent this, stop charging while the car is still connected.

On firmware before the update the wallbox accepted 0 A in this condition too (`modbusTCP` log of 2026-12-16, before the update restart).

### A new Modbus connection does not change the limit

After a restart of Home Assistant, the limit in register 5004 stayed at 32 A. After the integration was disabled and enabled again, the limit stayed at 10 A (the fail-safe current that the wallbox used during the disabled period). Plug-in does not change a 0 A limit when free charging starts a session (test 17:42:31).

The wallbox changes the limit in these conditions:

- A car is connected and no session is open (see the previous finding).
- The OCPP stack restarts, for example after a change of free charging. The wallbox offers its default current (16 A) for approximately 1 s.
- Home Assistant stops the keep-alive writes for longer than the fail-safe timeout (see [Limits](#limits)).

### Free charging starts a session only at plug-in

With free charging on, the wallbox sends `Authorize` with the free charging tag and then `StartTransaction` when a car is connected. It does this also when the current limit is 0 A.

When you set free charging to on while a car is already connected, the wallbox does not start a session. The car stays in Preparing, and the 0 A limit changes to 6 A (see the previous finding).

Each change of free charging restarts the OCPP stack of the wallbox. A restart stops the open session.

### Home Assistant shows Preparing for a session at 0 A

When a car is connected at 0 A, the charge point state in Home Assistant stays Preparing, although a session is open. The car does not request current, so the wallbox does not report SuspendedEVSE. The wallbox log shows the session (`StartTransaction` in `ocpp-*.log`).

### Reason 2 in currentOfferedEv means the Modbus limit

`hmi.log` records each change of the offered current as `currentOfferedEv` with a reason code. The tests show:

| Reason | Meaning (observed) |
| --- | --- |
| 0 | The wallbox supplies the current that Home Assistant wrote. |
| 2 | The Modbus limit decides the current, for example 0 A, or 6 A from a clamped 0 A write. |

Reason 2 is not the fail-safe current. An earlier analysis read reason 2 as missing keep-alive writes. That analysis was wrong: a written current of 32 A stayed for more than 5 minutes with a fail-safe timeout of 20 s.

### Off-peak charging also blocks a session

When off-peak charging (`generalSettings.ecoCharge`) is on and the time is outside the off-peak period, a new session waits. The LED flashes red and blue. When off-peak charging is set to off, the session starts at once, without a new plug-in.

The REST field `generalSettings.ecoChargeInterval` stays `-` after you set a period in the web interface. The wallbox log shows the period as `ecoStartTime` and `ecoStopTime` in `HH:MM` format.

The recommended setup does not need off-peak charging.

### The Unite has no local remote start

`POST /api/custom-actions/local-remote-start` (documented for the Next in [`rest-api.md`](rest-api.md)) returns HTTP 500 on the Unite. An unknown action name returns the same response. The request does not start a session.

### The session registers show an unplug

These registers show the end of a session (input registers, firmware 3.187, 17 December 2026):

- The end time (register 1512, `hhmmss` in UTC) changes when the session ends. The session ends when the car is disconnected (`StopTransaction`). After the test at 19:22:48 the register showed `192248`.
- The charged energy (register 1502) changes to 0 when the car is disconnected (tests 19:16:41 and 19:22:51).
- The start time (register 1504) shows 0 in a session at 0 A.
- The charging time (register 1508) changes to 0 only when current flows. In the session at 0 A from 19:23:04 it stayed at 188 s.

The integration uses the end time and the charged energy to find a disconnection that no poll saw.

### Modbus has no other control register

On firmware 3.187 the wallbox log shows writes only to registers 2000, 2002, 5004 and 6000. Register 5004 is the only register that controls the charging current.

## Test results

All times are UTC. Free charging was on and off-peak charging was off, unless the table shows a different condition.

| Time | Action | Result |
| --- | --- | --- |
| 17:10:20 | Switch off. Car connected before free charging was set to on. | No session. Each 0 A write changes to 6 A. |
| 17:34:55 | Car connected, off-peak charging on. | Session starts and waits (LED red and blue). No current. |
| 17:36:27 | Off-peak charging off. | Session starts to charge, then the 0 A hold sets SuspendedEVSE. |
| 17:37:37 | Switch on. | Charging at 3.5 kW. |
| 17:40:13 | Switch off while charging. | 0 A and SuspendedEVSE in 10 s. |
| 17:41:06 | Car disconnected. | `StopTransaction`. The limit stays 0 A. |
| 17:42:31 | Car connected. | `Authorize` and `StartTransaction`. 0 A, no current. |
| 17:46:04 | Switch on. | Charging at 3.5 kW from 17:46:14. |
| 19:15:40 | `stop_session` while charging. | 0 A and SuspendedEVSE. The switch shows off. |
| 19:16:39 | Car disconnected. | The hold from `stop_session` ends, and 32 A is written. An automation then sets the switch to off with no session open: each 0 A write changes to 6 A. |
| 19:19:37 | Car connected (limit 6 A). | The wallbox offers 6 A. The automation sets the switch to on, and charging starts at 16 A. |
| 19:21:10 | Switch off while charging. | 0 A and SuspendedEVSE. |
| 19:22:48 | Car disconnected. | `StopTransaction`. The limit stays 0 A. |
| 19:23:02 | Car connected (limit 0 A). | `Authorize` and `StartTransaction`. The wallbox offers 0 A, no current. |

## Limits

- **Fail-safe current.** If Home Assistant stops writing the keep-alive, the wallbox uses the fail-safe current (register 2000) after the fail-safe timeout (register 2002). The minimum fail-safe current is 6 A, so a connected car then charges.
- **Cable lock during a pause.** While the session is held at 0 A, the cable state changes from locked to connected. The tests did not check if the cable can be removed during the pause.
- **A stop without a session end.** A hold from `stop_session` that starts while no session is open (status Preparing) cannot see an unplug that no poll saw: the wallbox records a session end only for an open session. The hold then ends at the next poll that sees no car.
- **Free charging changes.** If you set free charging to on while a car is connected, the switch cannot hold 0 A. Disconnect the car and connect it again.

## Open questions

- Does the backend accept RFID cards that it does not know? With the recommended setup this has no effect, because each session stays at 0 A while the switch is off.
- Which firmware version started to change 0 A to 6 A when no session is open?
