# CloudHawk mower → Home Assistant: project notes

Read this first. It is the handoff from the sessions that did the work (October–November 2026).
Details live in [PROTOCOL.md](PROTOCOL.md) (everything learned about the mower),
[INTEGRATION_BRIEF.md](INTEGRATION_BRIEF.md) (design) and [README.md](README.md) (install and use).

## Goal

Control a **Yard Force MB 400** robotic mower (CloudHawk app by Sumec) from Home Assistant, locally
over Bluetooth LE: no cloud, no app. The owner also wants to work around two annoyances:

1. **The schedule resets itself** to a single 3-hour window ("now → now + 3 h", same in both daily
   slots). It has happened repeatedly without anyone changing it.
2. **"Home" during a schedule window doesn't stick**: the mower redocks, then leaves again 3.5–8.5 min
   later.

## Where it stands (paused for winter, 2026-11-28)

| Area | State |
|---|---|
| Protocol | **Mapped and confirmed on the real mower.** Framing, status, battery, schedule, start, stop, home, Pause Mowing Time, edge/spiral replies, clock, heartbeat |
| Integration (`custom_components/cloudhawk/`) | **Written; 25 tests pass** (in WSL, against a fake mower built from real captures). **Never installed on the real Home Assistant yet** |
| ESPHome Bluetooth proxy (`esphome/mower-proxy.yaml`) | **Built and flashed** on the owner's ESP32 board; the field tools ran through it on 2026-11-01. Placement and permanent power still to decide |
| Schedule-reset cause | Unknown. Ruled out: a power cycle, and the CloudHawk app (it has no silent writer). Untested: a clock write. The integration's schedule watch is meant to catch it |

### Next steps (spring)

1. Install the integration on the real Home Assistant (see README), with the ESPHome proxy added to HA.
   Check discovery, entities, start / pause / dock, Dock and stay, and reconnection while mowing.
2. Leave it running and watch for a `cloudhawk_schedule_changed` event; note what happened just before.
3. Try **Edge cut** inside a schedule window. It has only been seen refused (`05`, outside the window).
4. Decide where the ESP32 lives and how it's powered (see Hardware below).
5. Optionally tag a release for HACS (see Publishing below; the repo is already public).

### Open protocol questions

- `82` error frames: none seen, not even when lifted. Low-battery, rain and no-signal codes untested.
- Heartbeat (`84`) byte 1 is 0 only while lifted; byte 2's meaning is unknown.
- The battery status byte is always 4 (the app calls it "overcharged"); the current byte is always 0.
- Does the mower keep advertising while mowing, when stopped away from the dock, and overnight?
  It does advertise while docked, charging and untouched.

## Key facts (confirmed on the MB 400)

- BLE service `0000ff12-…`: notify `ff02`, write `ff01` (without response). The other variant in the
  app (`abf0`) is for Wi-Fi models.
- Frames are `55 AA LEN 80 CMD payload CHK`, where CHK is the sum of all previous bytes mod 256.
- **No pairing, no encryption, no PIN check.** The mower even sends its PIN in plain text.
- Status (`81`) and battery (`83`) are pushed about every 30 s. The heartbeat (`84`) must be echoed
  (`55 AA 02 80 84 05`).
- Start `05` reports status `38`; a scheduled or panel start reports `00`. Start is refused with
  `0f` after the emergency stop until start is pressed on the panel.
- **Pause Mowing Time** (`7a` read, `7b` write) keeps it docked during a schedule window. A BLE
  start overrides it. **A power cycle clears it**, but keeps the schedule and the clock.
- The mower doesn't handle DST; the app (and the integration) set the clock with `1a`/`1c`.
- Near the edge of range, a connection can succeed but come back without the `ff12` service.
  Treat that as a failed connect and retry.
- The module also has a Telink OTA service (`00010203-…1912`). **Never write to it.**

## Hardware decisions so far (from the ESPHome session)

- **Board:** ESP32 dev board with an ESP32-WROOM-32U module (external antenna). ESPHome `board: esp32dev`.
  Choose plain *ESP32*, not C3, when creating it in the ESPHome builder.
- **Proxy config:** `bluetooth_proxy: active: true` (needed for GATT connections), active scanning
  320 ms / 300 ms, plus a `ble_rssi` "Mower signal" sensor to help choose a mounting spot.
- **Shelly BLE proxies can't help:** Shelly's "active" mode is active *scanning* only; they can't make
  GATT connections, so they can't send commands or read status.
