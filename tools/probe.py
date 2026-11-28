"""Read-only probe for a CloudHawk / Yard Force mower over BLE.

Finds the mower, prints its GATT services, sends GET queries only, and decodes
what comes back. Every byte sent and received is written to logs/ as JSON lines.

It never sends start/stop/home or any setting. The only writes are:
  - the GET queries listed in QUERIES
  - echoing the mower's 0x84 heartbeat (the app does this)
  - the ABF0 keepalive 55 AA 02 03 03 07 (the app does this on ABF0 mowers)

Usage:
  python probe.py                     # scan, pick the mower, probe for 60 s
  python probe.py --scan-only         # just list nearby devices
  python probe.py --address AA:BB:..  # connect to a specific device
  python probe.py --listen 300        # listen longer (e.g. while the mower runs)

While listening, type a note and press Enter to timestamp it in the log.
If the link drops (mower out of range) it keeps reconnecting until --listen ends.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import console
from esp_proxy import add_proxy_args, run_with_proxy
import bleak
from bleak import BleakClient  # type hints only; call bleak.BleakClient so --proxy can swap it
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from cloudhawk_protocol import (
    ABF0_SERVICE,
    FF12_SERVICE,
    NAME_PREFIXES,
    Cmd,
    Variant,
    build_abf0_keepalive,
    build_frame,
    parse_frame,
    split_frames,
)

QUERIES = [
    Cmd.GET_PIN,
    Cmd.GET_FIRMWARE,
    Cmd.GET_SN,
    Cmd.GET_BATTERY,
    Cmd.GET_CUT_DAYS,
    Cmd.GET_SCHEDULE,
    Cmd.GET_WORKING_TIME,
    Cmd.GET_DATE,
    Cmd.GET_TIME,
    Cmd.GET_RAIN_ON_OFF,
    Cmd.GET_RAIN_DELAY,
    Cmd.GET_RAIN_SENSOR,
    Cmd.GET_WIDTH,
    Cmd.GET_TRIMMING,
    Cmd.GET_HEALTH,
]

# Safety net: nothing outside this set can be written to the mower.
ALLOWED_CMDS = frozenset(QUERIES) | {Cmd.NOTIFY_HEARTBEAT}


def is_candidate(device: BLEDevice, adv: AdvertisementData) -> bool:
    name = adv.local_name or device.name or ""
    uuids = {u.lower() for u in adv.service_uuids}
    return name.upper().startswith(NAME_PREFIXES) or bool(uuids & {FF12_SERVICE, ABF0_SERVICE})


class Probe:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.client: BleakClient | None = None
        self.variant: Variant | None = None
        self.rx_buffer = b""
        self.keepalive_interval = 10.0
        self.write_lock = asyncio.Lock()
        logs = Path(__file__).resolve().parent.parent / "logs"
        logs.mkdir(exist_ok=True)
        self.log_path = logs / f"probe-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
        self.log_file = self.log_path.open("w", encoding="utf-8")

    def log(self, kind: str, **data) -> None:
        record = {"t": round(time.time(), 3), "kind": kind, **data}
        self.log_file.write(json.dumps(record) + "\n")
        self.log_file.flush()

    # ---- scanning -------------------------------------------------------

    async def find_device(self) -> BLEDevice | None:
        print(f"Scanning for {self.args.scan_time:.0f} s ...")
        found = await bleak.BleakScanner.discover(timeout=self.args.scan_time, return_adv=True)
        rows = sorted(found.values(), key=lambda da: da[1].rssi, reverse=True)
        candidates = []
        for device, adv in rows:
            cand = is_candidate(device, adv)
            self.log(
                "scan",
                address=device.address,
                name=adv.local_name or device.name,
                rssi=adv.rssi,
                service_uuids=adv.service_uuids,
                manufacturer_data={str(k): v.hex() for k, v in adv.manufacturer_data.items()},
                service_data={k: v.hex() for k, v in adv.service_data.items()},
                candidate=cand,
            )
            if cand:
                candidates.append((device, adv))
            if cand or self.args.all:
                mark = "*" if cand else " "
                print(f" {mark} {device.address}  rssi={adv.rssi:4d}  name={adv.local_name or device.name!r}")
                if adv.service_uuids:
                    print(f"      services: {', '.join(adv.service_uuids)}")
                for company, data in adv.manufacturer_data.items():
                    print(f"      manufacturer 0x{company:04x}: {data.hex(' ')}")
        print(f"{len(found)} devices seen, {len(candidates)} look like a mower (*).")

        if self.args.scan_only:
            return None
        if self.args.address:
            for device, _ in rows:
                if device.address.lower() == self.args.address.lower():
                    return device
            print(f"Address {self.args.address} not seen in scan; trying to connect anyway.")
            return await bleak.BleakScanner.find_device_by_address(self.args.address, timeout=10)
        if len(candidates) == 1:
            device, adv = candidates[0]
            if adv.rssi < -85:
                print(f"Warning: signal is weak (rssi {adv.rssi}). Connecting usually needs about -80 or better; move closer.")
            return device
        if not candidates:
            print("No mower found. Wake it (press a button on it), move closer, or run with --all.")
        else:
            print("Several candidates; rerun with --address <one of the * addresses>.")
        return None

    # ---- GATT -----------------------------------------------------------

    async def dump_services(self) -> None:
        assert self.client
        print("\nGATT services:")
        for service in self.client.services:
            print(f"  [service] {service.uuid}  {service.description}")
            chars = []
            for char in service.characteristics:
                props = ",".join(char.properties)
                line = f"    [char] {char.uuid}  handle={char.handle}  ({props})"
                value_hex = None
                if "read" in char.properties:
                    try:
                        value = await self.client.read_gatt_char(char)
                        value_hex = value.hex()
                        text = value.decode("ascii") if value.isascii() else ""
                        text = text if text.isprintable() else ""
                        line += f"  = {value.hex(' ')}" + (f"  '{text}'" if text else "")
                    except Exception as exc:
                        line += f"  (read failed: {exc})"
                print(line)
                chars.append({"uuid": char.uuid, "handle": char.handle, "properties": char.properties, "value": value_hex})
            self.log("service", uuid=service.uuid, description=service.description, characteristics=chars)

        uuids = {s.uuid.lower() for s in self.client.services}
        if FF12_SERVICE in uuids:
            self.variant = Variant.FF12
        elif ABF0_SERVICE in uuids:
            self.variant = Variant.ABF0
        print(f"\nProtocol variant: {self.variant.name if self.variant else 'NONE FOUND'}")
        self.log("variant", variant=self.variant.value if self.variant else None)

    async def write(self, frame: bytes, what: str) -> None:
        assert self.client and self.variant
        async with self.write_lock:
            print(f"  -> {frame.hex(' ')}   ({what})")
            self.log("tx", hex=frame.hex(), what=what)
            await self.client.write_gatt_char(
                self.variant.write_char, frame, response=self.variant.write_with_response
            )

    async def send_query(self, cmd: int) -> None:
        if cmd not in ALLOWED_CMDS:
            raise RuntimeError(f"refusing to send non read-only command 0x{cmd:02x}")
        name = next((k for k, v in vars(Cmd).items() if v == cmd), f"0x{cmd:02x}")
        await self.write(build_frame(cmd, variant=self.variant), name.lower())

    def on_notify(self, _char, data: bytearray) -> None:
        self.log("rx_raw", hex=bytes(data).hex())
        frames, self.rx_buffer = split_frames(self.rx_buffer + bytes(data))
        for raw in frames:
            try:
                frame = parse_frame(raw)
            except ValueError as exc:
                print(f"  <- {raw.hex(' ')}   (unparsable: {exc})")
                continue
            decoded = dict(frame.decoded)
            if "pin" in decoded and not self.args.show_pin:
                decoded["pin"] = "****"
            flag = "" if frame.checksum_ok else "  [BAD CHECKSUM]"
            print(f"  <- {raw.hex(' ')}   {frame.name}{flag}  {decoded if decoded else ''}")
            self.log(
                "rx",
                hex=raw.hex(),
                c1=frame.c1,
                cmd=frame.cmd,
                name=frame.name,
                payload=frame.payload.hex(),
                checksum_ok=frame.checksum_ok,
                decoded=decoded,
            )
            if frame.c1 in (0x80, 0x00) and frame.cmd == Cmd.NOTIFY_HEARTBEAT:
                asyncio.get_running_loop().create_task(self.echo_heartbeat())
            if frame.c1 == 0x30 and frame.decoded.get("interval_s"):
                self.keepalive_interval = float(frame.decoded["interval_s"])

    async def echo_heartbeat(self) -> None:
        try:
            await self.send_query(Cmd.NOTIFY_HEARTBEAT)
        except Exception as exc:  # link may have dropped; the main loop reconnects
            self.log("tx_failed", error=f"{type(exc).__name__}: {exc}")

    async def abf0_keepalive(self) -> None:
        while True:
            await asyncio.sleep(self.keepalive_interval)
            await self.write(build_abf0_keepalive(), "abf0 keepalive")

    async def connect(self, device: BLEDevice) -> BleakClient | None:
        """Connect with retries. The last attempt only discovers the mower services, which is faster."""
        attempts = self.args.retries
        for attempt in range(1, attempts + 1):
            services = [FF12_SERVICE, ABF0_SERVICE] if attempt == attempts and attempts > 1 else None
            scope = "mower services only" if services else "all services"
            print(f"\nConnecting to {device.address} (attempt {attempt}/{attempts}, {scope}) ...")
            client = bleak.BleakClient(device, services=services, timeout=self.args.connect_timeout)
            try:
                await client.connect()
                return client
            except (TimeoutError, asyncio.TimeoutError, OSError) as exc:
                reason = type(exc).__name__ + (f": {exc}" if str(exc) else "")
                print(f"  failed ({reason})")
                self.log("connect_failed", attempt=attempt, error=reason)
                await asyncio.sleep(2)
        print(
            "\nCould not connect. Usual causes:\n"
            "  - weak signal: get within a few metres of the mower (rssi better than -80)\n"
            "  - the phone app is connected: close CloudHawk or turn off the phone's Bluetooth\n"
            "  - the mower went to sleep: press a button on it and retry"
        )
        return None

    # ---- main -----------------------------------------------------------

    def start_note_reader(self) -> None:
        """Let the user type notes (e.g. 'lifted it') that are timestamped into the log."""
        loop = asyncio.get_running_loop()

        def record(text: str) -> None:
            print(f"  ## note: {text}")
            self.log("note", text=text)

        def reader() -> None:
            for line in sys.stdin:
                text = line.strip()
                if text:
                    loop.call_soon_threadsafe(record, text)

        threading.Thread(target=reader, daemon=True).start()

    async def reconnect(self, address: str, deadline: float) -> BleakClient | None:
        """Keep trying until the deadline; the mower drops out of range while it mows."""
        print("\nConnection lost (mower out of range?). Will keep trying to reconnect ...")
        self.log("disconnected")
        while time.monotonic() < deadline:
            device = await bleak.BleakScanner.find_device_by_address(address, timeout=10)
            if device is None:
                continue
            client = bleak.BleakClient(device, services=[FF12_SERVICE, ABF0_SERVICE], timeout=self.args.connect_timeout)
            try:
                await client.connect()
                await client.start_notify(self.variant.notify_char, self.on_notify)
            except Exception as exc:
                self.log("reconnect_failed", error=f"{type(exc).__name__}: {exc}")
                await client.disconnect()
                await asyncio.sleep(2)
                continue
            print("Reconnected.")
            self.log("reconnected")
            self.client = client
            self.rx_buffer = b""
            return client
        return None

    async def run(self) -> int:
        device = await self.find_device()
        if device is None:
            return 0 if self.args.scan_only else 1

        client = await self.connect(device)
        if client is None:
            return 1
        keepalive = None
        try:
            self.client = client
            print(f"Connected. MTU={client.mtu_size}")
            await self.dump_services()
            if not self.variant:
                print("Neither FF12 nor ABF0 service present; nothing more to do. Send me the log.")
                return 1

            await client.start_notify(self.variant.notify_char, self.on_notify)
            print("\nNotifications on. Listening 3 s for anything unsolicited ...")
            await asyncio.sleep(3)

            if self.variant is Variant.ABF0:
                keepalive = asyncio.create_task(self.abf0_keepalive())

            print("\nSending GET queries:")
            for cmd in QUERIES:
                await self.send_query(cmd)
                await asyncio.sleep(1.0)

            print(
                f"\nListening for {self.args.listen:.0f} s (battery re-polled every {self.args.poll:.0f} s)."
                "\nType a note and press Enter to timestamp what you did. Ctrl+C to stop."
            )
            self.start_note_reader()
            deadline = time.monotonic() + self.args.listen
            next_poll = time.monotonic() + self.args.poll
            while time.monotonic() < deadline:
                if not client.is_connected:
                    if self.args.no_reconnect:
                        break
                    await client.disconnect()
                    new_client = await self.reconnect(device.address, deadline)
                    if new_client is None:
                        break
                    client = new_client
                    next_poll = time.monotonic()
                await asyncio.sleep(1)
                if client.is_connected and time.monotonic() >= next_poll:
                    try:
                        await self.send_query(Cmd.GET_BATTERY)
                    except Exception as exc:  # link dropped mid-write; the loop reconnects
                        self.log("tx_failed", error=f"{type(exc).__name__}: {exc}")
                    next_poll = time.monotonic() + self.args.poll

            if client.is_connected:
                await client.stop_notify(self.variant.notify_char)
        finally:
            if keepalive:
                keepalive.cancel()
            await client.disconnect()
        print("Disconnected.")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--address", help="BLE address of the mower")
    add_proxy_args(parser)
    parser.add_argument("--scan-time", type=float, default=10.0)
    parser.add_argument("--scan-only", action="store_true", help="list devices and exit")
    parser.add_argument("--all", action="store_true", help="show every device in the scan, not just likely mowers")
    parser.add_argument("--listen", type=float, default=60.0, help="seconds to listen after the queries")
    parser.add_argument("--poll", type=float, default=30.0, help="battery re-poll interval while listening")
    parser.add_argument("--retries", type=int, default=3, help="connection attempts")
    parser.add_argument("--connect-timeout", type=float, default=30.0, help="seconds per connection attempt")
    parser.add_argument("--no-reconnect", action="store_true", help="stop instead of reconnecting when the link drops")
    parser.add_argument("--show-pin", action="store_true", help="print the mower PIN instead of ****")
    args = parser.parse_args()
    console.prepare()

    probe = Probe(args)
    print(f"Logging to {probe.log_path}")
    try:
        return asyncio.run(run_with_proxy(args, probe.run))
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0
    finally:
        probe.log_file.close()
        print(f"Log saved: {probe.log_path}")


if __name__ == "__main__":
    sys.exit(main())
