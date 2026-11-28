"""Framing and decoding for the CloudHawk (Yard Force / Sumec) mower BLE protocol.

Derived from the CloudHawk Android app 2.1.7; see PROTOCOL.md for sources and caveats.

Frame: 55 AA LEN C1 CMD [MAC x6 on ABF0] [payload] CHK
  LEN = bytes from C1 up to (not including) CHK
  CHK = sum of all preceding bytes mod 256
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

HEADER = b"\x55\xaa"

# GATT layout. Variant FF12 is the BLE-only board, ABF0 ("SUMIC") the Wi-Fi + BLE board.
FF12_SERVICE = "0000ff12-0000-1000-8000-00805f9b34fb"
FF12_WRITE = "0000ff01-0000-1000-8000-00805f9b34fb"
FF12_NOTIFY = "0000ff02-0000-1000-8000-00805f9b34fb"
ABF0_SERVICE = "0000abf0-0000-1000-8000-00805f9b34fb"
ABF0_WRITE = "0000abf4-0000-1000-8000-00805f9b34fb"
ABF0_NOTIFY = "0000abf3-0000-1000-8000-00805f9b34fb"

NAME_PREFIXES = ("YF ROBOT", "YF", "SN")


class Variant(Enum):
    FF12 = "ff12"
    ABF0 = "abf0"

    @property
    def service(self) -> str:
        return FF12_SERVICE if self is Variant.FF12 else ABF0_SERVICE

    @property
    def write_char(self) -> str:
        return FF12_WRITE if self is Variant.FF12 else ABF0_WRITE

    @property
    def notify_char(self) -> str:
        return FF12_NOTIFY if self is Variant.FF12 else ABF0_NOTIFY

    @property
    def write_with_response(self) -> bool:
        return self is Variant.ABF0


class Cmd:
    """Single-byte command codes (LawnMowerCommand.java)."""

    GET_FIRMWARE = 0x01
    GET_SN = 0x02
    GET_PIN = 0x03
    START = 0x05
    CHARGE = 0x06
    GET_TRIMMING = 0x07
    GET_WIDTH = 0x09
    GET_SIGNAL = 0x0B
    GET_MULTI_AREA = 0x0D
    GET_CUT_DAYS = 0x11
    SET_CUT_DAYS = 0x12
    GET_HEALTH = 0x18
    GET_DATE = 0x19
    GET_TIME = 0x1B
    GET_RAIN_ON_OFF = 0x20
    STOP = 0x29
    GET_RAIN_DELAY = 0x32
    GET_RAIN_SENSOR = 0x3B
    GET_SCHEDULE = 0x70
    SET_SCHEDULE = 0x71
    SPIRAL_CUT = 0x79
    GET_WORKING_TIME = 0x7A
    EDGE_CUT_ONCE = 0x7C
    START_ONCE = 0x7D
    GET_BATTERY = 0x83
    SET_DATE = 0x1A
    SET_TIME = 0x1C
    SET_PAUSE = 0x7B
    GET_SUNRISE = 0xE2

    NOTIFY_DISPLAY = 0x81
    NOTIFY_ERROR = 0x82
    NOTIFY_HEARTBEAT = 0x84
    NOTIFY_LIFT = 0x85
    NOTIFY_SIGNAL = 0x86
    NOTIFY_WORK_TIME = 0x87
    NOTIFY_BLADE = 0x88
    NOTIFY_FRONT_COVER = 0x8A


DISPLAY_CODES = {
    0x00: "mowing",  # app text "starting to mow"; MB 400 reports 00 for the whole mowing run
    0x01: "returning to station",
    0x02: "outside boundary",
    0x03: "no boundary signal",
    0x04: "lifted",
    0x05: "tilted",
    0x06: "stuck (pit)",
    0x07: "low battery",
    0x08: "waiting",
    0x09: "spare time (outside schedule)",
    0x0A: "close the lid to start",
    0x0B: "charging",
    0x0C: "cutting",
    0x0D: "trapped",
    0x0E: "standby",
    0x0F: "operate manually on panel",
    0x10: "turned over",
    0x11: "M1 brake",
    0x12: "M2 brake",
    0x37: "too hot, waiting",
    0x38: "mowing once until battery low",
    0x39: "pause-mowing mode active",
}

ERROR_CODES = {
    0x00: "none",
    0x01: "low voltage",
    0x02: "no signal",
    0x03: "outside",
    0x04: "stuck",
    0x05: "tilted",
    0x06: "lifted",
    0x07: "M1 brake",
    0x08: "M2 brake",
    0x09: "turned over",
    0x10: "ERROR1",
    0x11: "ERROR20L",
    0x12: "ERROR21",
    0x13: "ERROR22",
    0x14: "ERROR23",
    0x15: "ERROR24",
    0x16: "ERROR3",
    0x17: "ERROR4",
    0x18: "trapped",
    0x19: "ERROR20M",
    0x20: "I2C error",
    0x28: "ERROR20R",
    0x29: "NAV",
    0x30: "user stop",
    0x31: "VSLAM RGB",
    0x32: "same channel",
    0x33: "motor hardware",
    0x34: "VSLAM hardware",
    0x35: "path fail",
}

# The app labels 4 "Overcharged Battery"; a real MB 400 reports 4 while docked at 100 %.
# Heartbeat (0x84) byte 0, inferred from an MB 400 capture; the app ignores this payload.
HEARTBEAT_ACTIVITY = {
    0x00: "idle",
    0x01: "mowing",
    0x02: "returning",
    0x04: "docked",
    0x06: "edge cutting",
}

VOLTAGE_STATUS ={0: "normal", 1: "low", 2: "under voltage", 3: "full", 4: "overcharged (seen when docked at 100%)"}

DAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")

CMD_NAMES = {v: k.lower() for k, v in vars(Cmd).items() if isinstance(v, int)}


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def build_frame(cmd: int, payload: bytes = b"", variant: Variant = Variant.FF12) -> bytes:
    if variant is Variant.FF12:
        body = bytes([0x80, cmd]) + payload
    else:
        body = bytes([0x00, cmd]) + bytes(6) + payload
    frame = HEADER + bytes([len(body)]) + body
    return frame + bytes([checksum(frame)])


def build_abf0_keepalive() -> bytes:
    """Direct-mode heartbeat the app sends on ABF0 (C1=03, CMD=03, no MAC)."""
    frame = HEADER + bytes([0x02, 0x03, 0x03])
    return frame + bytes([checksum(frame)])


def split_frames(data: bytes) -> tuple[list[bytes], bytes]:
    """Split a byte stream into complete frames. Returns (frames, leftover)."""
    frames: list[bytes] = []
    buf = bytes(data)
    while True:
        start = buf.find(HEADER)
        if start < 0:
            # Keep a trailing 0x55 in case the header is split across notifications.
            return frames, buf[-1:] if buf.endswith(b"\x55") else b""
        buf = buf[start:]
        if len(buf) < 3:
            return frames, buf
        total = buf[2] + 4
        if len(buf) < total:
            return frames, buf
        frames.append(buf[:total])
        buf = buf[total:]


@dataclass
class Frame:
    raw: bytes
    c1: int
    cmd: int
    payload: bytes
    checksum_ok: bool
    mac: bytes = b""
    decoded: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        if self.c1 == 0x30:
            return "keepalive_reply"
        return CMD_NAMES.get(self.cmd, f"cmd_{self.cmd:02x}")


def parse_frame(raw: bytes) -> Frame:
    if len(raw) < 5 or raw[:2] != HEADER:
        raise ValueError(f"not a frame: {raw.hex()}")
    c1, cmd = raw[3], raw[4]
    payload = raw[5:-1]
    mac = b""
    if c1 == 0x00 and len(payload) >= 6:
        mac, payload = payload[:6], payload[6:]
    frame = Frame(
        raw=raw,
        c1=c1,
        cmd=cmd,
        payload=payload,
        checksum_ok=checksum(raw[:-1]) == raw[-1],
        mac=mac,
    )
    frame.decoded = decode_payload(frame)
    return frame


def _u16(b: bytes, i: int) -> int:
    return int.from_bytes(b[i : i + 2], "big")


def decode_payload(frame: Frame) -> dict:
    p = frame.payload
    cmd = frame.cmd
    try:
        if frame.c1 == 0x30:
            return {"interval_s": int.from_bytes(p, "big")} if p else {}
        if frame.c1 not in (0x80, 0x00):
            return {}
        if cmd == Cmd.NOTIFY_DISPLAY and p:
            return {"status_code": p[0], "status": DISPLAY_CODES.get(p[0], "unknown")}
        if cmd == Cmd.NOTIFY_ERROR and p:
            return {"error_code": p[0], "error": ERROR_CODES.get(p[0], "unknown")}
        if cmd == Cmd.GET_BATTERY and len(p) >= 6:
            return {
                "charging": p[0] == 1,
                # MB 400 reports 0x00cd = 205 when full on a 20 V pack, so units look like 0.1 V.
                "voltage_v": _u16(p, 1) / 10,
                "percent": p[3],
                "current_a": p[4] / 10,
                "voltage_status": VOLTAGE_STATUS.get(p[5], f"unknown({p[5]})"),
            }
        if cmd == Cmd.NOTIFY_HEARTBEAT and len(p) >= 3:
            # Not decoded by the app; meanings inferred from an MB 400 capture (see PROTOCOL.md).
            return {
                "activity": HEARTBEAT_ACTIVITY.get(p[0], f"unknown({p[0]})"),
                "byte1": p[1],  # 0 only while lifted
                # 1 during a panel-started cut, 0 docked and during scheduled/BLE-started cuts; meaning unknown.
                "byte2": p[2],
            }
        if cmd == Cmd.GET_FIRMWARE:
            return {"firmware": p.decode("ascii", "replace")}
        if cmd == Cmd.GET_SN:
            return {"serial_ascii": p.decode("ascii", "replace")}
        if cmd == Cmd.GET_PIN and len(p) >= 4:
            return {"pin": "".join(str(d) for d in p[:4])}
        if cmd == Cmd.GET_CUT_DAYS and p:
            return {"days": [DAYS[i] for i in range(7) if p[0] >> i & 1]}
        if cmd == Cmd.GET_SCHEDULE and len(p) >= 56:
            sched = {}
            for d in range(7):
                day = p[d * 8 : d * 8 + 8]
                slots = []
                for s in (0, 4):
                    sh, sm, eh, em = day[s : s + 4]
                    slot = f"{sh:02d}:{sm:02d}-{eh:02d}:{em:02d}"
                    # A single-period day repeats the period in both slots (seen on MB 400).
                    if (sh, sm) < (eh, em) and slot not in slots:
                        slots.append(slot)
                sched[DAYS[d]] = slots
            return {"schedule": sched}
        if cmd == Cmd.GET_DATE and len(p) >= 4:
            return {"date": f"{_u16(p, 0):04d}-{p[2]:02d}-{p[3]:02d}"}
        if cmd == Cmd.GET_TIME and len(p) >= 2:
            return {"time": f"{p[0]:02d}:{p[1]:02d}"}
        if cmd == Cmd.GET_HEALTH and len(p) >= 5:
            return {"work_hours": _u16(p, 0), "work_minutes": p[2], "charger_time": _u16(p, 3)}
        if cmd == Cmd.GET_WIDTH and p:
            return {"width_cm": p[0] * 10}
        if cmd == Cmd.GET_WORKING_TIME and p:
            # App label "Pause Mowing Time": 1 = mower stays docked, 0 = schedule runs normally.
            return {"pause_mowing": p[0] == 1}
        if cmd in (Cmd.GET_TRIMMING, Cmd.GET_RAIN_ON_OFF) and p:
            return {"enabled": p[0] == 1}
        if cmd in (Cmd.NOTIFY_WORK_TIME, Cmd.NOTIFY_BLADE, Cmd.NOTIFY_FRONT_COVER) and p:
            return {"active": int.from_bytes(p, "big") == 1}
        if cmd == Cmd.GET_SUNRISE and len(p) >= 7:
            return {
                "enabled": p[0],
                "delay_min": p[1],
                "early_min": p[2],
                "sunrise": f"{p[3]:02d}:{p[4]:02d}",
                "sunset": f"{p[5]:02d}:{p[6]:02d}",
            }
    except Exception as exc:  # decoding is best effort; keep the raw bytes
        return {"decode_error": str(exc)}
    return {}
