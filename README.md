# CloudHawk Mower for Home Assistant

Local Bluetooth control of Yard Force robotic mowers that use the **CloudHawk** app (Sumec),
with no cloud and no PIN. Tested on a **Yard Force MB 400**. It talks to the mower over Bluetooth
LE through Home Assistant's own Bluetooth adapters, including **ESPHome Bluetooth proxies**.

Protocol notes: [PROTOCOL.md](PROTOCOL.md). Design notes: [INTEGRATION_BRIEF.md](INTEGRATION_BRIEF.md).

**Status:** early. The protocol has been mapped and tested on a real MB 400, and the integration
passes its tests against a simulated mower, but it hasn't yet been run on a real Home Assistant
install. Reports are welcome in [issues](https://github.com/jondye/cloudhawk/issues).

This is an unofficial project. It isn't affiliated with or endorsed by Yard Force or Sumec.

## What you get

| Entity | What it does |
|---|---|
| Lawn mower | Start, pause and dock; shows mowing / returning / docked / paused / error |
| Switch: Pause mowing time | On = the mower stays in the dock and ignores its schedule |
| Button: Dock and stay | Pause mowing time on, then go home. A plain *dock* during a schedule window only lasts a few minutes before the mower goes out again |
| Button: Resume schedule | Pause mowing time off. If a schedule window is open, it leaves within seconds |
| Button: Edge cut | One edge run. Only accepted from the dock, inside a schedule window, with ≥ 50 % battery |
| Button: Spiral cut | Arms spiral mowing; it starts when the mower next hits a lift, bump or boundary trigger |
| Button: Sync clock | Writes HA's local time to the mower. This also happens automatically when it is more than 2 min out, e.g. after a DST change |
| Sensors | Battery %, battery voltage, status, activity (edge cutting / mowing / returning / docked / idle), error, total mowing time, schedule, mower clock, firmware |
| Binary sensors | Charging; connected (whether the Bluetooth link is up right now) |

Automatic behaviour:

- **Reconnects** whenever the mower is heard again. Entities stay available for 5 minutes after the
  last message, so a mower mowing out of range does not flap to "unavailable".
- **Re-applies Pause mowing time after a power cycle** (the mower forgets it) if you turned it on
  from HA. If you turn it off in the CloudHawk app, HA adopts that.
- **Watches the schedule**: if the mower's schedule changes, you get a notification and a
  `cloudhawk_schedule_changed` event with the old and new schedule. The MB 400 sometimes resets
  its schedule to "now → 3 h later" by itself.

Results of edge and spiral cuts are also fired as `cloudhawk_command_result` events.

## Requirements

- A Bluetooth adapter or **ESPHome Bluetooth proxy** within range of the mower and its dock.
  The link drops beyond roughly −90 dBm. The proxy needs `bluetooth_proxy: active: true`, and must
  be added to HA under Settings → Devices & services → ESPHome.
- Close the CloudHawk app while HA is connected: the mower accepts one connection at a time. The
  same goes for the test scripts in `tools/`.

## Installing

### Manually

1. Download this repository (Code → Download ZIP, or `git clone https://github.com/jondye/cloudhawk.git`).
2. Copy the `custom_components/cloudhawk` folder into your Home Assistant `config/custom_components/`
   folder, e.g. with the Samba share or File editor add-on. The result should be
   `config/custom_components/cloudhawk/manifest.json`.
3. Restart Home Assistant.
4. The mower should appear under Settings → Devices & services as **Discovered**. If not, use
   **Add integration → CloudHawk Mower**.

### With HACS

In HACS: ⋮ → Custom repositories → add `https://github.com/jondye/cloudhawk` as type
**Integration**, then install *CloudHawk Mower* and restart Home Assistant. It isn't in the default
HACS store.

## Troubleshooting

Turn on debug logging to see every frame sent and received:

```yaml
logger:
  logs:
    custom_components.cloudhawk: debug
```

## Development

| Path | What |
|---|---|
| `custom_components/cloudhawk/` | the integration (`mower.py` = BLE client, `coordinator.py` = HA glue) |
| `tests/` | pytest tests with a fake MB 400 built from real captures |
| `tools/` | field-test scripts used to map the protocol (`probe.py`, `control.py`, `session.py`, `esp_proxy.py`) |
| `esphome/mower-proxy.yaml` | ESPHome config for an ESP32 Bluetooth proxy (put your own API key in) |

The raw captures from the real mower that PROTOCOL.md cites (`logs/…`) aren't published: they
contain the mower's address, serial number and PIN, and neighbours' Bluetooth devices. The
same goes for the decompiled CloudHawk app (`decompiled/…`), which is Sumec's code.

### Running the tests

Home Assistant does not run on Windows, so the tests run in WSL (or any Linux) with Python 3.14,
the version the latest Home Assistant needs.

One-time setup in WSL:

```bash
python3 -m pip install --user uv
~/.local/bin/uv python install 3.14
~/.local/bin/uv venv --python 3.14 ~/.cloudhawk-ha
VIRTUAL_ENV=~/.cloudhawk-ha ~/.local/bin/uv pip install pytest-homeassistant-custom-component aiousbwatcher pyserial serialx
```

Then, from your clone of the repository:

```bash
bash scripts/test.sh
```

`tools/cloudhawk_protocol.py` and `custom_components/cloudhawk/protocol.py` must stay identical;
a test checks this.

## License

[MIT](LICENSE).
