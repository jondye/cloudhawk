"""Interactive control test for a CloudHawk / Yard Force mower over BLE.

Connects, shows every message from the mower, and lets you type commands:

  start     start mowing                (55 AA 02 80 05 86)
  stop      stop / pause                (55 AA 02 80 29 AA)
  home      return to charging station  (55 AA 02 80 06 87)
  battery   ask for battery status
  schedule  read the mowing schedule
  pause     read "Pause Mowing Time" (1 = stays docked)
  pause on / pause off   switch "Pause Mowing Time"
  note ...  write a timestamped note into the log
  quit      disconnect

If the link drops it keeps reconnecting; commands typed while disconnected are not sent.
Every byte sent and received is logged to logs/control-*.jsonl.

Usage:
  python control.py --address AA:BB:CC:DD:EE:FF
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import console
from esp_proxy import add_proxy_args, run_with_proxy
import bleak
from bleak import BleakClient  # type hints only; call bleak.BleakClient so --proxy can swap it

from cloudhawk_protocol import (
    ABF0_SERVICE,
    FF12_SERVICE,
    Cmd,
    Variant,
    build_frame,
    parse_frame,
    split_frames,
)

COMMANDS = {
    "start": (Cmd.START, "start mowing", b""),
    "stop": (Cmd.STOP, "stop", b""),
    "home": (Cmd.CHARGE, "return home", b""),
    "battery": (Cmd.GET_BATTERY, "get battery", b""),
    "schedule": (Cmd.GET_SCHEDULE, "get schedule", b""),
    "pause": (Cmd.GET_WORKING_TIME, "get Pause Mowing Time", b""),
    "pause on": (0x7B, "Pause Mowing Time ON", b"\x01"),
    "pause off": (0x7B, "Pause Mowing Time OFF", b"\x00"),
}
HELP = "start, stop, home, battery, schedule, pause, pause on, pause off, note <text>, quit"


class Controller:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.client: BleakClient | None = None
        self.variant: Variant | None = None
        self.rx_buffer = b""
        self.last_status: str | None = None
        logs = Path(__file__).resolve().parent.parent / "logs"
        logs.mkdir(exist_ok=True)
        self.log_path = logs / f"control-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
        self.log_file = self.log_path.open("w", encoding="utf-8")

    def log(self, kind: str, **data) -> None:
        self.log_file.write(json.dumps({"t": round(time.time(), 3), "kind": kind, **data}) + "\n")
        self.log_file.flush()

    async def write(self, cmd: int, what: str, payload: bytes = b"") -> None:
        assert self.client and self.variant
        frame = build_frame(cmd, payload, variant=self.variant)
        print(f"  -> {frame.hex(' ')}   ({what})")
        self.log("tx", hex=frame.hex(), what=what)
        await self.client.write_gatt_char(
            self.variant.write_char, frame, response=self.variant.write_with_response
        )

    async def echo_heartbeat(self) -> None:
        try:
            await self.write(Cmd.NOTIFY_HEARTBEAT, "heartbeat reply")
        except Exception as exc:
            self.log("tx_failed", error=f"{type(exc).__name__}: {exc}")

    def on_notify(self, _char, data: bytearray) -> None:
        self.log("rx_raw", hex=bytes(data).hex())
        frames, self.rx_buffer = split_frames(self.rx_buffer + bytes(data))
        for raw in frames:
            try:
                frame = parse_frame(raw)
            except ValueError:
                continue
            self.log("rx", hex=raw.hex(), c1=frame.c1, cmd=frame.cmd, name=frame.name,
                     payload=frame.payload.hex(), checksum_ok=frame.checksum_ok, decoded=frame.decoded)
            d = frame.decoded
            if frame.cmd == Cmd.NOTIFY_DISPLAY and "status" in d:
                marker = "  <== changed" if d["status"] != self.last_status else ""
                self.last_status = d["status"]
                print(f"  <- status: {d['status']} ({d['status_code']:02x}){marker}")
            elif frame.cmd == Cmd.NOTIFY_HEARTBEAT and frame.c1 in (0x80, 0x00):
                print(f"  <- heartbeat: {d.get('activity')}, byte1={d.get('byte1')}, byte2={d.get('byte2')}")
                asyncio.get_running_loop().create_task(self.echo_heartbeat())
            elif frame.cmd == Cmd.GET_BATTERY and d:
                print(f"  <- battery: {d['percent']}% {d['voltage_v']} V charging={d['charging']}")
            else:
                print(f"  <- {frame.name} {frame.payload.hex(' ')}  {d if d else ''}")
            self.on_frame(frame)

    def on_frame(self, frame) -> None:
        """Hook for subclasses (session.py) that wait on specific replies."""

    def start_input_reader(self, queue: asyncio.Queue) -> None:
        loop = asyncio.get_running_loop()

        def reader() -> None:
            for line in sys.stdin:
                loop.call_soon_threadsafe(queue.put_nowait, line.strip())
            loop.call_soon_threadsafe(queue.put_nowait, "quit")

        threading.Thread(target=reader, daemon=True).start()

    async def reconnect(self, queue: asyncio.Queue) -> bool:
        """Retry until connected, or until the user types quit. Commands typed meanwhile are dropped."""
        print("\nConnection lost (mower out of range?). Reconnecting until it comes back; type quit to give up.")
        self.log("disconnected")
        if self.client:
            try:
                await self.client.disconnect()
            except Exception as exc:
                self.log("error", where="disconnect", error=repr(exc))
        while True:
            while not queue.empty():
                line = queue.get_nowait()
                if line.lower() in ("quit", "exit", "q"):
                    return False
                if line.lower().startswith("note "):
                    print(f"  ## note: {line[5:]}")
                    self.log("note", text=line[5:])
                elif line:
                    print(f"  ignored '{line}' while disconnected; type it again once reconnected")
            if await self.connect(quiet=True):
                print("Reconnected.")
                self.log("reconnected")
                return True

    async def connect(self, quiet: bool = False) -> bool:
        if not quiet:
            print(f"Looking for {self.args.address} ...")
        try:
            device = await bleak.BleakScanner.find_device_by_address(self.args.address, timeout=10 if quiet else 20)
        except Exception as exc:  # BleakError and WinRT errors are not OSError subclasses
            self.log("error", where="scan", error=repr(exc))
            await asyncio.sleep(2)
            return False
        if device is None:
            if not quiet:
                print("Mower not found. Wake it (press a button), move closer, close the phone app.")
            return False
        for attempt in range(1, 2 if quiet else 4):
            print(f"Connecting{'' if quiet else f' (attempt {attempt}/3)'} ...")
            client = bleak.BleakClient(device, services=[FF12_SERVICE, ABF0_SERVICE], timeout=30)
            try:
                await client.connect()
                # On a weak link Windows can report a partial service list; treat that as a failed
                # attempt rather than guessing the other variant (seen on the MB 400 at range).
                uuids = {s.uuid.lower() for s in client.services}
                found = [v for v in (Variant.FF12, Variant.ABF0) if v.service in uuids]
                if self.variant and self.variant not in found:
                    raise ConnectionError(f"{self.variant.name} service missing (incomplete discovery)")
                if not found:
                    raise ConnectionError("no mower service found (incomplete discovery)")
                self.variant = self.variant or found[0]
                self.client = client  # set before notifications so heartbeat replies can be sent
                self.rx_buffer = b""
                await client.start_notify(self.variant.notify_char, self.on_notify)
            except Exception as exc:
                print(f"  failed ({type(exc).__name__}: {exc})" if str(exc) else f"  failed ({type(exc).__name__})")
                self.log("error", where="connect", error=repr(exc))
                try:
                    await client.disconnect()
                except Exception:
                    pass
                await asyncio.sleep(2)
                continue
            self.log("connected", address=device.address, variant=self.variant.value)
            return True
        return False

    async def run(self) -> int:
        if not await self.connect():
            return 1
        assert self.client
        print("\nConnected. Commands: start, stop, home, battery, note <text>, quit")
        print("Status updates arrive about every 30 s; changes are marked with <==.\n")
        queue: asyncio.Queue = asyncio.Queue()
        self.start_input_reader(queue)
        try:
            await self.write(Cmd.GET_BATTERY, "get battery")
            while True:
                try:
                    line = await asyncio.wait_for(queue.get(), timeout=1)
                except asyncio.TimeoutError:
                    if not self.client.is_connected and not await self.reconnect(queue):
                        break
                    continue
                if not line:
                    continue
                word, _, rest = line.partition(" ")
                word = word.lower()
                if word in ("quit", "exit", "q"):
                    break
                if word == "note":
                    print(f"  ## note: {rest}")
                    self.log("note", text=rest)
                elif line.lower() in COMMANDS:
                    cmd, what, payload = COMMANDS[line.lower()]
                    self.log("command", text=line.lower())
                    try:
                        await self.write(cmd, what, payload)
                    except Exception as exc:  # link dropped; the loop reconnects
                        print(f"  send failed ({type(exc).__name__}); not sent")
                        self.log("tx_failed", error=f"{type(exc).__name__}: {exc}")
                else:
                    print(f"  unknown command; use {HELP}")
        finally:
            try:
                if self.client.is_connected:
                    await self.client.stop_notify(self.variant.notify_char)
                await self.client.disconnect()
            except Exception as exc:
                self.log("error", where="shutdown", error=repr(exc))
        print("Disconnected.")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--address", required=True, help="BLE address of the mower")
    add_proxy_args(parser)
    args = parser.parse_args()
    console.prepare()

    controller = Controller(args)
    print(f"Logging to {controller.log_path}")
    print("SAFETY: the mower will move and its blades will spin on 'start'. Keep people and pets clear.\n")
    try:
        return asyncio.run(run_with_proxy(args, controller.run))
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0
    except Exception:
        # Keep the traceback in the log so a crash can be diagnosed afterwards.
        controller.log("crash", traceback=traceback.format_exc())
        raise
    finally:
        controller.log_file.close()
        print(f"Log saved: {controller.log_path}")


if __name__ == "__main__":
    sys.exit(main())
