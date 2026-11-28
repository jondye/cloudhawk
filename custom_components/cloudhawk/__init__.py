"""The CloudHawk mower integration (Yard Force robotic mowers over Bluetooth LE)."""

from __future__ import annotations

import logging

from homeassistant.components import bluetooth
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady

from .coordinator import CloudHawkConfigEntry, CloudHawkCoordinator
from .mower import CloudHawkMower

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.LAWN_MOWER,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: CloudHawkConfigEntry) -> bool:
    address: str = entry.unique_id
    ble_device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if ble_device is None:
        raise ConfigEntryNotReady(f"Mower {address} not found; is a Bluetooth adapter or proxy in range?")

    mower = CloudHawkMower(ble_device, entry.title)
    coordinator = CloudHawkCoordinator(hass, entry, mower)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    @callback
    def _on_advertisement(service_info: bluetooth.BluetoothServiceInfoBleak, _change) -> None:
        # Keep the freshest route (adapter or proxy) and reconnect as soon as the mower is heard.
        mower.set_ble_device(service_info.device)
        if not mower.is_connected:
            hass.async_create_task(coordinator.async_request_refresh())

    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            _on_advertisement,
            bluetooth.BluetoothCallbackMatcher(address=address, connectable=True),
            bluetooth.BluetoothScanningMode.ACTIVE,
        )
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CloudHawkConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    coordinator: CloudHawkCoordinator | None = getattr(entry, "runtime_data", None)
    if unloaded and coordinator is not None:
        await coordinator.mower.disconnect()
    return unloaded
