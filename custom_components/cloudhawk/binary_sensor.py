"""Binary sensors: charging, connected."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import CloudHawkConfigEntry
from .entity import CloudHawkEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: CloudHawkConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([ChargingSensor(coordinator), ConnectedSensor(coordinator)])


class ChargingSensor(CloudHawkEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "charging")

    @property
    def is_on(self) -> bool | None:
        return self.mower.state.charging


class ConnectedSensor(CloudHawkEntity, BinarySensorEntity):
    """Whether the BLE link is up right now (it drops while the mower mows out of range)."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "connected")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.mower.is_connected
