"""One batched field test for the MB 400 (mower starts docked, PC next to the dock).

Runs these steps with as little typing as possible:

  1. snapshot   read schedule, cut days, pause flag, clock, battery, sunrise, multi-area
  2. clock      if the mower clock is off by more than 2 min, set it from this PC (1a/1c)
                and check the schedule did not change   (skip with --no-set-time)
  3. edge cut   send "edge cut once" (7c) from the dock and record the reply code;
                if refused, use a normal start (05) instead
  4. spiral     while it is mowing, send spiral cut (79) and record the reply code
  5. home       send home (06), wait until docked, then switch "Pause Mowing Time" on so
                it stays docked (it otherwise leaves again within minutes in a schedule window)
  6. power      reads the schedule and clock, you switch the mower off (the link must drop,
                which proves it really went off), then on; it reconnects and re-reads them
                (skip by typing 'skip' at the prompt)
  7. restore    put "Pause Mowing Time" back to its value from step 1

Everything is logged to logs/session-*.jsonl and a summary is printed at the end.

Usage:
  python session.py --address AA:BB:CC:DD:EE:FF
  python session.py --address AA:BB:CC:DD:EE:FF --only power     # just the power-cycle check
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import console
from esp_proxy import add_proxy_args, run_with_proxy
from cloudhawk_protocol import Cmd, Frame
from control import Controller

GET_PAUSE = Cmd.GET_WORKING_TIME  # 7a: "Pause Mowing Time" flag
SET_PAUSE = 0x7B
SET_DATE = 0x1A
SET_TIME = 0x1C
GET_MULTI_AREA = Cmd.GET_MULTI_AREA


class Session(Controller):
    def __init__(self, args: argparse.Namespace) -> None:
        super().__init__(args)
        self.log_file.close()
        self.log_path.unlink()
        logs = Path(__file__).resolve().parent.parent / "logs"
        self.log_path = logs / f"session-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
        self.log_file = self.log_path.open("w", encoding="utf-8")
        self.waiters: list[tuple] = []
        self.results: dict[str, object] = {}
        self.no_input: asyncio.Queue = asyncio.Queue()  # reconnect() drains this; nothing is typed into it
        self.original_pause: int | None = None

    # ---- plumbing -------------------------------------------------------

    def on_frame(self, frame: Frame) -> None:
        for waiter in list(self.waiters):
            predicate, future = waiter
            if not future.done() and predicate(frame):
                future.set_result(frame)
                self.waiters.remove(waiter)

    async def wait_frame(self, predicate, timeout: float) -> Frame | None:
        future = asyncio.get_running_loop().create_future()
        waiter = (predicate, future)
        self.waiters.append(waiter)
        try:
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            if waiter in self.waiters:
                self.waiters.remove(waiter)

    async def ensure_connected(self) -> None:
        if not (self.client and self.client.is_connected):
            await self.reconnect(self.no_input)

    async def send(self, cmd: int, what: str, payload: bytes = b"") -> None:
        for _ in range(3):
            await self.ensure_connected()
            try:
                await self.write(cmd, what, payload)
                return
            except Exception as exc:
                self.log("tx_failed", error=repr(exc))
                await asyncio.sleep(1)
        raise RuntimeError(f"could not send {what}")

    async def query(self, cmd: int, what: str, payload: bytes = b"", timeout: float = 4) -> Frame | None:
        reply = asyncio.ensure_future(self.wait_frame(lambda f: f.cmd == cmd and f.c1 in (0x80, 0x00), timeout))
        await asyncio.sleep(0)  # register the waiter before sending
        await self.send(cmd, what, payload)
        return await reply

    async def watch_status(self, seconds: float, until=None) -> list[int]:
        """Collect 0x81 status codes for a while (reconnecting if needed); stop early if until(code)."""
        codes: list[int] = []
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            await self.ensure_connected()
            frame = await self.wait_frame(lambda f: f.cmd == Cmd.NOTIFY_DISPLAY, min(5, deadline - time.monotonic()))
            if frame and frame.payload:
                codes.append(frame.payload[0])
                if until and until(frame.payload[0]):
                    break
        return codes

    def step(self, title: str) -> None:
        print(f"\n===== {title} =====")
        self.log("step", title=title)

    def result(self, key: str, value) -> None:
        self.results[key] = value
        self.log("result", key=key, value=value)

    async def prompt(self, text: str) -> str:
        print(f"\n>>> {text}")
        line = await asyncio.get_running_loop().run_in_executor(None, sys.stdin.readline)
        self.log("prompt", text=text, answer=line.strip())
        return line.strip().lower()

    # ---- steps ----------------------------------------------------------

    async def read_schedule(self, label: str) -> dict | None:
        frame = await self.query(Cmd.GET_SCHEDULE, "get schedule")
        sched = frame.decoded.get("schedule") if frame else None
        self.result(f"schedule_{label}", sched)
        if sched:
            print(f"  schedule ({label}): " + ", ".join(f"{d} {' '.join(s) or '-'}" for d, s in sched.items()))
        return sched

    async def read_clock(self, label: str) -> int | None:
        """Returns mower clock minus PC clock, in minutes."""
        date = await self.query(Cmd.GET_DATE, "get date")
        clock = await self.query(Cmd.GET_TIME, "get time")
        if not (date and clock and "date" in date.decoded and "time" in clock.decoded):
            return None
        mower = datetime.strptime(f"{date.decoded['date']} {clock.decoded['time']}", "%Y-%m-%d %H:%M")
        diff = round((mower - datetime.now()).total_seconds() / 60)
        self.result(f"clock_{label}", {"mower": mower.isoformat(), "pc": datetime.now().isoformat(timespec="minutes"), "diff_min": diff})
        print(f"  mower clock {mower:%Y-%m-%d %H:%M}, PC {datetime.now():%H:%M} -> difference {diff:+d} min")
        return diff

    async def snapshot(self) -> None:
        self.step("1. snapshot")
        await self.read_schedule("start")
        for cmd, name in ((Cmd.GET_CUT_DAYS, "cut_days"), (GET_PAUSE, "pause"), (Cmd.GET_BATTERY, "battery"),
                          (Cmd.GET_SUNRISE, "sunrise"), (GET_MULTI_AREA, "multi_area")):
            frame = await self.query(cmd, f"get {name}")
            self.result(name, {"payload": frame.payload.hex(), **frame.decoded} if frame else None)
            if name == "pause" and frame and frame.payload:
                self.original_pause = frame.payload[0]
        await self.read_clock("start")

    async def edge_spiral_home(self) -> None:
        self.step("3. edge cut once (7c) from the dock")
        reply = await self.query(Cmd.EDGE_CUT_ONCE, "edge cut once")
        code = reply.payload[0] if reply and reply.payload else None
        self.result("edge_cut_reply", code)
        meanings = {1: "accepted", 2: "PIN locked", 3: "not in station", 4: "too hot",
                    5: "outside working time", 6: "rain", 7: "battery below 50%"}
        print(f"  edge cut reply: {code} ({meanings.get(code, 'no reply' if code is None else 'unknown')})")
        codes = await self.watch_status(15)
        self.result("edge_cut_status", codes)
        moving = code == 1 or any(c in (0x00, 0x38) for c in codes) or bool(codes and codes[-1] != 0x0B)
        if not moving:
            print("  edge cut did not start; using a normal start (05) instead")
            await self.send(Cmd.START, "start")
            codes = await self.watch_status(15)
            self.result("start_status", codes)

        self.step("4. spiral cut (79) while mowing")
        reply = await self.query(Cmd.SPIRAL_CUT, "spiral cut")
        code = reply.payload[0] if reply and reply.payload else None
        self.result("spiral_reply", code)
        print(f"  spiral reply: {code} ({ {1: 'activated', 2: 'PIN needed', 3: 'not in working mode'}.get(code, 'no reply/unknown') })")
        self.result("spiral_status", await self.watch_status(20))

        self.step("5. home (06), wait for dock, then Pause Mowing Time on so it stays")
        await self.send(Cmd.CHARGE, "home")
        codes = await self.watch_status(300, until=lambda c: c == 0x0B)
        self.result("home_status", codes)
        if not (codes and codes[-1] == 0x0B):
            print("  did not see 'charging' within 5 min")
            await self.prompt("Press Enter when the mower is back in the dock.")
        await self.query(SET_PAUSE, "Pause Mowing Time ON", bytes([1]))
        on = await self.query(GET_PAUSE, "get pause")
        self.result("pause_after_on", on.payload.hex() if on else None)

    async def restore_pause(self) -> None:
        self.step("7. restore Pause Mowing Time")
        if self.original_pause is None:
            print("  original value unknown; leaving Pause Mowing Time ON (switch it off in the app if needed)")
            return
        await self.query(SET_PAUSE, f"restore pause to {self.original_pause}", bytes([self.original_pause]))
        restored = await self.query(GET_PAUSE, "get pause")
        self.result("pause_restored", restored.payload.hex() if restored else None)
        if self.original_pause == 0:
            print("  pause is off again: if the schedule window is open the mower will leave shortly")

    async def clock_test(self) -> None:
        self.step("2. clock")
        diff = await self.read_clock("before_set")
        if diff is None or abs(diff) <= 2:
            print("  clock is fine; not setting it")
            return
        if self.args.no_set_time:
            print("  --no-set-time given; leaving the clock alone")
            return
        now = datetime.now()
        await self.query(SET_DATE, "set date", now.year.to_bytes(2, "big") + bytes([now.month, now.day]))
        await self.query(SET_TIME, "set time", bytes([now.hour, now.minute]))
        await self.read_clock("after_set")
        await self.read_schedule("after_clock_set")

    async def power_test(self) -> None:
        self.step("6. power cycle")
        await self.read_schedule("before_power_cycle")
        await self.read_clock("before_power_cycle")
        answer = await self.prompt(
            "Switch the mower fully OFF now (its display should go dark), then press Enter.\n"
            "    Type 'skip' and Enter to skip this step."
        )
        if answer == "skip":
            self.result("power_cycle", "skipped")
            return
        # A powered-off mower cannot hold the BLE link, so a drop is the proof it really went off.
        went_off = False
        for _ in range(30):
            if not (self.client and self.client.is_connected):
                went_off = True
                break
            await asyncio.sleep(1)
        self.result("power_off_seen", went_off)
        if went_off:
            print("  link dropped: the mower is off")
        else:
            print("  WARNING: the mower is still connected after 30 s, so it is not fully off.")
            again = await self.prompt(
                "Try again to switch it fully off and press Enter, or type 'skip' to give up on this step."
            )
            if again == "skip":
                self.result("power_cycle", "mower never went off")
                return
            for _ in range(30):
                if not (self.client and self.client.is_connected):
                    went_off = True
                    break
                await asyncio.sleep(1)
            self.result("power_off_seen_retry", went_off)
            print("  link dropped: the mower is off" if went_off else "  still connected; carrying on anyway")
        await self.prompt("Now switch the mower back ON (enter the PIN on the mower if it asks), then press Enter.")
        await self.ensure_connected()
        await asyncio.sleep(3)
        await self.read_schedule("after_power_cycle")
        await self.read_clock("after_power_cycle")
        frame = await self.query(GET_PAUSE, "get pause")
        self.result("pause_after_power_cycle", frame.payload.hex() if frame else None)

    # ---- main -----------------------------------------------------------

    async def run(self) -> int:
        if not await self.connect():
            return 1
        print("\nConnected.")
        all_steps = {
            "snapshot": self.snapshot,
            "clock": self.clock_test,
            "edge": self.edge_spiral_home,
            "power": self.power_test,
            "restore": self.restore_pause,
        }
        steps = [all_steps[name] for name in self.args.only] if self.args.only else list(all_steps.values())
        try:
            for step in steps:
                try:
                    await step()
                except Exception as exc:
                    print(f"  step failed: {exc!r} - continuing with the next step")
                    self.log("step_failed", error=traceback.format_exc())
        finally:
            await self.print_summary()
            try:
                if self.client and self.client.is_connected:
                    await self.client.disconnect()
            except Exception:
                pass
        return 0

    async def print_summary(self) -> None:
        print("\n===== summary =====")
        for key, value in self.results.items():
            if isinstance(value, list):
                value = " ".join(f"{c:02x}" for c in value) if value and isinstance(value[0], int) else value
            print(f"  {key}: {value}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--address", required=True, help="BLE address of the mower")
    add_proxy_args(parser)
    parser.add_argument("--no-set-time", action="store_true", help="never write the mower clock")
    parser.add_argument(
        "--only",
        nargs="+",
        choices=["snapshot", "clock", "edge", "power", "restore"],
        help="run only these steps, e.g. --only power",
    )
    args = parser.parse_args()
    console.prepare()

    session = Session(args)
    print(f"Logging to {session.log_path}")
    print("SAFETY: the mower will drive off and its blades will spin. Keep people and pets clear.")
    try:
        return asyncio.run(run_with_proxy(args, session.run))
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0
    finally:
        session.log_file.close()
        print(f"Log saved: {session.log_path}")


if __name__ == "__main__":
    sys.exit(main())
