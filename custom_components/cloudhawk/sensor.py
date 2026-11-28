"""Sensors: battery, status, activity, error, mowing time, schedule, firmware."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfElectricPotential, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import CloudHawkConfigEntry, format_schedule
from .entity import CloudHawkEntity
from .mower import MowerState
from .protocol import HEARTBEAT_ACTIVITY


@dataclass(frozen=True, kw_only=True)
class CloudHawkSensorDescription(SensorEntityDescription):
    value_fn: Callable[[MowerState], Any]
    attrs_fn: Callable[[MowerState], dict] | None = None


def _activity(state: MowerState) -> str | None:
    if not state.heartbeat:
        return None
    return HEARTBEAT_ACTIVITY.get(state.heartbeat[0], f"unknown ({state.heartbeat[0]})")


def _mowing_hours(state: MowerState) -> float | None:
    if state.work_hours is None:
        return None
    return round(state.work_hours + (state.work_minutes or 0) / 60, 2)


SENSORS: tuple[CloudHawkSensorDescription, ...] = (
    CloudHawkSensorDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.battery_percent,
    ),
    CloudHawkSensorDescription(
        key="battery_voltage",
        translation_key="battery_voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.battery_voltage,
    ),
    CloudHawkSensorDescription(
        key="status",
        translation_key="status",
        value_fn=lambda s: s.status,
        attrs_fn=lambda s: {"code": s.status_code},
    ),
    CloudHawkSensorDescription(
        key="activity",
        translation_key="activity",
        value_fn=_activity,
        attrs_fn=lambda s: {"heartbeat": list(s.heartbeat) if s.heartbeat else None},
    ),
    CloudHawkSensorDescription(
        key="error",
        translation_key="error",
        value_fn=lambda s: s.error,
        attrs_fn=lambda s: {"code": s.error_code},
    ),
    CloudHawkSensorDescription(
        key="mowing_time",
        translation_key="mowing_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=_mowing_hours,
    ),
    CloudHawkSensorDescription(
        key="schedule",
        translation_key="schedule",
        value_fn=lambda s: format_schedule(s.schedule) if s.schedule else None,
        attrs_fn=lambda s: {"days": s.schedule, "cut_days": s.cut_days},
    ),
    CloudHawkSensorDescription(
        key="mower_clock",
        translation_key="mower_clock",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.clock.strftime("%Y-%m-%d %H:%M") if s.clock else None,
    ),
    CloudHawkSensorDescription(
        key="firmware",
        translation_key="firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.firmware,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: CloudHawkConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(CloudHawkSensor(coordinator, description) for description in SENSORS)


class CloudHawkSensor(CloudHawkEntity, SensorEntity):
    entity_description: CloudHawkSensorDescription

    def __init__(self, coordinator, description: CloudHawkSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.mower.state)

    @property
    def extra_state_attributes(self) -> dict | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.mower.state)
