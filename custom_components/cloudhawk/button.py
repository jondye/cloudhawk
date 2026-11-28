"""Buttons: dock and stay, resume schedule, edge cut, spiral cut, sync clock."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import EVENT_COMMAND_RESULT
from .coordinator import CloudHawkConfigEntry, CloudHawkCoordinator
from .entity import CloudHawkEntity
from .mower import MowerError


async def _dock_and_stay(coordinator: CloudHawkCoordinator) -> None:
    # Home alone does not stick inside a schedule window: the mower leaves again within minutes.
    await coordinator.async_set_pause(True)
    await coordinator.mower.dock()


async def _resume_schedule(coordinator: CloudHawkCoordinator) -> None:
    await coordinator.async_set_pause(False)


def _reply_runner(name: str, method: str, ok_codes: set[int]) -> Callable[[CloudHawkCoordinator], Awaitable[None]]:
    async def run(coordinator: CloudHawkCoordinator) -> None:
        code, text = await getattr(coordinator.mower, method)()
        coordinator.hass.bus.async_fire(
            EVENT_COMMAND_RESULT,
            {"address": coordinator.mower.address, "command": name, "code": code, "result": text},
        )
        if code not in ok_codes:
            raise HomeAssistantError(f"{name.replace('_', ' ').capitalize()} refused: {text}")

    return run


@dataclass(frozen=True, kw_only=True)
class CloudHawkButtonDescription(ButtonEntityDescription):
    press_fn: Callable[[CloudHawkCoordinator], Awaitable[None]]


BUTTONS: tuple[CloudHawkButtonDescription, ...] = (
    CloudHawkButtonDescription(key="dock_and_stay", translation_key="dock_and_stay", press_fn=_dock_and_stay),
    CloudHawkButtonDescription(key="resume_schedule", translation_key="resume_schedule", press_fn=_resume_schedule),
    CloudHawkButtonDescription(
        key="edge_cut", translation_key="edge_cut", press_fn=_reply_runner("edge_cut", "edge_cut", {1})
    ),
    CloudHawkButtonDescription(
        key="spiral_cut", translation_key="spiral_cut", press_fn=_reply_runner("spiral_cut", "spiral_cut", {1, 3})
    ),
    CloudHawkButtonDescription(
        key="sync_clock",
        translation_key="sync_clock",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda coordinator: coordinator.async_sync_clock(),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: CloudHawkConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(CloudHawkButton(coordinator, description) for description in BUTTONS)


class CloudHawkButton(CloudHawkEntity, ButtonEntity):
    entity_description: CloudHawkButtonDescription

    def __init__(self, coordinator, description: CloudHawkButtonDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        try:
            await self.entity_description.press_fn(self.coordinator)
        except MowerError as err:
            raise HomeAssistantError(str(err)) from err
