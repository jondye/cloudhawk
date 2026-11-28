"""Switch: Pause Mowing Time (keeps the mower in the dock instead of following its schedule)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import CloudHawkConfigEntry
from .entity import CloudHawkEntity
from .mower import MowerError


async def async_setup_entry(
    hass: HomeAssistant, entry: CloudHawkConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([PauseMowingSwitch(entry.runtime_data)])


class PauseMowingSwitch(CloudHawkEntity, SwitchEntity):
    _attr_translation_key = "pause_mowing"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "pause_mowing")

    @property
    def is_on(self) -> bool | None:
        return self.mower.state.pause

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)

    async def _set(self, pause: bool) -> None:
        try:
            await self.coordinator.async_set_pause(pause)
        except MowerError as err:
            raise HomeAssistantError(str(err)) from err
