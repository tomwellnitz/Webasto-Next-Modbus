# Troubleshooting and limitations

## Troubleshooting

**Cannot connect during setup**

- Is **Modbus TCP** switched on in the wallbox web interface (expert / installer view)? It is off by default ([#36](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/36)).
- Are host, port (`502`) and unit ID (`255`) right, and can Home Assistant reach the wallbox?
- The wallbox accepts only **one Modbus client**. Inside Home Assistant the connection is shared, but a tool outside it (EVCC, another add-on, a script) that holds the connection keeps the integration out. Stop it and try again.

**Values are unavailable or stale**

A wallbox that is booting or was power-cycled comes back by itself within a few minutes. If polling keeps failing, a repair issue appears under **Settings → System → Repairs**. If the wallbox got a new IP address and Home Assistant did not [notice it by itself](reference.md#discovery), change it under ⋮ → **Reconfigure**. If you set a separate **REST API host**, change that one under ⋮ → **Configure**.

**Home Assistant asks for the REST login again**

The wallbox rejected the stored login, for example after a password change. Enter the current one; Modbus keeps working meanwhile.

**Reporting a problem**

1. Turn on **Enable debug logging** on the integration's page, reproduce the problem, then turn it off again to download the log.
1. Download the diagnostics: ⋮ → **Download diagnostics**. Passwords are removed from it.
1. [Open an issue](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues) and attach both, with the wallbox model and firmware.

Questions and ideas are welcome in the [discussions](https://github.com/tomwellnitz/Webasto-Next-Modbus/discussions). Security issues: see [SECURITY.md](../SECURITY.md).

## Known limitations

- **One Modbus client at a time.** See above: a client outside Home Assistant blocks the integration. To use evcc at the same time, let evcc share its connection through its Modbus proxy (`modbusproxy` in `evcc.yaml`). In Home Assistant, set the Modbus host and port to the evcc host and the proxy port. Then turn on **Enable REST API** under ⋮ → **Configure** and set **REST API host** to the IP address of the wallbox, because the web interface is not available through the proxy. Let only one side set the charging current: either evcc, or Home Assistant automations such as the solar surplus blueprint, not both at once.
- **Discovery depends on the network.** Home Assistant finds a wallbox only if it sees its DHCP requests and no other Modbus client is connected. The discovery of a new Unite is not confirmed on a real wallbox ([details](reference.md#discovery)).
- **One wallbox per entry.** Add the integration once for each wallbox.
- **Unite phase switching depends on the firmware.** The register behind the three-phase switch is not in the vendor's Modbus documentation. It is confirmed on firmware 3.187 ([#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37)) and untested on others.
- **The Unite has no session command over Modbus.** The start and stop buttons are for the Next only. On the Unite, turn on the *Charging control* option: it adds the *Charging enabled* switch, which holds the charging current at 0 A, and `start_session` and `stop_session` then start and stop charging; a hold from `stop_session` ends when the car is unplugged ([reference](reference.md#over-modbus-always), [test results](unite-charging-control.md)).
- **Features differ by firmware.** Values a firmware does not provide are detected and their entities stay unavailable, instead of causing errors.
- **Self-signed certificate.** The wallbox web interface uses one, so the integration does not verify it for this local connection. The login is stored in the Home Assistant configuration and removed from diagnostics.
- **No firmware downgrades.** According to users, Webasto does not allow going back to an older firmware once updated ([#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37)).
