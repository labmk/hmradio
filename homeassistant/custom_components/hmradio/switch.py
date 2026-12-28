"""The alarm's switches: on or off, quiet on holidays, and one for each weekday."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HMRadioCoordinator
from .entity import HMRadioAlarmEntity

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    c = entry.runtime_data
    async_add_entities([AlarmSwitch(c, "alarm", "enabled"), HolidaySwitch(c, "alarm_skip_holidays", "skip_holidays"),
                        *(DaySwitch(c, day) for day in range(7))])


class AlarmSwitch(HMRadioAlarmEntity, SwitchEntity):
    def __init__(self, coordinator: HMRadioCoordinator, key: str, field: str) -> None:
        super().__init__(coordinator, key)
        self.field = field

    @property
    def is_on(self) -> bool:
        return bool(self._alarm.get(self.field))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(**{self.field: True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(**{self.field: False})


class HolidaySwitch(AlarmSwitch):
    @property
    def extra_state_attributes(self) -> dict:
        """The holiday that takes the next ring, when there is one."""
        skipped = self._alarm.get("skipped") or {}
        return {"holiday": skipped.get("title"), "until": skipped.get("until")}


class DaySwitch(HMRadioAlarmEntity, SwitchEntity):
    """A weekday the alarm rings on. With none on it rings once, then switches itself off."""
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: HMRadioCoordinator, day: int) -> None:
        super().__init__(coordinator, f"alarm_{DAYS[day]}")
        self.day = day

    @property
    def is_on(self) -> bool:
        return self.day in self._alarm.get("days", [])

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(days=sorted({*self._alarm.get("days", []), self.day}))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(days=[d for d in self._alarm.get("days", []) if d != self.day])
