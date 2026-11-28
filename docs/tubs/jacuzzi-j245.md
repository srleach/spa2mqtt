# Jacuzzi J-245 (ESPHome, owner report)

This guide sets up the ESPHome component on a Jacuzzi J-245, a J-200 series tub. It uses
the `jacuzzi_j235` definition: the J-245 has the same **encrypted** Balboa-family control
board as the J235.

It follows the setup of one owner, who runs a 2021 J-245 this way and shared the result in
[discussion #42](https://github.com/srleach/spa2mqtt/discussions/42) (November 2026).
Thanks to them for the report.

!!! note "One owner's report"
    The owner checked every sensor below against the topside panel. No captures from a
    J-245 are in the repository, so the statuses come from the [J235 guide](jacuzzi-j235.md)
    and the owner's checks, not from labelled captures of this tub. Start receive-only and
    compare each value with your own topside.

## What the owner saw

| Area | Result |
|---|---|
| Water temperature, setpoint | Match the topside |
| Heater Active | Matches the topside |
| Pump 1 low and high, Pump 2, circulation | Match the topside |
| Filter Change Days, Water Change Days, UV Lamp Days | Match the topside, except above 255 days. See [Known limits](#known-limits) |
| Light Button (transmit) | Turns the light on, steps through the colours and reaches the presets. The topside stayed normal |
| Clock, filter cycles | Not available. spa2mqtt cannot set either on this board family |

The Light button was the only command reported. The other buttons and *Temperature Set
Control* use the same codes as on the J235, where they work through the MQTT bridge. Test
them one at a time with someone at the topside.

The [J235 guide](jacuzzi-j235.md#what-is-supported) lists every entity and what it does.

## The owner's hardware

| Item | Reported value |
|---|---|
| Tub | Jacuzzi J-245, 2021, 60 Hz (North America) |
| Control board | Jacuzzi Products Co. PN 24168_C, sticker 6600-268, "J-100/J200/SD680 60Hz V2.06" |
| Connection | Panel socket J15. J13, J14 and J15 are labelled MAIN PANEL |
| ESP32 | Waveshare ESP32-S3-RS485-CAN, with an isolated RS485 transceiver |
| Power | The 12 V on panel socket J15 |
| Software | spa2mqtt ESPHome component v2.3.1, ESPHome 2026.11, Home Assistant 2026.11, Wi-Fi |

Read your own board's label before you start. If it matches, this guide should apply. If it
names a different board, post it in a
[discussion](https://github.com/srleach/spa2mqtt/discussions) first.

## Wiring

Read [Safety](../safety.md) and [Hardware and wiring](../esphome/hardware.md) first.
Isolate the spa at its breaker before you open the equipment bay.

1. Find the panel sockets J13, J14 and J15 on the control board. The topside panel uses
   one of them. Use a free one: the owner used J15.
2. Connect the socket's A and B to the Waveshare board's RS485 A and B, and its 0 V to the
   board's ground. If no status frames arrive, swap A and B: a swap does no damage.
3. Leave the board's 120 Ω termination jumpers off.
4. Power. The owner powers the ESP32 from the socket's 12 V, and the topside works
   normally. That is one board on one tub. The current rating of that 12 V is not known.
   If you use it, check that your board accepts 12 V and add a fuse in the 12 V line.
   Otherwise, power the ESP32 from its own supply.

## Device file

This follows [Build and flash](../esphome/install.md), with the owner's pins. Put
`wifi_ssid`, `wifi_password` and `spa_api_key` in `secrets.yaml`.

```yaml
esphome:
  name: hot-tub
  friendly_name: Jacuzzi J-245

esp32:
  variant: esp32s3
  framework:
    type: arduino

wifi:
  ssid: !secret wifi_ssid
  password: !secret wifi_password

logger:
  baud_rate: 0          # keep the UART free; logs go over the API

api:
  encryption:
    key: !secret spa_api_key

ota:
  - platform: esphome

external_components:
  # Pin a release. The owner tested v2.3.1. Use the same tag for the package below.
  - source: github://srleach/spa2mqtt@v2.3.1
    components: [spa_bus]

packages:
  spa_entities: github://srleach/spa2mqtt/esphome/packages/jacuzzi_j235.yaml@v2.3.1

uart:
  - id: spa_uart
    tx_pin: GPIO17
    rx_pin: GPIO18
    baud_rate: 115200
    rx_buffer_size: 512

spa_bus:
  id: spa
  uart_id: spa_uart
  definition: jacuzzi_j235
  flow_control_pin: GPIO21  # the transceiver's DE/RE
  transmit: false           # receive-only first; see "Enable transmit"
  heartbeat: 60s
  bus_state:
    name: Bus State
```

Check the pins against the schematic of your board revision. Flash over USB the first
time, then over the air. See [Build and flash](../esphome/install.md#6-first-flash-over-usb).

## Verify, receive-only first

1. In the ESPHome logs, status frames arrive about three times a second, and **Bus State**
   shows `listening`.
2. In Home Assistant, the device *Jacuzzi J-245* appears under **ESPHome**. The controls
   show but do nothing while transmit is off.
3. Compare each value with the topside, as in the
   [J235 checks](jacuzzi-j235.md#verify-receive-only-first).

## Enable transmit

Set `transmit: true` in the `spa_bus:` block and install the firmware. Nothing is sent
until you press a button. On the first command, **Bus State** shows `claiming`,
`requested`, then `ready (0x..)`. Start with the **Light Button**, which the owner
confirmed, then follow the [J235 test order](jacuzzi-j235.md#enable-transmit). Have
someone at the topside for the first commands.

## Known limits

The [J235 limits](jacuzzi-j235.md#known-limits) apply. Two matter most here:

- **Countdowns above 255 days wrap.** The owner set the UV countdown to 365 days and the
  sensor read 109 (365 − 256). Tracked in
  [#43](https://github.com/srleach/spa2mqtt/issues/43). On a Sundance 680 with the same
  board, the main screen carries only the low byte too, and the full value shows only on
  the UV menu screen. FC and H2O stop at 180 days there, so only UV is affected.
- **No clock or filter-cycle control.** Set the time and the filter cycles at the topside.
  The owner would like to run longer filter cycles in winter (it gets down to −25 °F) than
  in summer. Tracked in [#47](https://github.com/srleach/spa2mqtt/issues/47). A Sundance
  680 on the same board part number sets both by stepping through the topside menu, but
  that has not been captured on a Jacuzzi yet. The
  [capture steps](../protocol.md#6a-setting-values-clock-and-filter-cycles) say what
  would help. The *Filter Cycle Active* diagnostic (disabled by default) shows when a
  scheduled cycle runs.

## Ideas from the owner's setup

The owner built more on top of the entities in Home Assistant:

- **Maintenance reminders.** Their own timers for the UV bulb, the filter and the water
  change, which also get around the 255-day wrap.
- **Pump run-time counters.** Lifetime hours for each pump and speed, from the pump
  sensors. Hard water wore out their pump seals in four years, and run hours show how a
  pump ages. Home Assistant's
  [History stats](https://www.home-assistant.io/integrations/history_stats/) integration
  can count the hours a sensor was on.
- **Power monitoring.** A current clamp on the tub's circuit in the electrical panel logs
  the power the tub draws. Set against the heater and pump states, it can show what each
  costs to run.

Share what you build in a [discussion](https://github.com/srleach/spa2mqtt/discussions).
