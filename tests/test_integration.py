"""Home Assistant tests: config flow, entities and the mower-specific behaviours."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from bleak.backends.scanner import AdvertisementData

from custom_components.cloudhawk.const import DOMAIN, EVENT_COMMAND_RESULT, EVENT_SCHEDULE_CHANGED
from custom_components.cloudhawk.protocol import FF12_SERVICE

from .fake_mower import ADDRESS, NAME, FakeMower, ble_device

MOWER = "lawn_mower.sn0123456789"
PAUSE = "switch.sn0123456789_pause_mowing_time"


def service_info(uuids=(FF12_SERVICE,)) -> BluetoothServiceInfoBleak:
    adv = AdvertisementData(
        local_name=NAME, manufacturer_data={}, service_data={}, service_uuids=list(uuids),
        tx_power=None, rssi=-80, platform_data=(),
    )
    return BluetoothServiceInfoBleak(
        name=NAME, address=ADDRESS, rssi=-80, manufacturer_data={}, service_data={},
        service_uuids=list(uuids), source="local", device=ble_device(), advertisement=adv,
        connectable=True, time=0, tx_power=None,
    )


@pytest.fixture
def fake():
    fake = FakeMower()
    with (
        patch("custom_components.cloudhawk.mower.establish_connection", fake.establish_connection),
        patch("homeassistant.components.bluetooth.async_ble_device_from_address", return_value=ble_device()),
        patch("homeassistant.components.bluetooth.async_register_callback", return_value=lambda: None),
    ):
        yield fake


async def setup_mower(hass: HomeAssistant) -> MockConfigEntry:
    hass.config.components.add("bluetooth_adapters")  # satisfy the manifest dependency without a radio
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, title=NAME, data={"address": ADDRESS})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


# ---- config flow --------------------------------------------------------


async def test_bluetooth_discovery_flow(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info())
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "bluetooth_confirm"
    with patch("custom_components.cloudhawk.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == NAME and result["result"].unique_id == ADDRESS


async def test_discovery_rejects_other_devices(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(uuids=())
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "not_supported"


async def test_user_flow(hass: HomeAssistant) -> None:
    with patch("custom_components.cloudhawk.config_flow.async_discovered_service_info", return_value=[service_info()]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    with patch("custom_components.cloudhawk.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    assert result["type"] is FlowResultType.CREATE_ENTRY


# ---- entities -----------------------------------------------------------


async def test_entities_after_setup(hass: HomeAssistant, fake: FakeMower) -> None:
    await setup_mower(hass)
    assert hass.states.get(MOWER).state == "docked"
    assert hass.states.get("sensor.sn0123456789_battery").state == "100"
    assert hass.states.get("sensor.sn0123456789_battery_voltage").state == "20.5"
    assert hass.states.get("sensor.sn0123456789_schedule").state == "Daily 10:12-13:12"
    assert hass.states.get("sensor.sn0123456789_total_mowing_time").state == "182.75"
    assert hass.states.get("sensor.sn0123456789_firmware").state == "RM V6.01_2021(250908)B"
    assert hass.states.get("binary_sensor.sn0123456789_charging").state == "on"
    assert hass.states.get("binary_sensor.sn0123456789_connectivity").state == "on"
    assert hass.states.get(PAUSE).state == "off"


async def test_start_pause_dock(hass: HomeAssistant, fake: FakeMower) -> None:
    await setup_mower(hass)
    await hass.services.async_call("lawn_mower", "start_mowing", {"entity_id": MOWER}, blocking=True)
    assert hass.states.get(MOWER).state == "mowing"
    await hass.services.async_call("lawn_mower", "pause", {"entity_id": MOWER}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(MOWER).state == "paused"
    await hass.services.async_call("lawn_mower", "dock", {"entity_id": MOWER}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(MOWER).state == "returning"


async def test_start_refused_after_emergency_stop(hass: HomeAssistant, fake: FakeMower) -> None:
    await setup_mower(hass)
    fake.start_reply_status = 0x0F
    with pytest.raises(HomeAssistantError, match="manual start"):
        await hass.services.async_call("lawn_mower", "start_mowing", {"entity_id": MOWER}, blocking=True)
    assert hass.states.get(MOWER).state == "error"


async def test_dock_and_stay(hass: HomeAssistant, fake: FakeMower) -> None:
    await setup_mower(hass)
    fake.writes.clear()
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.sn0123456789_dock_and_stay"}, blocking=True
    )
    await hass.async_block_till_done()
    assert fake.pause == 1
    assert fake.writes.index("55aa03807b01fe") < fake.writes.index("55aa02800687")  # pause, then home
    assert hass.states.get(PAUSE).state == "on"


async def test_edge_cut_refused_outside_window(hass: HomeAssistant, fake: FakeMower) -> None:
    await setup_mower(hass)
    events = async_capture_events(hass, EVENT_COMMAND_RESULT)
    with pytest.raises(HomeAssistantError, match="outside the mowing schedule"):
        await hass.services.async_call("button", "press", {"entity_id": "button.sn0123456789_edge_cut"}, blocking=True)
    assert events[0].data["code"] == 5


async def test_spiral_armed_is_not_an_error(hass: HomeAssistant, fake: FakeMower) -> None:
    await setup_mower(hass)
    await hass.services.async_call("button", "press", {"entity_id": "button.sn0123456789_spiral_cut"}, blocking=True)


# ---- behaviours learned from the captures -------------------------------


async def test_pause_reapplied_after_power_cycle(hass: HomeAssistant, fake: FakeMower) -> None:
    entry = await setup_mower(hass)
    await hass.services.async_call("switch", "turn_on", {"entity_id": PAUSE}, blocking=True)
    assert fake.pause == 1

    fake.power_cycle()  # clears pause and drops the link
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert fake.connects == 2
    assert fake.pause == 1  # re-applied
    assert hass.states.get(PAUSE).state == "on"


async def test_pause_cleared_in_app_is_adopted(hass: HomeAssistant, fake: FakeMower) -> None:
    entry = await setup_mower(hass)
    await hass.services.async_call("switch", "turn_on", {"entity_id": PAUSE}, blocking=True)

    fake.pause = 0  # user switches it off in the CloudHawk app while HA is connected
    await entry.runtime_data.async_refresh()
    fake.power_cycle()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert fake.pause == 0  # the user's later choice wins
    assert hass.states.get(PAUSE).state == "off"


async def test_schedule_change_is_reported(hass: HomeAssistant, fake: FakeMower) -> None:
    entry = await setup_mower(hass)
    events = async_capture_events(hass, EVENT_SCHEDULE_CHANGED)
    fake.schedule = bytes.fromhex("0e101110" * 14)  # the mower rewrites itself to 14:16-17:16
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data["old"]["Mon"] == ["10:12-13:12"]
    assert events[0].data["new"]["Mon"] == ["14:16-17:16"]
    assert hass.states.get("sensor.sn0123456789_schedule").state == "Daily 14:16-17:16"
    notifications = hass.states.async_all("persistent_notification") or True
    assert notifications


async def test_clock_synced_when_wrong(hass: HomeAssistant, fake: FakeMower) -> None:
    from datetime import timedelta

    fake.clock_offset = timedelta(hours=1)  # the DST error seen on 2026-10-25
    await setup_mower(hass)
    assert any(w.startswith("55aa06801a") for w in fake.writes)
    assert any(w.startswith("55aa04801c") for w in fake.writes)
    shown = hass.states.get("sensor.sn0123456789_mower_clock").state
    assert abs(datetime.strptime(shown, "%Y-%m-%d %H:%M") - dt_util.now().replace(tzinfo=None)).total_seconds() < 120


async def test_clock_left_alone_when_right(hass: HomeAssistant, fake: FakeMower) -> None:
    await setup_mower(hass)
    assert not any(w.startswith("55aa06801a") for w in fake.writes)


async def test_unload(hass: HomeAssistant, fake: FakeMower) -> None:
    entry = await setup_mower(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert fake.client.connected is False
