"""When the alarm rings next, holidays already left out."""
from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import HMRadioAlarmEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([NextAlarm(entry.runtime_data, "next_alarm")])


class NextAlarm(HMRadioAlarmEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """The radio tells its own wall clock, which is the house's."""
        at = dt_util.parse_datetime(self._alarm.get("next") or "")
        return at.replace(tzinfo=dt_util.get_default_time_zone()) if at and at.tzinfo is None else at
