# CAN Bus (KCD) for Home Assistant

Read vehicle data from **SocketCAN** interfaces (e.g. USB2CAN adapters) and
turn it into Home Assistant entities, described by **KCD** files (Kayak CAN
definition). Everything is configured in the UI: pick a message and its
signals, define buttons or assemble a GPS position.

- No compiled dependencies: raw CAN sockets of the Python standard library,
  kernel receive filters for exactly the identifiers in use.
- KCD bit numbering compatible with node-can (`socketcan` on npm), so existing
  KCD files keep working (verified against node-can's C implementation).
- Values are throttled (CAN repeats messages many times per second), buttons
  fire once per press, entities become unavailable when the interface is down.

> Status: early release, tested in a Ford Transit (HS-CAN and MS-CAN).

## Installation

### Marketplace

1. Settings → Marketplace → Add from link → `https://github.com/schroeder-robert/ha-kcd-can` → Add.
2. Install **CAN Bus (KCD)** and restart Home Assistant.

### Manual

Copy `custom_components/kcd_can` into `config/custom_components` and restart.

## Setup

1. Bring the CAN interfaces up on the host, e.g. with systemd-networkd
   (`/etc/systemd/network/80-can0.network`):

   ```ini
   [Match]
   Name=can0

   [CAN]
   BitRate=500K
   ListenOnly=yes
   ```

   `ListenOnly` makes sure the adapter never interferes with the vehicle bus;
   this integration only reads.
   Add `RestartSec=100ms` to the `[CAN]` section to recover automatically from
   bus-off. systemd-networkd also configures a replugged adapter again.
   USB adapters are numbered in the order they appear; give them stable names
   with a `.link` file per USB port, e.g. `/etc/systemd/network/10-hscan.link`:

   ```ini
   [Match]
   Path=platform-xhci-hcd.1-usb-0:1.1.1:1.0

   [Link]
   Name=hscan
   ```

   (`udevadm info /sys/class/net/can0 | grep ID_PATH=` shows the path.)
2. Home Assistant Container needs `network_mode: host` to see `can0`/`can1`.
3. Copy the KCD files to `config/can/`.
4. *Settings → Devices & services → Add integration → CAN Bus (KCD)*: choose
   interface, KCD file and a name (e.g. *HS-CAN*). Add one entry per interface.

## What you can add (per interface)

| Type | Result |
|---|---|
| **Message** | A device for one message with one entity per selected signal: 1 bit → binary sensor, signals with a `LabelSet` → text sensor, otherwise a number with the KCD unit (mph, ft, °C, V, … get the right device class, so Home Assistant converts units). Minimum update interval per device. |
| **Buttons** | An event entity: `value=name` list (prefilled from the `LabelSet`), optional condition on another signal of the message (e.g. `Action = 16` = pressed). One event per press, also when the button is held. Optional *long press* time: a short press then fires `next` on release, holding fires `next_long` as soon as the time is reached. |
| **Rotary knob** | An event entity for knobs that send relative movement: `increase` / `decrease` with the attributes `steps` (detents in this frame) and `total`. Two encodings: *offset from a rest value* (value − rest = movement, Ford front panel volume knob: `Media_Front_Panel.Direction`, rest 30, prefilled) or *running counter* (difference to the last frame, wraps at the end of the signal range). Every frame counts, no throttling. |
| **GPS** | A device tracker (map) plus speed, altitude, heading and satellites. Coordinates from degrees + minutes + minute fraction + hemisphere; a fault flag hides invalid positions. Prefilled for Ford KCD files. |

Everything can be changed or removed later on the integration page.

### Rotary knob → volume

```yaml
alias: Volume knob
mode: queued
max: 30
triggers:
  - trigger: state
    entity_id: event.media_front_panel_direction
    not_from: unavailable
    not_to: unavailable
actions:
  - repeat:
      count: "{{ trigger.to_state.attributes.steps }}"
      sequence:
        - action: >-
            media_player.volume_{{ 'up' if trigger.to_state.attributes.event_type == 'increase' else 'down' }}
          target:
            entity_id: media_player.speakers
```

### Short and long press

Set *Long press after* (e.g. 0.8 s) on a buttons entry. Every button then has
two event types: `<name>` (released before that time) and `<name>_long`
(held, fires while you are still holding). Short presses fire on release, so
they arrive a little later than without the option.

```yaml
alias: Steering wheel Next
mode: single
triggers:
  - trigger: state
    entity_id: event.media_steering_wheel
    not_from: unavailable
    not_to: unavailable
actions:
  - choose:
      - conditions: "{{ trigger.to_state.attributes.event_type == 'next' }}"
        sequence:
          - action: media_player.media_next_track
            target:
              entity_id: media_player.speakers
      - conditions: "{{ trigger.to_state.attributes.event_type == 'next_long' }}"
        sequence:
          - action: media_player.select_source
            target:
              entity_id: media_player.speakers
            data:
              source: Radio
```

## KCD tips

Put scaling into the KCD file instead of automations, e.g.

```xml
<Signal name="Engine_RPM" offset="0" length="16" endianess="big">
  <Value slope="0.25" unit="rpm"/>
</Signal>
<Signal name="Button" offset="0" length="8" endianess="big">
  <LabelSet>
    <Label value="48" name="Command"/>
    <Label value="97" name="Previous"/>
  </LabelSet>
</Signal>
```

**Writing a new KCD:** enable *Record all identifiers* in the options and
download the diagnostics: it lists every identifier on the bus with its count
and last data bytes.

## Development

```bash
pip install pytest pytest-asyncio
pytest
```
