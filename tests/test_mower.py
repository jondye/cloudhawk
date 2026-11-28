"""BLE client tests against the fake MB 400 (no Home Assistant needed)."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from custom_components.cloudhawk.mower import CloudHawkMower, MowerError
from custom_components.cloudhawk.protocol import Cmd, build_frame

from .fake_mower import FakeMower, ble_device


@pytest.fixture
def fake():
    fake = FakeMower()
    with patch("custom_components.cloudhawk.mower.establish_connection", fake.establish_connection):
        yield fake


async def _connected(fake) -> CloudHawkMower:
    mower = CloudHawkMower(ble_device())
    await mower.ensure_connected()
    return mower


async def test_refresh_reads_settings(fake):
    mower = await _connected(fake)
    await mower.refresh()
    s = mower.state
    assert s.battery_percent == 100 and s.charging is True and s.battery_voltage == 20.5
    assert s.pause is False
    assert s.schedule["Mon"] == ["10:12-13:12"]
    assert s.firmware == "RM V6.01_2021(250908)B"
    assert s.serial == "0123456789"
    assert s.work_hours == 182 and s.work_minutes == 45
    assert mower.connection_generation == 1


async def test_heartbeat_is_echoed(fake):
    mower = await _connected(fake)
    fake.client.push(build_frame(Cmd.NOTIFY_HEARTBEAT, bytes.fromhex("040100")))
    await asyncio.sleep(0.05)
    assert "55aa02808405" in fake.writes
    assert mower.state.heartbeat == (4, 1, 0)


async def test_two_frames_in_one_notification(fake):
    mower = await _connected(fake)
    fake.client.push(build_frame(Cmd.NOTIFY_DISPLAY, b"\x00") + build_frame(Cmd.NOTIFY_ERROR, b"\x06"))
    assert mower.state.status == "mowing"
    assert mower.state.error == "lifted"


async def test_start_ok(fake):
    mower = await _connected(fake)
    await mower.start()
    assert mower.state.status_code == 0x38


async def test_start_refused_after_emergency_stop(fake):
    fake.start_reply_status = 0x0F
    mower = await _connected(fake)
    with pytest.raises(MowerError, match="manual start"):
        await mower.start()


async def test_set_pause(fake):
    mower = await _connected(fake)
    await mower.set_pause(True)
    assert fake.pause == 1 and mower.state.pause is True
    assert "55aa03807b01fe" in fake.writes


async def test_edge_and_spiral_replies(fake):
    mower = await _connected(fake)
    code, text = await mower.edge_cut()
    assert code == 5 and "schedule" in text
    code, text = await mower.spiral_cut()
    assert code == 3 and text.startswith("armed")


async def test_incomplete_discovery_is_a_failed_connect(fake):
    fake.incomplete_discovery = True
    mower = CloudHawkMower(ble_device())
    with pytest.raises(MowerError, match="ff12"):
        await mower.ensure_connected()
    assert not mower.is_connected


async def test_reconnect_after_drop(fake):
    mower = await _connected(fake)
    fake.client.drop()
    assert not mower.is_connected and mower.state.connected is False
    await mower.refresh()  # reconnects on demand
    assert mower.is_connected and mower.connection_generation == 2
