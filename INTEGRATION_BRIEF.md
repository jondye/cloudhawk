# CloudHawk mower — Home Assistant integration brief

Everything needed to start the integration, based on the confirmed findings in
[PROTOCOL.md](PROTOCOL.md). Target device: Yard Force **MB 400**, BLE address `AA:BB:CC:DD:EE:FF`,
advertised name `SN0123456789`, firmware `RM V6.01_2021(250908)B`.

## Shape

- **A custom integration (HACS), not an add-on.** It uses Home Assistant's own Bluetooth stack,
  so it works through **ESPHome Bluetooth proxies**. A proxy near the dock is very likely needed:
  links drop at about rssi −90 and the mower leaves range while mowing.
- **Discovery:** the mower advertises service `0000ff12-…`. The manifest `bluetooth` matcher can use
  that service UUID and/or `local_name: "SN*"`. Config flow: confirm the discovered device; there is
  no PIN or pairing.
- **Protocol code:** reuse `tools/cloudhawk_protocol.py` (framing, checksum, decoding) as the start of
  a small library; its unit tests (`tools/test_cloudhawk_protocol.py`) include real MB 400 frames.
  Real captures in `logs/` can serve as test fixtures.

## Connection model

- Connect with `bleak-retry-connector` (`establish_connection`), enable notify on `ff02`, write
  commands to `ff01` **without response**.
- **Stay connected while in range.** The mower pushes status (`81`) and battery (`83`) about every
  30 s and a heartbeat (`84`) about every 30–60 s, so the integration mostly listens.
- **Echo every heartbeat** with `55 AA 02 80 84 05`, as the app does.
- **Treat incomplete GATT discovery as a failed connect.** Near the edge of range Windows connected
  but reported no `ff12` service. Retry, and never fall back to the `abf0` variant once FF12 is known.
- Reconnect with backoff whenever the link drops; it drops as the mower drives away and returns.
  Mark entities unavailable only after a grace period, e.g. 5 minutes without data.
- On (re)connect: read battery `83`, pause `7a`, schedule `70`, cut days `11`, date `19`, time `1b`;
  firmware `01` and serial `02` once.

## Entities

### `lawn_mower` (supports start, pause, dock)

| HA action | Bytes | Confirmation |
|---|---|---|
| start_mowing | `55 AA 02 80 05 86` | status → `38` within ~0.2 s |
| pause | `55 AA 02 80 29 AA` | echoed frame + status `0e` |
| dock | `55 AA 02 80 06 87` | status `01`, then `0b` when docked |

Activity from status `81`:

| Status | Activity |
|---|---|
| `00` mowing (schedule/panel), `38` mowing (BLE/instant), `0c` cutting | MOWING |
| `01` returning | RETURNING |
| `0b` charging, `09` spare time, `39` paused schedule | DOCKED |
| `0e` standby, `08` waiting | PAUSED |
| `02` `03` `04` `05` `06` `07` `0a` `0d` `0f` `10` `11` `12` `37` | ERROR (with reason) |

### Other entities

| Entity | Source |
|---|---|
| sensor: battery % | `83` P3 |
| sensor: battery voltage | `83` P1–2 ÷ 10 (V) |
| binary_sensor: charging | `83` P0 |
| sensor: status (text) | `81` code → text (see PROTOCOL.md table) |
| sensor: activity detail (edge cutting / mowing / returning / docked / idle) | `84` byte 0 |
| sensor: last error | `82` (none seen yet on the MB 400) |
| switch: **Pause Mowing Time** | read `7a`, set `7b 01` / `7b 00` |
| button: **Dock and stay** | `7b 01` then `06` |
| button: **Resume schedule** | `7b 00` (leaves within seconds if a window is open) |
| button: Edge cut once | `7c` (needs: docked, inside a schedule window, ≥ 50 % battery) |
| sensor: mowing hours | `18` |
| sensor: firmware, serial | `01`, `02` (diagnostic) |
| binary_sensor: rain sensor enabled | `20` (setting) |

Edge cut and spiral reply codes should become a persistent notification or event, not a silent
failure. For example, `7c` → 05 means "outside working time".

## Behaviours to handle

1. **Home during a schedule window does not stick.** The mower redocks, then leaves again 3.5–8.5
   min later. "Dock and stay" must set Pause Mowing Time. With pause on, status still reads `0b`,
   not `39`, so show the pause state from `7a`.
2. **After the emergency stop, BLE start is refused** with status `0f` ("operate manually on
   panel"). Surface this as a clear error: a start on the mower's panel is needed.
3. **Schedule watchdog.** The schedule changes by itself to "now → now + 3 h" (both slots identical).
   Store the user's desired schedule in the integration, compare it with `70` on every connect and
   periodically, and when it differs: log an event with the old and new values, then re-write `71`
   followed by `12`, as the app does.
4. **Clock sync.** The mower does not handle DST; it was 1 h fast after the change on 2026-10-25.
   On connect, if the clock is off by more than 2 min, write `1a` (u16 year, month, day) and `1c`
   (hour, minute) in local time.
5. **Status is pushed every ~30 s.** After a command, expect confirmation either immediately (start,
   stop) or only at the next push (home). Use optimistic state with a timeout.

6. **A BLE start overrides Pause Mowing Time** (confirmed 2026-11-01). Pause only stops the
   schedule, so "Dock and stay" stays docked unless something sends a start.
7. **Edge cut outside a schedule window replies `05`**, and spiral while mowing replies `03`
   ("armed, waits for a sensor trigger"). Show both as information, not errors.
8. **Sunrise `e2` gets no reply** on this firmware; don't create sunrise entities.

9. **A power cycle clears Pause Mowing Time** (confirmed 2026-11-01). Re-check `7a` after every
   reconnect; if the user chose "Dock and stay", re-send `7b 01` when it reads `00`. Keep the
   desired pause state in the integration, not only on the mower. A power cycle does **not**
   reset the schedule or the clock.

## Not yet confirmed

- Edge cut inside a schedule window (expected to start an edge run).
- What resets the schedule. The integration's schedule watchdog should log every change it sees,
  with a timestamp, to catch the trigger.
- `82` error frames and the codes for low battery, rain and no boundary signal.
- Heartbeat bytes 1 and 2; the battery status byte (always 4); battery current (always 0).
