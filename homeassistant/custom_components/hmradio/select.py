"""The station the alarm plays."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import HMRadioAlarmEntity

LAST = "Last station played"


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([AlarmStation(entry.runtime_data, "alarm_station")])


class AlarmStation(HMRadioAlarmEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def _names(self) -> dict[str, int | None]:
        """Name to station id; of two stations with one name the first is meant."""
        out: dict[str, int | None] = {LAST: None}
        for s in self.coordinator.data["stations"]:
            out.setdefault(s["name"], s["id"])
        return out

    @property
    def options(self) -> list[str]:
        return list(self._names)

    @property
    def current_option(self) -> str | None:
        sid = self._alarm.get("station")
        return next((n for n, i in self._names.items() if i == sid), None)

    async def async_select_option(self, option: str) -> None:
        await self._set(station=self._names[option])
