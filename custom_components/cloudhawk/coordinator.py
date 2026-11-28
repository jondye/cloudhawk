"""Coordinator: keeps the BLE link alive and turns mower state into entity updates."""

from __future__ import annotations

from datetime import timedelta
import logging
import time

from bleak.exc import BleakError
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    AVAILABILITY_GRACE_S,
    CLOCK_TOLERANCE_MIN,
    DOMAIN,
    EVENT_SCHEDULE_CHANGED,
    UPDATE_INTERVAL_S,
)
from .mower import CloudHawkMower, MowerError, MowerState

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1

type CloudHawkConfigEntry = ConfigEntry[CloudHawkCoordinator]


class CloudHawkCoordinator(DataUpdateCoordinator[MowerState]):
    """Polls settings every minute; pushed status/battery update entities immediately."""

    config_entry: CloudHawkConfigEntry

    def __init__(self, hass: HomeAssistant, entry: CloudHawkConfigEntry, mower: CloudHawkMower) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {mower.name}",
            update_interval=timedelta(seconds=UPDATE_INTERVAL_S),
        )
        self.mower = mower
        self.data = mower.state
        self._store: Store[dict] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        # desired_pause: what the user last chose (re-applied after a power cycle clears it)
        # schedule: last seen schedule bytes (hex), to detect the mower changing it by itself
        self._stored: dict = {}
        self._handled_generation = 0
        mower.register_callback(self._on_mower_update)

    async def async_load(self) -> None:
        self._stored = await self._store.async_load() or {}

    def _save(self) -> None:
        self._store.async_delay_save(lambda: self._stored, 1)

    @callback
    def _on_mower_update(self) -> None:
        # Pushed frames: refresh entities without resetting the poll timer
        # (async_set_updated_data would, and the 30 s pushes would then starve the poll).
        self.data = self.mower.state
        self.async_update_listeners()

    @property
    def desired_pause(self) -> bool | None:
        return self._stored.get("desired_pause")

    # ---- polling --------------------------------------------------------

    async def _async_update_data(self) -> MowerState:
        try:
            await self.mower.ensure_connected()
            if self.mower.connection_generation != self._handled_generation:
                self._handled_generation = self.mower.connection_generation
                await self._after_connect()
            else:
                await self.mower.refresh()
                self._adopt_pause()
                self._check_schedule()
        except (MowerError, BleakError, TimeoutError) as err:
            last_seen = self.mower.state.last_seen
            if last_seen is not None and time.monotonic() - last_seen < AVAILABILITY_GRACE_S:
                _LOGGER.debug("%s: update failed (%s); within grace period", self.mower.name, err)
                return self.mower.state
            raise UpdateFailed(f"Mower not reachable: {err}") from err
        return self.mower.state

    async def _after_connect(self) -> None:
        await self.mower.refresh()
        await self._sync_clock()
        await self._reapply_pause()
        self._check_schedule()

    async def _sync_clock(self, force: bool = False) -> None:
        clock = await self.mower.read_clock()
        now = dt_util.now().replace(tzinfo=None, second=0, microsecond=0)
        if clock is None:
            return
        diff_min = abs((clock - now).total_seconds()) / 60
        if force or diff_min > CLOCK_TOLERANCE_MIN:
            _LOGGER.info("%s: mower clock %s, HA %s; setting it", self.mower.name, clock, now)
            await self.mower.set_clock(now)
            await self.mower.read_clock()

    async def async_sync_clock(self) -> None:
        await self.mower.ensure_connected()
        await self._sync_clock(force=True)
        self.async_update_listeners()

    # ---- Pause Mowing Time ---------------------------------------------

    async def async_set_pause(self, pause: bool) -> None:
        await self.mower.set_pause(pause)
        self._stored["desired_pause"] = pause
        self._save()
        self.async_update_listeners()

    async def _reapply_pause(self) -> None:
        """A power cycle clears Pause Mowing Time; put it back if the user chose it."""
        actual = self.mower.state.pause
        if self.desired_pause and actual is False:
            _LOGGER.info("%s: Pause Mowing Time was cleared (power cycle?); re-applying", self.mower.name)
            await self.mower.set_pause(True)
        else:
            self._adopt_pause()

    def _adopt_pause(self) -> None:
        """A change made in the app or on the mower while connected becomes the new choice."""
        actual = self.mower.state.pause
        if actual is not None and actual != self.desired_pause:
            self._stored["desired_pause"] = actual
            self._save()

    # ---- schedule watch -------------------------------------------------

    def _check_schedule(self) -> None:
        raw = self.mower.state.schedule_raw
        if raw is None:
            return
        new_hex = raw.hex()
        old_hex = self._stored.get("schedule")
        if old_hex is not None and old_hex != new_hex:
            old = self._stored.get("schedule_decoded")
            new = self.mower.state.schedule
            _LOGGER.warning("%s: schedule changed from %s to %s", self.mower.name, old, new)
            self.hass.bus.async_fire(
                EVENT_SCHEDULE_CHANGED,
                {"address": self.mower.address, "old": old, "new": new, "old_raw": old_hex, "new_raw": new_hex},
            )
            persistent_notification.async_create(
                self.hass,
                f"The schedule on {self.mower.name} changed.\n\nBefore: {format_schedule(old)}\n\n"
                f"Now: {format_schedule(new)}",
                title="Mower schedule changed",
                notification_id=f"{DOMAIN}_{self.mower.address}_schedule",
            )
        if old_hex != new_hex:
            self._stored["schedule"] = new_hex
            self._stored["schedule_decoded"] = self.mower.state.schedule
            self._save()


def format_schedule(schedule: dict[str, list[str]] | None) -> str:
    """Compact text: 'Daily 10:12-13:12' or 'Mon 09:00-12:00; Tue -; ...'."""
    if not schedule:
        return "unknown"
    slots = {day: ", ".join(s) if s else "-" for day, s in schedule.items()}
    if len(set(slots.values())) == 1:
        return f"Daily {next(iter(slots.values()))}"
    return "; ".join(f"{day} {value}" for day, value in slots.items())
