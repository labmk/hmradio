"""The alarm's time."""
from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import HMRadioAlarmEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([AlarmTime(entry.runtime_data, "alarm_time")])


class AlarmTime(HMRadioAlarmEntity, TimeEntity):
    @property
    def native_value(self) -> time | None:
        return time(self._alarm["hour"], self._alarm["minute"]) if self._alarm else None

    async def async_set_value(self, value: time) -> None:
        """Moves the alarm; whether it is on stays as it was."""
        await self._set(hour=value.hour, minute=value.minute)
