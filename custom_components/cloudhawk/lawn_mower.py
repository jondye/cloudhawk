"""Lawn mower entity: start, pause, dock."""

from __future__ import annotations

from homeassistant.components.lawn_mower import (
    LawnMowerActivity,
    LawnMowerEntity,
    LawnMowerEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import CloudHawkConfigEntry
from .entity import CloudHawkEntity
from .mower import MowerError

# Status (0x81) codes seen on the MB 400 or defined by the app; anything else is an error state.
MOWING = {0x00, 0x0C, 0x38}  # 00 schedule/panel start, 38 BLE/instant start
RETURNING = {0x01}
DOCKED = {0x0B, 0x09, 0x39}  # charging, outside schedule, Pause Mowing Time
PAUSED = {0x0E, 0x08}  # standby, waiting


def activity_for(code: int | None) -> LawnMowerActivity | None:
    if code is None:
        return None
    if code in MOWING:
        return LawnMowerActivity.MOWING
    if code in RETURNING:
        return LawnMowerActivity.RETURNING
    if code in DOCKED:
        return LawnMowerActivity.DOCKED
    if code in PAUSED:
        return LawnMowerActivity.PAUSED
    return LawnMowerActivity.ERROR


async def async_setup_entry(
    hass: HomeAssistant, entry: CloudHawkConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([CloudHawkLawnMower(entry.runtime_data)])


class CloudHawkLawnMower(CloudHawkEntity, LawnMowerEntity):
    _attr_name = None  # the device name
    _attr_supported_features = (
        LawnMowerEntityFeature.START_MOWING | LawnMowerEntityFeature.PAUSE | LawnMowerEntityFeature.DOCK
    )

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "mower")

    @property
    def activity(self) -> LawnMowerActivity | None:
        state = self.mower.state
        if state.status_code is None and state.charging:
            # Status is only pushed every ~30 s; until then, charging means it is in the dock.
            return LawnMowerActivity.DOCKED
        return activity_for(state.status_code)

    @property
    def extra_state_attributes(self) -> dict:
        state = self.mower.state
        return {"status": state.status, "status_code": state.status_code}

    async def async_start_mowing(self) -> None:
        await _run(self.mower.start())

    async def async_pause(self) -> None:
        await _run(self.mower.stop())

    async def async_dock(self) -> None:
        await _run(self.mower.dock())


async def _run(coro) -> None:
    try:
        await coro
    except MowerError as err:
        raise HomeAssistantError(str(err)) from err
