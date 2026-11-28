import unittest

from cloudhawk_protocol import (
    Cmd,
    Variant,
    build_abf0_keepalive,
    build_frame,
    parse_frame,
    split_frames,
)


def h(s: str) -> bytes:
    return bytes.fromhex(s.replace(" ", ""))


def reply(cmd: int, payload: str) -> bytes:
    """Build a mower-style FF12 reply (same C1 as the request)."""
    return build_frame(cmd, h(payload))


class BuildTests(unittest.TestCase):
    def test_ff12_examples_from_protocol_md(self):
        self.assertEqual(build_frame(Cmd.START), h("55 AA 02 80 05 86"))
        self.assertEqual(build_frame(Cmd.CHARGE), h("55 AA 02 80 06 87"))
        self.assertEqual(build_frame(Cmd.STOP), h("55 AA 02 80 29 AA"))
        self.assertEqual(build_frame(Cmd.GET_PIN), h("55 AA 02 80 03 84"))
        self.assertEqual(build_frame(Cmd.NOTIFY_HEARTBEAT), h("55 AA 02 80 84 05"))
        self.assertEqual(build_frame(Cmd.SET_CUT_DAYS, h("3E")), h("55 AA 03 80 12 3E D2"))

    def test_abf0_examples(self):
        self.assertEqual(build_frame(Cmd.START, variant=Variant.ABF0), h("55 AA 08 00 05 00 00 00 00 00 00 0C"))
        self.assertEqual(build_abf0_keepalive(), h("55 AA 02 03 03 07"))


class ParseTests(unittest.TestCase):
    def test_display_status(self):
        f = parse_frame(reply(Cmd.NOTIFY_DISPLAY, "0b"))
        self.assertTrue(f.checksum_ok)
        self.assertEqual(f.decoded["status"], "charging")

    def test_battery_real_mb400_frame(self):
        f = parse_frame(h("55aa0880830100cd64000440"))
        self.assertTrue(f.checksum_ok)
        self.assertEqual(f.decoded["charging"], True)
        self.assertEqual(f.decoded["voltage_v"], 20.5)
        self.assertEqual(f.decoded["percent"], 100)
        self.assertEqual(f.decoded["current_a"], 0.0)

    def test_real_mb400_schedule_duplicate_slot(self):
        f = parse_frame(h("55aa3a8070" + "0e101110" * 14 + "9b"))
        self.assertTrue(f.checksum_ok)
        self.assertEqual(f.decoded["schedule"]["Wed"], ["14:16-17:16"])

    def test_real_mb400_heartbeats(self):
        def hb(payload):
            return parse_frame(reply(Cmd.NOTIFY_HEARTBEAT, payload)).decoded

        self.assertEqual(hb("040100"), {"activity": "docked", "byte1": 1, "byte2": 0})
        self.assertEqual(hb("060101")["activity"], "edge cutting")
        self.assertEqual(hb("010101")["activity"], "mowing")
        self.assertEqual(hb("020101")["activity"], "returning")
        self.assertEqual(hb("060001")["byte1"], 0)

    def test_real_mb400_replies(self):
        self.assertEqual(parse_frame(h("55aa0380810b0e")).decoded["status"], "charging")
        self.assertEqual(parse_frame(h("55aa06801907ea0a15ae")).decoded["date"], "2026-10-21")
        self.assertEqual(parse_frame(h("55aa04801b1324d5")).decoded["time"], "19:36")
        fw = parse_frame(h("55aa188001524d2056362e30315f3230323128323530393038294261"))
        self.assertEqual(fw.decoded["firmware"], "RM V6.01_2021(250908)B")

    def test_schedule(self):
        payload = "09000c0000000000" + "0000000000000000" * 6
        f = parse_frame(reply(Cmd.GET_SCHEDULE, payload))
        self.assertEqual(f.decoded["schedule"]["Sun"], ["09:00-12:00"])
        self.assertEqual(f.decoded["schedule"]["Mon"], [])

    def test_cut_days_and_pin(self):
        self.assertEqual(parse_frame(reply(Cmd.GET_CUT_DAYS, "3e")).decoded["days"], ["Mon", "Tue", "Wed", "Thu", "Fri"])
        self.assertEqual(parse_frame(reply(Cmd.GET_PIN, "01020304")).decoded["pin"], "1234")

    def test_abf0_mac_is_stripped(self):
        f = parse_frame(build_frame(Cmd.NOTIFY_DISPLAY, h("0c"), Variant.ABF0))
        self.assertEqual(f.payload, h("0c"))
        self.assertEqual(f.decoded["status"], "cutting")

    def test_keepalive_reply(self):
        raw = h("55 AA 03 30 03 0a")
        raw += bytes([sum(raw) & 0xFF])
        f = parse_frame(raw)
        self.assertEqual(f.name, "keepalive_reply")
        self.assertEqual(f.decoded["interval_s"], 10)

    def test_bad_checksum_flagged(self):
        raw = bytearray(reply(Cmd.NOTIFY_DISPLAY, "0c"))
        raw[-1] ^= 0xFF
        self.assertFalse(parse_frame(bytes(raw)).checksum_ok)


class SplitTests(unittest.TestCase):
    def test_two_frames_in_one_notification(self):
        a, b = reply(Cmd.NOTIFY_DISPLAY, "0c"), reply(Cmd.NOTIFY_ERROR, "06")
        frames, rest = split_frames(a + b)
        self.assertEqual(frames, [a, b])
        self.assertEqual(rest, b"")

    def test_frame_split_across_notifications(self):
        a = reply(Cmd.GET_BATTERY, "01 6a 4e 57 0c 00")
        frames, rest = split_frames(a[:4])
        self.assertEqual(frames, [])
        frames, rest = split_frames(rest + a[4:])
        self.assertEqual(frames, [a])

    def test_garbage_is_skipped(self):
        a = reply(Cmd.NOTIFY_DISPLAY, "0c")
        frames, _ = split_frames(h("00 11 22") + a)
        self.assertEqual(frames, [a])


if __name__ == "__main__":
    unittest.main()
