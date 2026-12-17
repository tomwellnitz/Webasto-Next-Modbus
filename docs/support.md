# Troubleshooting and limitations

## Troubleshooting

**Cannot connect during setup**

- Is **Modbus TCP** switched on in the wallbox web interface (expert / installer view)? It is off by default ([#36](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/36)).
- Are host, port (`502`) and unit ID (`255`) right, and can Home Assistant reach the wallbox?
- The wallbox accepts only **one Modbus client**. Inside Home Assistant the connection is shared, but a tool outside it (EVCC, another add-on, a script) that holds the connection keeps the integration out. Stop it and try again.

**Values are unavailable or stale**

A wallbox that is booting or was power-cycled comes back by itself within a few minutes. If polling keeps failing, a repair issue appears under **Settings → System → Repairs**. If the wallbox got a new IP address, change it under ⋮ → **Reconfigure**. If you set a separate **REST API host**, change that one under ⋮ → **Configure**.

**Home Assistant asks for the REST login again**

The wallbox rejected the stored login, for example after a password change. Enter the current one; Modbus keeps working meanwhile.

**Reporting a problem**

1. Turn on **Enable debug logging** on the integration's page, reproduce the problem, then turn it off again to download the log.
1. Download the diagnostics: ⋮ → **Download diagnostics**. Passwords are removed from it.
1. [Open an issue](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues) and attach both, with the wallbox model and firmware.

Questions and ideas are welcome in the [discussions](https://github.com/tomwellnitz/Webasto-Next-Modbus/discussions). Security issues: see [SECURITY.md](../SECURITY.md).

## Known limitations

- **One Modbus client at a time.** See above: a client outside Home Assistant blocks the integration. To use evcc at the same time, let evcc share its connection through its Modbus proxy (`modbusproxy` in `evcc.yaml`). In Home Assistant, set the Modbus host and port to the evcc host and the proxy port. Then enable the REST API features under ⋮ → **Configure** and set **REST API host** to the IP address of the wallbox, because the web interface is not available through the proxy. Let only one side set the charging current: either evcc, or Home Assistant automations such as the solar surplus blueprint, not both at once.
- **No auto-discovery.** The wallboxes do not announce themselves on the network, so you enter the IP address yourself.
- **One wallbox per entry.** Add the integration once for each wallbox.
- **Unite phase switching depends on the firmware.** The register behind the three-phase switch is not in the vendor's Modbus documentation. It is confirmed on firmware 3.187 ([#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37)) and untested on others.
- **Starting and stopping sessions is Next only.** The Unite has no session command over Modbus; pause it with a charging current of `0`.
- **Features differ by firmware.** Values a firmware does not provide are detected and their entities stay unavailable, instead of causing errors.
- **Self-signed certificate.** The wallbox web interface uses one, so the integration does not verify it for this local connection. The login is stored in the Home Assistant configuration and removed from diagnostics.
- **No firmware downgrades.** According to users, Webasto does not allow going back to an older firmware once updated ([#37](https://github.com/tomwellnitz/Webasto-Next-Modbus/issues/37)).
