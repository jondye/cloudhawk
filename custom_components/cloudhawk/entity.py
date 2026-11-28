"""Base entity for the CloudHawk mower."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import CloudHawkCoordinator


class CloudHawkEntity(CoordinatorEntity[CloudHawkCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: CloudHawkCoordinator, key: str) -> None:
        super().__init__(coordinator)
        mower = coordinator.mower
        self._attr_unique_id = f"{mower.address}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mower.address)},
            connections={(CONNECTION_BLUETOOTH, mower.address)},
            name=mower.name,
            manufacturer=MANUFACTURER,
            model="CloudHawk robotic mower",
            sw_version=mower.state.firmware,
            serial_number=mower.state.serial,
        )

    @property
    def mower(self):
        return self.coordinator.mower
