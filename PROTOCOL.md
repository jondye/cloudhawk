# CloudHawk / Yard Force MB 400 — BLE protocol notes

Source: CloudHawk Android app `com.cloudhawk` v2.1.7 (versionCode 75), decompiled with jadx 1.5.6
into `decompiled/`. Paths below are relative to `decompiled/sources/com/cloudhawk/`.

Status: derived from the app code, then **verified on a real MB 400** (2026-10-21 to 10-25) for
framing, status, battery, schedule, start, stop, home and Pause Mowing Time. Later sections record
the real captures and correct some early assumptions. See [INTEGRATION_BRIEF.md](INTEGRATION_BRIEF.md)
for the summary used to build the Home Assistant integration.

## GATT layout

The app supports two service variants (`lawnmower_ble_wifi_manager/LawnMowerBLEHandler.java:65-70`):

| Variant ("bluetoothType") | Service | Write char | Notify char | Write type |
|---|---|---|---|---|
| 0 | `0000ff12-0000-1000-8000-00805f9b34fb` | `ff01` | `ff02` | without response |
| 1 ("SUMIC") | `0000abf0-0000-1000-8000-00805f9b34fb` | `abf4` | `abf3` | with response |

On connect the app requests MTU 500, high connection priority, then enables notifications on the
notify characteristic. Scanning filters on both service UUIDs.

## Frame format

```
55 AA  LEN  C1  CMD  [payload...]  CHK
```

- `55 AA` — fixed header.
- `LEN` — number of bytes from `C1` up to (not including) `CHK`.
- `C1` — `0x80` for variant 0 requests. Variant 1 uses `0x00` and inserts a 6-byte MAC
  (all zero from the app) after `CMD`, so `LEN = 8 + payload`.
- `CHK` — sum of every preceding byte (including `55 AA`) modulo 256
  (`TypeConverters.makeChecksum`, `TypeConverters.java:51`).
- Total frame size = `LEN + 4`. A single notification may contain several frames back to back;
  the app splits on `55 AA` + length (`util/ByteUtil.spiltCmd`).

Builders: `LawnMowerCommand.generateCommand` (`LawnMowerCommand.java:125-159`).

### Examples (variant 0)

| Action | Bytes |
|---|---|
| Start mowing (`05`) | `55 AA 02 80 05 86` |
| Go home / charge (`06`) | `55 AA 02 80 06 87` |
| Stop (`29`) | `55 AA 02 80 29 AA` |

## Command codes

From `LawnMowerCommand.java:15-106`.

| Code | Name |
|---|---|
| 01 | get firmware version |
| 02 | get serial number |
| 03 / 04 | get / set PIN |
| 05 | start |
| 06 | charge (return to base) |
| 07 / 08 | get / set trimming |
| 09 / 0a | get / set cutting width |
| 0b / 0c | get / set signal |
| 0d / 0e | get / set multi-area |
| 0F | reset |
| 10 | get review |
| 11 / 12 | get / set cut days |
| 15 / 16 / 17 / 18 | fault / cutting / charging / health records |
| 19 / 1a | get / set system date |
| 1b / 1c | get / set system time |
| 1d / 1e | get / set language |
| 1f | set install |
| 20 / 21 | get / set rain sensor on/off |
| 29 | stop |
| 2c | get RK info |
| 31 | get PUK |
| 32 / 33 | get / set rain delay time |
| 3b | get rain sensor status |
| 41 | set report |
| 4c / 4d | get / set low-voltage settings (4d also "get report") |
| 54 / 55 | get / set ultrasonic on/off |
| 56 / 57 | get / set ultrasonic distance |
| 70 / 71 | get / set cut time schedule |
| 79 | spiral cut |
| 7a / 7b | get / set working time |
| 7c | edge cut once |
| 7D | start once |
| e1 / e2 | set / get sunrise |
| e3 / e4 | set / get Wi-Fi config |
| e6 / e7 | get / set TLV |
| f0 f1 f3 f4 | firmware upgrade (info / content / verify / start) — **do not use** |

### Notifications from the mower