- **Placement:** recommended at the dock or in the garden room, antenna high and pointing at the lawn,
  at most 8–10 m from the mower. Mounting inside the mower was considered and rejected: battery drain
  off the dock, opening a sealed unit, Wi-Fi roaming between two access points, and locking out the app.
  If it were ever done, ESPHome's `enable_btm` / `enable_rrm` or the `wifi.roam` action would handle
  roaming.
- **Power:** a 5 V USB supply is simplest. Otherwise use the dock's DC supply or 12/24 V through a
  buck converter to the 5 V pin (4.5–5.5 V; the board regulator is likely an AMS1117, so don't feed it
  more than about 6 V). Don't connect USB and external 5 V at once. Battery/solar doesn't suit an
  always-on proxy, which needs about 2.5–3.5 Ah/day. Power banks may switch off at the board's low draw.
- **One client at a time:** the proxy sends advertisements to one API client. When the laptop tools
  connect through it, Home Assistant loses them until the ESPHome integration is reloaded.
- **Owner's open hardware notes (from TODO.txt):** ESP32 in the mower vs at the base; whether to use
  `enable_btm` / `enable_rrm` (more useful if it's mounted in the mower).

## Repository layout

| Path | What |
|---|---|
| `custom_components/cloudhawk/` | The integration. `mower.py` = BLE client (no HA imports), `coordinator.py` = HA glue (polling, reconnect, pause re-apply, clock sync, schedule watch), `protocol.py` = framing and decoding |
| `tests/` | pytest suite; `fake_mower.py` replays real MB 400 replies |
| `tools/` | Field-test scripts used to map the protocol: `probe.py` (read-only), `control.py` (interactive), `session.py` (batched test, `--only power` etc.), `esp_proxy.py` (`--proxy HOST --proxy-key KEY` to use the ESP32 as the radio) |
| `esphome/mower-proxy.yaml` | ESPHome config for the proxy (the API key is a placeholder) |
| `scripts/test.sh` | Runs the tests in WSL |

`tools/cloudhawk_protocol.py` and `custom_components/cloudhawk/protocol.py` must stay identical (a test
checks this). The tools can't import the integration's copy without pulling in Home Assistant.

## Not in the git repository (private zip only)

- `logs/`: raw captures from the real mower. They contain its real address, serial and PIN, and
  nearby neighbours' Bluetooth devices. PROTOCOL.md cites them by file name.
- `apk/` and `decompiled/`: the CloudHawk APK (v2.1.7) and its jadx output. This is Sumec's code;
  never publish it. PROTOCOL.md cites paths inside `decompiled/sources/com/cloudhawk/`.
- `_private/`: exported transcripts of the two original Claude sessions (`transcripts/`: the main
  protocol + integration session, and the forked ESPHome proxy session) and the earlier Claude memory
  note. Look there for the full reasoning behind any decision.
- The repo uses placeholders: address `AA:BB:CC:DD:EE:FF`, name `SN0123456789`. The owner's real
  values are in the logs. The ESPHome API key and Wi-Fi details live in the owner's ESPHome builder,
  not here.

## Development environment

- **Windows `.venv`** (Python 3.13) for the field tools: `python -m venv .venv` then
  `.venv\Scripts\pip install -r tools\requirements.txt` (bleak 3.0.2, bleak-esphome 4.1.0).
- **WSL (Ubuntu) `~/.cloudhawk-ha`** for the integration tests, because Home Assistant doesn't run on
  Windows. Setup is in README → Running the tests; run them with `bash scripts/test.sh`.
- jadx 1.5.6, adb (platform-tools) and a Java runtime were installed with winget to decompile the app.

## Working with the owner

- Field tests happen outdoors, often in the cold, on a laptop with limited battery. Keep them short
  and batched, and get as much as possible from code reading or a simulation first.
- The mower allows one BLE connection: close the CloudHawk app, and don't run the tools while Home
  Assistant is connected.
- Explain hardware and behaviour plainly; the owner checks claims against what the mower actually does.

## Publishing

1. ~~Create a public GitHub repo and push.~~ Done (2026-11-28): public at
   https://github.com/jondye/cloudhawk, MIT licensed. Only the anonymised files are tracked.
2. ~~Fill in `documentation`, `issue_tracker` and `codeowners` in `manifest.json`.~~ Done. Bump
   `version` with each release.
3. Tag a release (e.g. `v0.1.0`). HACS installs from releases or the default branch.
4. Users add it in HACS as a custom repository (type Integration). Listing it in the default HACS
   store needs extra steps (brand icon, the HACS and hassfest GitHub Actions passing); check HACS's
   current docs at that point.
