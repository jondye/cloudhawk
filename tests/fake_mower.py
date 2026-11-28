"""A fake MB 400 that answers like the real one did in the captures (see PROTOCOL.md)."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from bleak.backends.device import BLEDevice
from homeassistant.util import dt as dt_util

from custom_components.cloudhawk.protocol import FF12_SERVICE, Cmd, build_frame

ADDRESS = "AA:BB:CC:DD:EE:FF"
NAME = "SN0123456789"

# Real replies captured from the MB 400.
FIRMWARE_REPLY = bytes.fromhex("55aa188001524d2056362e30315f3230323128323530393038294261")
SERIAL_REPLY = bytes.fromhex("55aa0c8002303132333435363738399a")
SCHEDULE_PAYLOAD = bytes.fromhex("0a0c0d0c" * 14)  # 10:12-13:12 every day


def ble_device() -> BLEDevice:
    return BLEDevice(ADDRESS, NAME, None)


class FakeServices:
    def __init__(self, has_ff12: bool) -> None:
        self.has_ff12 = has_ff12

    def get_service(self, uuid: str):
        return object() if uuid == FF12_SERVICE and self.has_ff12 else None


class FakeMower:
    """Holds mower state across connections, like the real device does."""

    def __init__(self) -> None:
        self.status = 0x0B  # charging
        self.pause = 0
        self.schedule = SCHEDULE_PAYLOAD
        self.clock_offset = timedelta(0)
        self.start_reply_status = 0x38
        self.edge_reply = 0x05
        self.spiral_reply = 0x03
        self.incomplete_discovery = False
        self.writes: list[str] = []
        self.client: FakeClient | None = None
        self.connects = 0

    async def establish_connection(self, client_class, device, name, disconnected_callback=None, **kwargs):
        self.connects += 1
        self.client = FakeClient(self, disconnected_callback)
        return self.client

    def power_cycle(self) -> None:
        """A restart clears Pause Mowing Time but keeps schedule and clock (seen 2026-11-01)."""
        self.pause = 0
        if self.client:
            self.client.drop()


class FakeClient:
    def __init__(self, mower: FakeMower, disconnected_callback) -> None:
        self.mower = mower
        self.services = FakeServices(not mower.incomplete_discovery)
        self.connected = True
        self._disconnected_callback = disconnected_callback
        self._notify = None

    @property
    def is_connected(self) -> bool:
        return self.connected

    async def start_notify(self, char, callback) -> None:
        self._notify = callback

    async def clear_cache(self) -> None:
        pass

    async def disconnect(self) -> None:
        self.connected = False

    def drop(self) -> None:
        self.connected = False
        if self._disconnected_callback:
            self._disconnected_callback(self)

    def push(self, data: bytes) -> None:
        assert self._notify
        self._notify(None, bytearray(data))

    def _reply(self, cmd: int, payload: bytes = b"") -> None:
        asyncio.get_running_loop().call_soon(self.push, build_frame(cmd, payload))

    def _status(self, code: int) -> None:
        self.mower.status = code
        asyncio.get_running_loop().call_soon(self.push, build_frame(Cmd.NOTIFY_DISPLAY, bytes([code])))

    async def write_gatt_char(self, char, data, response=None) -> None:
        if not self.connected:
            raise OSError("not connected")
        m = self.mower
        m.writes.append(bytes(data).hex())
        cmd, payload = data[4], bytes(data[5:-1])
        now = dt_util.now().replace(tzinfo=None) + m.clock_offset  # same clock as HA
        if cmd == Cmd.GET_BATTERY:
            self._reply(cmd, bytes.fromhex("0100cd640004" if m.status == 0x0B else "0000ca640004"))
        elif cmd == Cmd.GET_WORKING_TIME:
            self._reply(cmd, bytes([m.pause]))
        elif cmd == Cmd.SET_PAUSE:
            m.pause = payload[0]
            self._reply(cmd)
        elif cmd == Cmd.GET_SCHEDULE:
            self._reply(cmd, m.schedule)
        elif cmd == Cmd.GET_CUT_DAYS:
            self._reply(cmd, b"\x7f")
        elif cmd == Cmd.GET_RAIN_ON_OFF:
            self._reply(cmd, b"\x01")
        elif cmd == Cmd.GET_HEALTH:
            self._reply(cmd, bytes.fromhex("00b62d0097"))
        elif cmd == Cmd.GET_FIRMWARE:
            asyncio.get_running_loop().call_soon(self.push, FIRMWARE_REPLY)
        elif cmd == Cmd.GET_SN:
            asyncio.get_running_loop().call_soon(self.push, SERIAL_REPLY)
        elif cmd == Cmd.GET_DATE:
            self._reply(cmd, now.year.to_bytes(2, "big") + bytes([now.month, now.day]))
        elif cmd == Cmd.GET_TIME:
            self._reply(cmd, bytes([now.hour, now.minute]))
        elif cmd == Cmd.SET_DATE:
            self._reply(cmd)
        elif cmd == Cmd.SET_TIME:
            m.clock_offset = timedelta(0)
            self._reply(cmd)
        elif cmd == Cmd.START:
            self._status(m.start_reply_status)
        elif cmd == Cmd.STOP:
            self._reply(cmd)
            self._status(0x0E)
        elif cmd == Cmd.CHARGE:
            self._status(0x01)
        elif cmd == Cmd.EDGE_CUT_ONCE:
            self._reply(cmd, bytes([m.edge_reply]))
        elif cmd == Cmd.SPIRAL_CUT:
            self._reply(cmd, bytes([m.spiral_reply]))