| Code | Name |
|---|---|
| 37 / 38 | PIN OK / PIN not OK |
| 81 | device display (status) |
| 82 | error code |
| 83 | battery info |
| 84 | heartbeat |
| 85 | lift |
| 86 | signal status |
| 87 | work time |
| 88 | blade working status |
| 8a | front cover status |

## Incoming frames

Decoding lives in `lawnmower_ble_wifi_manager/LawnMowerHandler.java` (`parseBytes`, ~line 387) and
the `models/LM*.java` classes. Notes:

- Replies to normal commands carry the **same C1 as the request** (`0x80` on FF12, `0x00` on ABF0);
  the command byte is frame byte 4 and the payload starts at frame byte 5.
- On ABF0, the 6 MAC bytes after CMD are stripped before decoding.
- The app does **not** verify the checksum of incoming frames.
- Multi-byte integers are big-endian.
- 2-byte "server" commands get replies whose first byte has its nibbles swapped
  (`0201` → `2001`, `0303` → `3003`); those are for the Wi-Fi/cloud path.

### Payload layouts (P = payload offset)

| CMD | Layout |
|---|---|
| 01 firmware | ASCII version string (whole payload) |
| 03 PIN | P0–P3 = four PIN digits, one per byte (`01 02 03 04` = "1234"). Set PIN (04) uses the same form |
| 07 trimming | P0 = 1 enabled |
| 09 width | P0 × 10 (unit unknown, probably mm) |
| 0b signal | P0 = signal number (shown as "S" + value) |
| 0d multi-area | 4 × [u16 distance, u8 percent] |
| 11 cut days | P0 bitmask, bit 0 = Sunday … bit 6 = Saturday |
| 18 health | P0–1 u16 total work hours, P2 minutes, P3–4 u16 charger time |
| 19 date | P0–1 u16 year, P2 month, P3 day |
| 1b time | P0 hour, P1 minute |
| 20 rain sensor | P0 = 1 enabled |
| 32 rain delay | P0 from, P1 to (units unconfirmed; the app's parser is buggy here) |
| 70 schedule | 7 days × 8 bytes, Sunday first. Each day = two periods of [startH, startM, endH, endM] (binary). Start > end means the period is unused |
| 79 spiral cut result | 01 OK, 02 PIN needed, 03 not in working mode |
| 7a / 7b mowing time | P0 = 1 enabled |
| 7c edge cut result | 02 PIN locked, 03 not in station, 04 high temperature, 05 outside working time, 06 rain, 07 low battery |
| 81 display | 1 byte status code, see below |
| 82 error | 1 byte error code, see below |
| 83 battery | P0 charging (1 = yes), P1–2 u16 voltage (unit unknown, maybe mV), P3 battery %, P4 current ÷ 10 (A), P5 voltage status (0 normal, 1 low, 2 under, 3 full, 4 overcharged) |
| 87 work time | 1 = mower is working |
| 88 blade | 1 = blade running |
| 8a front cover | 1 = cover open |
| e2 sunrise | P0 status, P1 delay min, P2 early min, P3–4 sunrise h:m, P5–6 sunset h:m |

No decoder exists in the app for: 02 serial number, 37/38 PIN OK/NOK, 3b rain sensor status,
85 lift, 86 signal notify. Their formats must come from captures.

### 0x81 status codes

| Code | Meaning |
|---|---|
| 00 | Starting to mow |
| 01 | Returning to charging station |
| 02 | Out of boundary |
| 03 | No boundary signal |
| 04 | Lifted |
| 05 | Tilted |
| 06 | Stuck (pit) |
| 07 | Low battery |
| 08 | Waiting |
| 09 | Spare time (outside schedule) |
| 0a | Close the lid to start |
| 0b | Charging |
| 0c | Cutting |
| 0d | Trapped |
| 0e | Standby / stopped |
| 0f | Operate manually on panel |
| 10 | Turned over |
| 11 / 12 | M1 / M2 brake |
| 37 | Too hot, wait |
| 38 | Instant mowing (cut until battery low) |
| 39 | Pause-mowing mode active |

### 0x82 error codes

| Code | Meaning | Code | Meaning |
|---|---|---|---|
| 00 | none | 14 | ERROR23 |
| 01 | Low voltage | 15 | ERROR24 |
| 02 | No signal | 16 | ERROR3 |
| 03 | Outside | 17 | ERROR4 |
| 04 | Stuck | 18 | Trapped |
| 05 | Tilted | 19 | ERROR20M |
| 06 | Lifted | 20 | I2C error |
| 07 | M1 brake | 28 | ERROR20R |
| 08 | M2 brake | 29 | NAV |
| 09 | Turned over | 30 | User stop |
| 10 | ERROR1 | 31 | VSLAM RGB |
| 11 | ERROR20L | 32 | Same channel |
| 12 | ERROR21 | 33 | Motor hardware |
| 13 | ERROR22 | 34 / 35 | VSLAM hardware / path fail |

## Heartbeat

- Mower sends `84`; the app answers with a bare `84` frame: `55 AA 02 80 84 05` (FF12).
- ABF0 only: the app also sends `55 AA 02 03 03 07` (no MAC) every 10 s by default. The mower answers
  with C1 `0x30`, CMD `0x03`, payload = heartbeat interval in seconds (big-endian), and the app re-arms
  its timer with that. On FF12 the app sends no heartbeat of its own.

## Connection sequence

1. Connect, request MTU 500, enable notifications (`ff02` or `abf3`).
   Service present decides the variant: FF12 → type 0, ABF0 → type 1 (starts heartbeat).
2. After 1.5 s: get PIN `55 AA 02 80 03 84`
   (`LawnMowerBLEHandler$bluetoothCentralCallback$1.java:65-92`).
3. Dashboard (`p006ui/dashboard/device_name/CHDeviceInfoFragment.java:1135-1172`), ~1 s apart:
   set date `1a`, set time `1c` (if auto-time on), then get `11` cut days, `01` firmware,
   `83` battery, `7a` working-time.

**There is no authentication.** The mower returns its PIN in plain text in the `03` reply and the
app compares the user's entry locally. Control commands work without any unlock. There is no BLE
bonding or encryption either. The mower's own keypad lock can still refuse some commands
(spiral `79` / edge cut `7c` return code 02 "PIN needed"); no BLE unlock command was found.

## Advertised names

Prefixes `SN`, `YF`, `YF ROBOT` (`api/ConstKt.java:34-36`).
- Wi-Fi+BLE (ABF0) mowers: `YF ROBOT` + last 4 characters of the serial.
- BLE-only (FF12) mowers: a name containing the serial, e.g. `SN` + serial.

## Command payloads (requests)

| Action | Payload | Example (FF12) |
|---|---|---|
| Start | none | `55 AA 02 80 05 86` |
| Stop / pause | none | `55 AA 02 80 29 AA` |
| Return home | none | `55 AA 02 80 06 87` |
| Start once (mow until battery low) | none | `55 AA 02 80 7D FE` |
| Edge cut once | none | `55 AA 02 80 7C FD` |
| Spiral cut | none | `55 AA 02 80 79 FA` |
| Working-time enable `7b` | 01 / 00 | `55 AA 03 80 7B 01 FE` |
| Schedule `71` | 56 bytes, same layout as `70` reply | every day 09:00–12:00: `55 AA 3A 80 71 [09 00 0C 00 00 00 00 00]×7 BD` |
| Cut days `12` | bitmask, bit 0 = Sunday | all days `55 AA 03 80 12 7F 13`; Mon–Fri `55 AA 03 80 12 3E D2` |
| Rain sensor `21` | 01 / 00 | |
| Rain delay `33` | u16 minutes, big-endian (likely) | 240 min `55 AA 04 80 33 00 F0 A6` |
| Width `0a` | 1–4 (×10 cm) | 20 cm `55 AA 03 80 0A 02 8E` |
| Edge trimming `08` | 01 / 00 | `55 AA 03 80 08 01 8B` |
| Set date `1a` | u16 year, month, day | 2026-10-21 `55 AA 06 80 1A 07 EA 0A 15 AF` |
| Set time `1c` | hour, minute (local, 24 h) | 14:30 `55 AA 04 80 1C 0E 1E CB` |
| Set PIN `04` | 4 bytes, one digit each | 1234 `55 AA 06 80 04 01 02 03 04 93` |

The app saves a schedule as `71`, then `12` after the `71` acknowledgement.

On ABF0, the same commands use C1 `00` plus six `00` MAC bytes, e.g. start =
`55 AA 08 00 05 00 00 00 00 00 00 0C`.

## Observed on the real MB 400 (2026-10-21)

- Advertises service `0000ff12-…` → **variant FF12** (C1 = `0x80`, write `ff01`, notify `ff02`).
- No local name seen by a Windows scan (may only be in the scan response).
- Manufacturer data parses as company `0xBBAA` + `CC DD EE FF` for address `AA:BB:CC:DD:EE:FF`:
  it is just the device's own address, and the "company ID" is its first two bytes.
- First connection attempt at rssi −98 timed out during service discovery (range limit);
  at −88 it connected fine.
- Advertised name `SN0123456789` = `SN` + serial (same as GAP device name).
- Advertises and accepts connections while docked and charging, untouched (no button press needed).
  Not yet checked: while mowing, off the dock, or overnight.
- RSSI figures above are from a laptop's internal antenna.

### GATT table (MB 400)

| Service | Characteristics | Notes |
|---|---|---|
| 1800 GAP | 2a00 name `SN0123456789` | |
| 180a Device info | 2a25 `AABBCCDDEEFF` (BLE MAC), 2a28 `V127.0.12`, 2a27 `V1.0.0`, 2a29 `WLT`, 2a28 `WLT8266BMG` | BLE module is a WLT8266 |
| **ff12** | ff02 notify, ff01 write-without-response | **the mower protocol** |
| ffe0 | ffe1 notify, ffe2 write-without-response | generic module UART, unused by the app |
| `00010203-0405-0607-0809-0a0b0c0d1912` | `…2b12` read/write | Telink module OTA — **never write** |

### Real replies (mower docked, 2026-10-21 19:36)

| Query | Reply | Decoded |
|---|---|---|
| 03 PIN | `55aa0680 03 d1 d2 d3 d4 CHK` | the PIN, one digit per byte, in plain text |
| 01 firmware | `…01 524d2056362e30315f32303231283235303930382942` | `RM V6.01_2021(250908)B` |
| 02 serial | `55aa0c80 02 30313233343536373839 9a` | ASCII serial, e.g. `0123456789` (app never decodes this) |
| 83 battery | `55aa0880 83 01 00cd 64 00 04 40` | charging, **20.5 V (unit 0.1 V)**, 100 %, 0 A, status 4 |
| 11 cut days | `55aa0380 11 7f 12` | every day |
| 70 schedule | `0e 10 11 10` × 14 | every day 14:16–17:16 — **confirmed against the app**. Both slots hold the same period when only one is used |
| 7a working time | `00` | disabled |
| 19 date / 1b time | `07ea 0a 15` / `13 24` | 2026-10-21 19:36 (clock correct) |
| 20 rain sensor | `01` | on |
| 32 rain delay | `00 00` | 0 |
| 3b rain sensor status | — | **no reply** |
| 09 width | `01` | 1 (app shows ×10) |
| 07 trimming | `01` | on |
| 18 health | `00b0 2c 0090` | 176 h 44 min work, charger time 144 |

### Unsolicited messages

- `81` status pushed every ~30 s (`0b` = charging while docked).
- `83` battery pushed every ~30 s, also once right after notifications were enabled.
- `84` heartbeat every ~60 s with payload `04 01 00` (meaning unknown; the app ignores it).
  Echoing `55 AA 02 80 84 05` kept the link up.

So a client can mostly just listen; polling is optional.

## Open questions

Answered since: start/stop/home work over BLE; scheduled cuts report `00`; Pause Mowing Time
keeps the mower docked; heartbeat byte 2 is not an off-dock flag.

Answered on 2026-11-01: edge cut outside a window replies `05`; spiral while mowing replies `03`
(armed); BLE start overrides pause; sunrise `e2` gets no reply.

Still open:

- Edge cut **inside** a schedule window (expected to start an edge run).
- Schedule reset trigger. Ruled out: a power cycle (2026-11-01). Untested: a clock write (the clock
  was already right). The app has no silent writer, so the cause is the firmware or a cloud
  "Generate". See "Schedule reset".
- Battery status byte: always 4 (app: "overcharged"), whether docked or mowing. Current always 0.
- Heartbeat byte 1 (0 only while lifted), byte 2 (meaning unknown), full set of activity values.
- `82` error frames: none seen yet, not even when lifted. Low battery, rain and no-signal codes are
  untested.

## Control test (MB 400, 2026-10-25, log `logs/control-20261025-092840.jsonl`)

| Sent | Mower response |
|---|---|
| `55 AA 02 80 05 86` start (docked) | no ack frame; status `38` ("mowing once until battery low") ~5 s later; heartbeat `06 01 00` (edge cutting, still at dock) |
| `55 AA 02 80 29 AA` stop | immediate ack `55 AA 02 80 29 AA` (echo, empty payload), then status `0e` standby |
| `55 AA 02 80 05 86` start (from standby) | link dropped 4 s later (mower moving away?) — result not captured |

Second session (`logs/control-20261025-093307.jsonl`), mower already out on the lawn:

| Sent | Mower response |
|---|---|
| start (from standby, away from dock) | status `38` within 0.2 s; resumed mowing the middle (heartbeat `01 01 00`, activity "mowing") |
| stop | ack echo + status `0e` standby within 0.2 s |
| start | status `38` within 0.2 s; link lost ~20 s later as it drove away |

- **Start from standby resumes mowing** (normal pattern, not edge).
- Heartbeat byte 2 read `00` here although the mower was off the dock, so the "off dock" theory
  for byte 2 is doubtful.
- On reconnect at the edge of range, Windows sometimes completes the connection with an
  **incomplete service list** (no FF12). Clients must treat that as a failed attempt and retry.

Third session (`logs/control-20261025-093745.jsonl`):

| Event | Mower response |
|---|---|
| Emergency stop pressed on the mower, lifted, turned over | `0e` → `04` lifted → `05` tilted → `02` → `0e` standby |
| BLE start (×2) after the emergency stop | `0f` "operate manually on panel" within 0.1 s, back to `0e` ~3 s later — **refused** |
| Start pressed on the panel | `38` |
| BLE home (`06`) after reconnecting | no ack frame; status `01` returning at the next 30 s report; docked → `0b` charging, heartbeat `04 01 00` |

- **Return home works over BLE.** Unlike stop, `06` (and `05`) are not echoed; the status
  report is the only confirmation.
- **After the emergency stop, BLE start is refused with status `0f`** until start is pressed on
  the panel. The integration should surface `0f` as "needs manual start".
- Heartbeat byte 2 was 1 for idle/mowing/returning off the dock and 0 when docked, but it also
  read 0 shortly after leaving the dock, so it may lag.

### Command summary (MB 400, confirmed)

| Command | Works | Confirmation |
|---|---|---|
| start `05` | yes, from dock or standby; refused after emergency stop (`0f`) | status `38` |
| stop `29` | yes | echo frame + status `0e` |
| home `06` | yes | status `01`, then `0b` when docked |

- **BLE start works without any PIN or unlock.**
- A BLE start reports `38` rather than `00` (panel start) — the firmware treats it as "mow once".
- Stop is acknowledged by echoing the command frame.

## Scheduled cut, home and pause (MB 400, 2026-10-25, log `logs/control-20261025-101732.jsonl`)

Local (PC) time; the mower clock was 1 h ahead.

| Time | Event |
|---|---|
| 10:18:02 | scheduled cut running: status **`00`**, heartbeat `01 01 00` |
| 10:18:30 | home `06` → `01` returning immediately |
| 10:21:14 | docked, `0b` |
| 10:24:44–10:29:43 | **left again by itself** somewhere in this gap (edge cut first, heartbeat `06`, then `00`) — 3.5–8.5 min after docking |
| 10:31:08 | home again; docked at 10:34:28 |
| 10:34:35 | Pause Mowing Time on (`7b 01`): acked with `55 AA 02 80 7B FC`; status stays `0b` (no `39`) |
| 10:34:35–10:50:21 | **stayed docked ~16 min** inside the schedule window |
| 10:50:21 | Pause off (`7b 00`) → status `00` at 10:50:26, **left within 6 s** |

Conclusions:

- **Home during a schedule window is temporary**: the mower recharges briefly and resumes the
  window on its own (the owner's long-standing complaint).
- **Pause Mowing Time holds it in the dock**; clearing it resumes the window immediately.
  A Home Assistant "dock and stay" = `7b 01` + `06`; "resume schedule" = `7b 00`.
- Scheduled and panel starts report `00`; BLE start (`05`) reports `38`.
- Heartbeat byte 2 was `0` throughout this scheduled cut, though `1` during the panel-started cut,
  so it is **not** an off-dock flag (meaning unknown; decoder now reports it raw as `byte2`).
- Two ~5 min gaps followed by bursts of queued notifications were the laptop sleeping, not mower
  behaviour. The scripts now ask Windows not to idle-sleep while they run.

## Session test (MB 400, 2026-11-01 15:15, log `logs/session-20261101-151529.jsonl`)

Run through an ESPHome Bluetooth proxy, with Pause Mowing Time left **on** from earlier.

| Step | Result |
|---|---|
| clock | mower 1–2 min behind the PC (no seconds kept) → not changed. Something (the app?) had already fixed the DST error |
| edge cut `7c` at 15:15, docked | reply **`05` outside working time** (window 10:12–13:12) — matches the app's rule |
| start `05` with **pause on** | **accepted**: `0b` → `38`, mower left. A BLE start overrides Pause Mowing Time |
| spiral `79` while mowing | reply **`03`**. App text for 03: "lift sensor, collision sensor or boundary signal is detected, the mower will enter the spiral mowing mode a few seconds later" — armed, waiting for a trigger. No status change seen |
| home `06` | `01` returning immediately, `0b` docked after 2 min 16 s |
| `7b 01` | acked `55 AA 02 80 7B FC`; `7a` reads `01` |
| power cycle | **inconclusive**: the link never dropped and status kept arriving, so the mower apparently was not switched off |
| sunrise `e2` | **no reply** (4 s timeout) — probably unsupported on this firmware |
| schedule | unchanged, 10:12–13:12, before and after |

Power-cycle retest (`logs/session-20261101-152751.jsonl`, 15:28): the mower was switched fully
off (BLE link dropped), then on; it reconnected within 1 s of being switched on.

| | Before | After the restart |
|---|---|---|
| schedule `70` | 10:12–13:12 every day | **unchanged** |
| clock `19`/`1b` | 15:27 (1 min behind the PC) | **kept** (battery-backed) |
| Pause `7a` | `01` (set at 15:20) | **`00`** — cleared by the restart (the owner changed no settings in between) |

**A power cycle does not reset the schedule or the clock, but it clears Pause Mowing Time.**

Implications for the integration:

- Pause Mowing Time stops the *schedule*, not a manual start. "Dock and stay" still works as long
  as nothing sends a start.
- Edge cut needs a schedule window; outside it, report reply `05` to the user.
- Treat spiral `03` as "armed", not as a failure.

## Modes and rules from the app code (2026-10-25 research)

- **`7a`/`7b` is "Pause Mowing Time"**, not "working time" (app: "Mower will be static in Docking
  Station if this function is activated"). `00` = normal, schedule runs. `01` = mower stays docked;
  display `39` "Pause mowing time mode". The app only shows the switch for firmware ≥ 220909.
- **Edge cut once `7c`**: only from the dock, inside a schedule window, battery ≥ 50 %, no rain,
  not too hot, not PIN-locked. Reply codes: 02 PIN, 03 not in station, 04 hot, 05 outside working
  time, 06 rain, 07 battery < 50 %. That is why it is refused during a manual cut.
- **Spiral cut `79`**: a mowing mode, not a start. Reply 01 = activated; 03 = "lift sensor,
  collision sensor or boundary signal is detected, the mower will enter the spiral mowing mode a few
  seconds later". The app checks nothing before sending.
- **Start once `7D`** ("Immediate working mode", mow until battery empty) → display `38`.
  The main Play button sends `05`, which on the MB 400 also shows `38`.
- **Display `09` "spare time"** = outside the schedule window.
- The app sends date/time (`1a`/`1c`) on every connect when auto-time is on (default), then only
  reads. It never pushes a schedule from the cloud to the mower.
- **The app never writes the schedule silently.** `71` is only sent from the manual schedule
  Save and from Automatic schedule → Generate. Generate asks the cloud for a schedule and writes
  the first recommended period into **both slots** — the same shape as the "reset" schedules.
  The manual time pickers default to the current time.
- Sunrise ("Daylight Mowing", `e1`/`e2`) may clip mowing to daylight; multi-area (`0d`/`0e`)
  sets start points only. Neither can produce "now → now + 3 h".

## Schedule reset (user-reported bug)

The owner did not change the schedule; the app also shows it changing by itself, repeatedly.

- Both observed schedules are a single 3-hour window, every day, mirrored into both slots:
  14:16–17:16 (2026-10-21) and 10:12–13:12 (2026-10-25).
- On 10-25 the mower clock read 10:13 at connect, so the window started ~1–2 minutes earlier,
  around when the mower was woken for the capture. Theory: some event (wake, button press,
  power-up, or a lost RTC/settings) makes the firmware write "now → now + 3 h".
- The mower clock was **1 hour fast** on 10-25 (mower 10:13, PC 09:14): DST ended that day and the
  mower does not adjust itself. The app pushes date/time (`1a`/`1c`) on every connect.

To test: read `70` before and after (a) pressing a button to wake the mower, (b) a start/stop,
(c) a BLE connect with no commands. A Home Assistant integration can work around the bug by
re-sending the desired schedule (`71` then `12`) and the time (`1a`/`1c`) whenever the read-back
differs.

## Mowing capture (MB 400, 2026-10-25, log `logs/probe-20261025-091413.jsonl`)

Started from the mower panel, edge cut first, lifted twice, resumed with play, mowed the middle,
sent home. The link stayed up for the whole run (PC near the dock).

### Status (`81`) sequence

| Time (s) | Status | What happened |
|---|---|---|
| 0–41 | `0b` charging | docked |
| 41 | `00` | start pressed; **`00` stays for the whole mowing run** (never `0c` "cutting") |
| 119 | `04` lifted | first lift |
| 146–160 | `05` tilted, `0e` standby, then `02`/`04` alternating | being handled while lifted (`02` "outside boundary" appears while held in the air) |
| 160–175 | `0e` standby | set down; mower waits and beeps |
| 179 | `00` | play pressed, resumed (now mowing the middle) |
| 215–220 | `04` then `00` | second lift; resumed by itself when put down |
| 247 | `01` returning | sent home |
| 363 | `0b` charging | docked |

No `82` error frames were sent, even while the mower beeped.

### Heartbeat (`84`) payload — not decoded by the app

Three bytes, sent every ~30 s while active (alongside a `83` battery push):

| Payload | When |
|---|---|
| `04 01 00` | docked, charging |
| `06 01 01` | edge cutting |
| `06 00 01` | edge cutting, lifted |
| `00 01 01` | standby after lift |
| `01 01 01` | mowing (middle) |
| `02 01 01` | returning home |

Working theory: byte 0 = activity (0 idle, 1 mowing, 2 returning, 4 docked, 6 edge cutting),
byte 1 = 0 while lifted (safety switch?). Byte 2 was 1 throughout this panel-started run, but
later captures disproved the "off the dock" reading (see "Scheduled cut, home and pause").
**This is the only place edge cutting and normal mowing differ.**

### Battery (`83`) while mowing

- Charging flag goes 1 → 0 as soon as the mower leaves the dock.
- Voltage 20.5 V docked, 20.1–20.4 V while mowing; percent stayed 100 over 5 minutes.
- Current byte stayed 0 and status byte stayed 4 throughout, so both are probably
  charge-related or unused.
- Reply formats the app never decodes: `02` serial, `37`/`38`, `3b`, `85`, `86`.
- Units: battery voltage, rain-delay layout (app's getter and setter disagree).
- Does the mower push `81`/`82`/`83` on its own, or only when asked?
