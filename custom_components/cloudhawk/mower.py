"""BLE client for a CloudHawk (Yard Force MB 400) mower.

No Home Assistant imports, so it can be tested on its own. The coordinator owns one instance,
feeds it fresh BLEDevice objects from advertisements and turns its state into entities.

Behaviour confirmed on a real MB 400 (see PROTOCOL.md):
- notify on ff02, write to ff01 without response
- the mower pushes status (81) and battery (83) about every 30 s, heartbeat (84) every 30-60 s
- every heartbeat must be echoed or the mower drops the link
- near the edge of range the GATT discovery can come back without ff12; treat as a failed connect
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
import time

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .protocol import (
    DISPLAY_CODES,
    ERROR_CODES,
    FF12_NOTIFY,
    FF12_SERVICE,
    FF12_WRITE,
    Cmd,
    Frame,
    build_frame,
    parse_frame,
    split_frames,
)

_LOGGER = logging.getLogger(__name__)

QUERY_TIMEOUT_S = 4.0

EDGE_CUT_REPLIES = {
    1: "accepted",
    2: "the mower is PIN-locked",
    3: "the mower is not in the docking station",
    4: "the mower is too hot",
    5: "outside the mowing schedule (edge cut only runs inside a schedule window)",
    6: "the rain sensor is wet",
    7: "battery below 50 %",
}
SPIRAL_REPLIES = {
    1: "activated",
    2: "the mower is PIN-locked",
    3: "armed: spiral mowing starts when a lift, bump or boundary trigger is detected",
}


class MowerError(Exception):
    """A command could not be delivered or was refused."""


@dataclass
class MowerState:
    """Latest known values. None means not seen yet."""

    connected: bool = False
    last_seen: float | None = None  # monotonic time of the last frame
    status_code: int | None = None
    error_code: int | None = None
    heartbeat: tuple[int, ...] | None = None
    battery_percent: int | None = None
    battery_voltage: float | None = None
    charging: bool | None = None
    pause: bool | None = None
    schedule: dict[str, list[str]] | None = None
    schedule_raw: bytes | None = None
    cut_days: list[str] | None = None
    work_hours: int | None = None
    work_minutes: int | None = None
    rain_sensor_enabled: bool | None = None
    firmware: str | None = None
    serial: str | None = None
    clock: datetime | None = None
    blade_running: bool | None = None
    front_cover_open: bool | None = None
    extra: dict = field(default_factory=dict)

    @property
    def status(self) -> str | None:
        if self.status_code is None:
            return None
        return DISPLAY_CODES.get(self.status_code, f"unknown ({self.status_code:02x})")

    @property
    def error(self) -> str | None:
        if self.error_code is None:
            return None
        return ERROR_CODES.get(self.error_code, f"unknown ({self.error_code:02x})")


class CloudHawkMower:
    """One mower, one (re)connectable BLE link."""

    def __init__(self, ble_device: BLEDevice, name: str | None = None) -> None:
        self._ble_device = ble_device
        self.name = name or ble_device.name or ble_device.address
        self.address = ble_device.address
        self.state = MowerState()
        # Incremented on every successful connect, so callers can run post-connect work once.
        self.connection_generation = 0
        self._client: BleakClientWithServiceCache | None = None
        self._connect_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._rx_buffer = b""
        self._waiters: list[tuple[Callable[[Frame], bool], asyncio.Future]] = []
        self._callbacks: list[Callable[[], None]] = []
        self._tasks: set[asyncio.Task] = set()

    # ---- wiring ---------------------------------------------------------

    def set_ble_device(self, ble_device: BLEDevice) -> None:
        """Use the freshest BLEDevice (the best adapter/proxy may change)."""
        self._ble_device = ble_device

    def register_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._callbacks.append(callback)
        return lambda: self._callbacks.remove(callback)

    def _fire_callbacks(self) -> None:
        for callback in list(self._callbacks):
            callback()

    @property
    def is_connected(self) -> bool:
        return bool(self._client and self._client.is_connected)

    # ---- connection -----------------------------------------------------

    async def ensure_connected(self) -> None:
        if self.is_connected:
            return
        async with self._connect_lock:
            if self.is_connected:
                return
            await self._connect()

    async def _connect(self) -> None:
        _LOGGER.debug("%s: connecting via %s", self.name, self._ble_device)
        client = await establish_connection(
            BleakClientWithServiceCache,
            self._ble_device,
            self.name,
            disconnected_callback=self._on_disconnect,
            max_attempts=3,
            ble_device_callback=lambda: self._ble_device,
        )
        try:
            if client.services.get_service(FF12_SERVICE) is None:
                # Seen at the edge of range: connected, but discovery came back incomplete.
                await client.clear_cache()
                raise MowerError("mower service ff12 missing (incomplete GATT discovery)")
            self._client = client
            self._rx_buffer = b""
            await client.start_notify(FF12_NOTIFY, self._on_notify)
        except Exception:
            self._client = None
            try:
                await client.disconnect()
            except BleakError:
                pass
            raise
        self.connection_generation += 1
        self.state.connected = True
        _LOGGER.debug("%s: connected (generation %s)", self.name, self.connection_generation)
        self._fire_callbacks()

    def _on_disconnect(self, _client) -> None:
        _LOGGER.debug("%s: disconnected", self.name)
        self.state.connected = False
        for _, future in self._waiters:
            if not future.done():
                future.cancel()
        self._waiters.clear()
        self._fire_callbacks()

    async def disconnect(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        client, self._client = self._client, None
        if client:
            try:
                await client.disconnect()
            except BleakError:
                pass
        self.state.connected = False

    # ---- sending --------------------------------------------------------

    async def send(self, cmd: int, payload: bytes = b"") -> None:
        await self.ensure_connected()
        frame = build_frame(cmd, payload)
        async with self._write_lock:
            assert self._client
            _LOGGER.debug("%s: -> %s", self.name, frame.hex(" "))
            try:
                await self._client.write_gatt_char(FF12_WRITE, frame, response=False)
            except BleakError as exc:
                raise MowerError(f"write failed: {exc}") from exc

    async def query(self, cmd: int, payload: bytes = b"", timeout: float = QUERY_TIMEOUT_S) -> Frame | None:
        """Send and wait for the reply with the same command byte (None on timeout)."""
        future = self._wait_for(lambda f: f.cmd == cmd and f.c1 == 0x80)
        try:
            await self.send(cmd, payload)
            return await asyncio.wait_for(future, timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return None
        finally:
            self._drop_waiter(future)

    def _wait_for(self, predicate: Callable[[Frame], bool]) -> asyncio.Future:
        future = asyncio.get_running_loop().create_future()
        self._waiters.append((predicate, future))
        return future

    def _drop_waiter(self, future: asyncio.Future) -> None:
        self._waiters = [(p, f) for p, f in self._waiters if f is not future]

    async def wait_for_status(self, timeout: float) -> int | None:
        future = self._wait_for(lambda f: f.cmd == Cmd.NOTIFY_DISPLAY and bool(f.payload))
        try:
            frame = await asyncio.wait_for(future, timeout)
            return frame.payload[0]
        except (asyncio.TimeoutError, asyncio.CancelledError):
            return None
        finally:
            self._drop_waiter(future)

    # ---- receiving ------------------------------------------------------

    def _on_notify(self, _char, data: bytearray) -> None:
        frames, self._rx_buffer = split_frames(self._rx_buffer + bytes(data))
        for raw in frames:
            try:
                frame = parse_frame(raw)
            except ValueError:
                continue
            _LOGGER.debug("%s: <- %s %s", self.name, raw.hex(" "), frame.decoded)
            self.state.last_seen = time.monotonic()
            if frame.c1 == 0x80:
                self._apply(frame)
                if frame.cmd == Cmd.NOTIFY_HEARTBEAT:
                    self._spawn(self._echo_heartbeat())
            for predicate, future in list(self._waiters):
                if not future.done() and predicate(frame):
                    future.set_result(frame)
        self._fire_callbacks()

    def _spawn(self, coro) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _echo_heartbeat(self) -> None:
        try:
            await self.send(Cmd.NOTIFY_HEARTBEAT)
        except (MowerError, BleakError, asyncio.TimeoutError) as exc:
            _LOGGER.debug("%s: heartbeat echo failed: %s", self.name, exc)

    def _apply(self, frame: Frame) -> None:
        s, d, p = self.state, frame.decoded, frame.payload
        cmd = frame.cmd
        if cmd == Cmd.NOTIFY_DISPLAY and p:
            s.status_code = p[0]
        elif cmd == Cmd.NOTIFY_ERROR and p:
            s.error_code = p[0]
        elif cmd == Cmd.NOTIFY_HEARTBEAT and p:
            s.heartbeat = tuple(p)
        elif cmd == Cmd.GET_BATTERY and "percent" in d:
            s.battery_percent = d["percent"]
            s.battery_voltage = d["voltage_v"]
            s.charging = d["charging"]
        elif cmd == Cmd.GET_WORKING_TIME and "pause_mowing" in d:
            s.pause = d["pause_mowing"]
        elif cmd == Cmd.GET_SCHEDULE and "schedule" in d:
            s.schedule = d["schedule"]
            s.schedule_raw = bytes(p[:56])
        elif cmd == Cmd.GET_CUT_DAYS and "days" in d:
            s.cut_days = d["days"]
        elif cmd == Cmd.GET_HEALTH and "work_hours" in d:
            s.work_hours = d["work_hours"]
            s.work_minutes = d["work_minutes"]
        elif cmd == Cmd.GET_RAIN_ON_OFF and "enabled" in d:
            s.rain_sensor_enabled = d["enabled"]
        elif cmd == Cmd.GET_FIRMWARE and "firmware" in d:
            s.firmware = d["firmware"]
        elif cmd == Cmd.GET_SN and "serial_ascii" in d:
            s.serial = d["serial_ascii"]
        elif cmd == Cmd.NOTIFY_BLADE and "active" in d:
            s.blade_running = d["active"]
        elif cmd == Cmd.NOTIFY_FRONT_COVER and "active" in d:
            s.front_cover_open = d["active"]

    # ---- high-level reads -----------------------------------------------

    async def refresh(self) -> None:
        """Re-read settings. Status and battery are pushed, but battery is cheap to ask for."""
        await self.query(Cmd.GET_BATTERY)
        await self.query(Cmd.GET_WORKING_TIME)
        await self.query(Cmd.GET_SCHEDULE)
        await self.query(Cmd.GET_CUT_DAYS)
        await self.query(Cmd.GET_RAIN_ON_OFF)
        await self.query(Cmd.GET_HEALTH)
        if self.state.firmware is None:
            await self.query(Cmd.GET_FIRMWARE)
        if self.state.serial is None:
            await self.query(Cmd.GET_SN)

    async def read_clock(self) -> datetime | None:
        date = await self.query(Cmd.GET_DATE)
        clock = await self.query(Cmd.GET_TIME)
        if not (date and clock and "date" in date.decoded and "time" in clock.decoded):
            return None
        self.state.clock = datetime.strptime(f"{date.decoded['date']} {clock.decoded['time']}", "%Y-%m-%d %H:%M")
        return self.state.clock

    # ---- commands -------------------------------------------------------

    async def start(self) -> None:
        """Start mowing. Raises MowerError if the mower demands a manual start (status 0f)."""
        status = asyncio.ensure_future(self.wait_for_status(4))
        await asyncio.sleep(0)
        await self.send(Cmd.START)
        code = await status
        if code == 0x0F:
            raise MowerError("the mower needs a manual start on its panel (after an emergency stop)")

    async def stop(self) -> None:
        await self.send(Cmd.STOP)

    async def dock(self) -> None:
        await self.send(Cmd.CHARGE)

    async def set_pause(self, pause: bool) -> None:
        await self.query(Cmd.SET_PAUSE, b"\x01" if pause else b"\x00")
        reply = await self.query(Cmd.GET_WORKING_TIME)
        if reply is None or self.state.pause != pause:
            raise MowerError("the mower did not confirm the Pause Mowing Time change")

    async def edge_cut(self) -> tuple[int | None, str]:
        reply = await self.query(Cmd.EDGE_CUT_ONCE)
        code = reply.payload[0] if reply and reply.payload else None
        return code, EDGE_CUT_REPLIES.get(code, "no reply" if code is None else f"unknown reply {code}")

    async def spiral_cut(self) -> tuple[int | None, str]:
        reply = await self.query(Cmd.SPIRAL_CUT)
        code = reply.payload[0] if reply and reply.payload else None
        return code, SPIRAL_REPLIES.get(code, "no reply" if code is None else f"unknown reply {code}")

    async def set_clock(self, now: datetime) -> None:
        await self.query(Cmd.SET_DATE, now.year.to_bytes(2, "big") + bytes([now.month, now.day]))
        await self.query(Cmd.SET_TIME, bytes([now.hour, now.minute]))
