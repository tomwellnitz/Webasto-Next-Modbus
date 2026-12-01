# Automations

The quickest start are the [blueprints](../README.md#blueprints). For your own automations, the integration provides device triggers and actions. It provides no conditions of its own: use a state condition on its entities instead (for example *Charging* is on).

## Device triggers

### Using a trigger in the UI

1. Go to **Settings → Automations & scenes** and create or open an automation.
1. In the **When** section, select **Add trigger → Device**.
1. Pick your wallbox under **Device**, then the trigger under **Trigger**.
1. Select **Save**.

The triggers have no options besides the device. Each one passes trigger variables to the automation, such as `{{ trigger.fault_code }}`, listed below.

### Using a trigger in YAML

```yaml
triggers:
  - trigger: device
    domain: webasto_next_modbus
    device_id: <your wallbox device id>
    type: charging_started
```

Pick the trigger once in the UI and switch to YAML to get the device ID filled in.

Triggers compare two consecutive polls, so they fire at most one poll interval (10 s by default) after the change, and never for the first poll after Home Assistant starts.

### Charging started

`type: charging_started`. Fires when the charging state changes to *charging*.

| Variable | Meaning |
| :--- | :--- |
| `charging_state` | New charging state (`1` = charging) |
| `previous_state` | Charging state before the change |
| `charge_point_state` | Charge point state at that moment |

### Charging stopped

`type: charging_stopped`. Fires when the charging state changes from *charging* to *idle*. Same variables as *Charging started*.

### Cable connected

`type: cable_connected`. Fires when a cable is plugged in, from *disconnected* to any other cable state.

| Variable | Meaning |
| :--- | :--- |
| `cable_state` | New cable state (`1` = cable only, `2` = vehicle connected, `3` = vehicle locked) |
| `previous_state` | Cable state before the change |

### Cable disconnected

`type: cable_disconnected`. Fires when the cable state changes back to *disconnected*. Same variables as *Cable connected*.

### Fault occurred

`type: fault_occurred`. Fires when the wallbox reports a fault after reporting none. A fault that persists does not fire again.

In templates, compare the number, for example `{{ trigger.fault_code == 1 }}`. On the Next, the *Fault code* sensor shows the same fault as a named state (`1` is *Power switch failure*), so don't compare the trigger with the sensor's state name. On the Unite, the vendor has not documented the codes: its sensor shows the plain number too, and the meaning of a code is not known.

| Variable | Meaning |
| :--- | :--- |
| `fault_code` | The fault code as a number |

### Connection lost

`type: connection_lost`. Fires on the first failed poll after the wallbox was reachable.

| Variable | Meaning |
| :--- | :--- |
| `error` | Error message of the failed poll |

### Connection restored

`type: connection_restored`. Fires on the first successful poll after a *Connection lost*.

| Variable | Meaning |
| :--- | :--- |
| `timestamp` | Time of the successful poll (ISO 8601) |

### Keep-alive sent

`type: keepalive_sent`. Fires when a keep-alive is sent by hand, with the *Send keep-alive* button or the `send_keepalive` action. The automatic keep-alive does not fire it.

| Variable | Meaning |
| :--- | :--- |
| `source` | `button` or `service` |

## Actions

The actions and their fields are listed in the [reference](reference.md#actions). In the automation editor, find them under **Add action** by searching for *Webasto*.

## YAML examples

Limit the charging current at night:

```yaml
automation:
  - alias: Wallbox — 6 A at night
    triggers:
      - trigger: time
        at: "23:00:00"
    actions:
      - action: webasto_next_modbus.set_current
        data:
          amps: 6
```

Get a notification on a fault:

```yaml
automation:
  - alias: Wallbox — fault alert
    triggers:
      - trigger: device
        domain: webasto_next_modbus
        device_id: <your wallbox device id>
        type: fault_occurred
    actions:
      - action: notify.mobile_app_my_phone
        data:
          title: Wallbox fault
          message: "Fault code {{ trigger.fault_code }}"
```

Pause charging while the car is plugged in but electricity is expensive, and resume later:

```yaml
automation:
  - alias: Wallbox — pause at peak price
    triggers:
      - trigger: time
        at: "17:00:00"
    conditions:
      - condition: state
        entity_id: binary_sensor.webasto_next_charging
        state: "on"
    actions:
      - action: webasto_next_modbus.set_current
        data:
          amps: 0
```

Entity IDs depend on the name of your device; check yours under **Settings → Devices & services → Entities**.
