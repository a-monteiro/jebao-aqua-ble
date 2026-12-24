# Jebao Aqua BLE for Home Assistant

[![Validate](https://github.com/a-monteiro/jebao-aqua-ble/actions/workflows/validate.yml/badge.svg)](https://github.com/a-monteiro/jebao-aqua-ble/actions/workflows/validate.yml)

Controls Jebao aquarium pumps and wavemakers over Bluetooth, with no cloud and no
Jebao account. It works through Home Assistant's own Bluetooth adapter or an ESPHome
Bluetooth proxy.

This is for the **Bluetooth** controllers, which advertise as `XPG-GAgent-xxxx`. For
Wi-Fi models, see
[jebao_aqua-homeassistant](https://github.com/chrisc123/jebao_aqua-homeassistant).

> This is an unofficial project, not affiliated with or endorsed by Jebao. Pumps keep
> your livestock alive: test every change while you are at the tank.

## Supported devices

Jebao and Jecod sell the same pumps under both names. What matters is the controller, so
support is decided by its Gizwits product key, not by the name on the box.

| | Bluetooth wavemaker | Bluetooth return pump |
|---|---|---|
| Product key | `0bc0064708414a2593b2390ca9dbfff1` | `ef4649b70d9a4c0aac513df7c4803a2d` |
| Tested | Two linked wavemakers | One pump |
| Expected to work, not confirmed | **DWP** 3, 5, 9, 16<br>**DCW** 70, 90, 120, 150<br>**DLW** 5, 10, 20, 30<br>**DMP**, Bluetooth-only versions | **DEP** 5000, 6500, 8500, 10000 |

The controllers do not report their model name, so the tested units are listed by type. The
"expected" models are sold as Bluetooth-controlled and use the Jebao Aqua app. The DWP, DCW
and DLW manual also describes the same modes and limits as the tested wavemakers.

**Not supported:**

- Wi-Fi and Wi-Fi + Bluetooth models, such as MLW, MOW, MDP and GDP. Some DMP pumps are
  Wi-Fi + Bluetooth too. Try
  [jebao_aqua-homeassistant](https://github.com/chrisc123/jebao_aqua-homeassistant).
- Other Bluetooth devices: lights, dosing pumps, feeders, filters and pond pumps. They may
  still be discovered, because they use the same Bluetooth name. Do not add them.

Does yours work, or not? Please
[open an issue](https://github.com/a-monteiro/jebao-aqua-ble/issues) with the model printed
on the controller, so it can be listed here.

## What you get

- **Power, speed or flow, and feeding pause**, with the time feeding ends.
- **Wavemakers:** Classic, Sine, Random and Constant modes, frequency, and Pulse or
  Cross-flow. A linked slave follows its master, so those controls are unavailable on it.
- **24-hour program:** turn the pump's own schedule on or off, see it, and replace it.
- **Pause Bluetooth:** frees the pump for the Jebao app for 30 minutes.
- **Fault** sensor, clock offset, and a button to set the pump's clock.

Home Assistant connects to each device once a minute, reads it and disconnects. Every
change is read back from the pump before Home Assistant shows it.

## Install

You need Home Assistant 2026.10 or later and a Bluetooth adapter or active ESPHome
Bluetooth proxy within range.

1. In HACS, open **⋮ → Custom repositories**, add
   `https://github.com/a-monteiro/jebao-aqua-ble` with the type **Integration**, and
   download it. Or copy `custom_components/jebao_aqua_ble` into your `custom_components` folder.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services**. Your pumps should appear as discovered. If not,
   select **Add integration → Jebao Aqua BLE**.

Close the Jebao app first: a pump accepts one connection at a time.

## Set a schedule

Use the **Jebao Aqua BLE: Set schedule** action on the pump's **Program** switch:

```yaml
action: jebao_aqua_ble.set_schedule
target:
  entity_id: switch.my_wavemaker_program
data:
  start_program: true
  blocks:
    - start: "08:00"
      end: "22:00"
      mode: random
      level: 85
    - start: "22:00"
      end: "08:00"
      mode: constant
      level: 50
```

- The action **replaces the whole schedule**. The current one is in the switch's `blocks`
  attribute.
- Modes are `auto` for return pumps, and `classic`, `sine`, `random` or `constant` for
  wavemakers. `stop` works on both.
- `level` is 30–100 %. `frequency` (5–100) applies to Classic and Sine, and `pulse_type`
  (`pulse` or `cross_flow`) to Classic.
- **Blocks must cover all 24 hours.** The pump stops in a gap, so the action refuses one.
  Use a `stop` block if you do want it to stop.
- The schedule runs on the pump, even when Home Assistant is off. Changing speed, flow or
  mode by hand, or feeding, turns the program off, as in the Jebao app.

## Troubleshooting

- **Device unavailable:** close the Jebao app, then check the signal. A Bluetooth proxy near
  the tank usually fixes weak links.
- **The app cannot connect:** turn on **Pause Bluetooth**.
- **Reporting a bug:** debug logs contain your pump's Bluetooth address and passcode.
  Remove both before posting.

## Protocol

GATT service `abf0`, characteristic `abf7` (notify, write without response). Frames are
`00000003 | varint length | flag | command (2) | payload`.

1. Login: `0006` → `0007 <passcode>`, then `0008 <passcode>` → `0009 00`.
2. Status: `0093 SN 12 <bitmap>` → `0094 SN 13 <bitmap> <values>`.
3. Write: `0093 SN 11 <bitmap> <values>` → `0094 SN`.

Values are packed in schema order, and neighbouring bool and enum values share bytes. The
program is 48 slots, `AutoTime00` to `AutoTime47`: start hour and minute, end hour and
minute, mode, level and, on wavemakers, frequency and pulse type. Unused slots are filled
with `EE`. This was worked out for interoperability; no Jebao code is included.

## Contributing

Issues and pull requests are welcome. Run the tests with Python 3.14:

```
pip install -r requirements_test.txt
pytest
```

## License

[MIT](LICENSE)
