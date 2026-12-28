"""What every entity of the radio shares: its device, its state and how a command is sent."""
from __future__ import annotations

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import AuthFailed, CannotConnect
from .const import DOMAIN
from .coordinator import HMRadioCoordinator


class HMRadioEntity(CoordinatorEntity[HMRadioCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: HMRadioCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self.radio_id = entry.unique_id or entry.entry_id
        self._attr_unique_id = self.radio_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.radio_id)}, name=entry.title, manufacturer="HMRadio",
            model="HMRadio", sw_version=coordinator.data.get("version"), configuration_url=coordinator.client.base)

    @property
    def _s(self) -> dict:
        return self.coordinator.data["state"]

    async def _send(self, coro):
        try:
            return await coro
        except AuthFailed as e:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError("The radio refused the token.") from e
        except CannotConnect as e:
            raise HomeAssistantError(f"The radio did not answer: {e}") from e


class HMRadioAlarmEntity(HMRadioEntity):
    """One part of the radio's one alarm. A radio too old to tell its alarm leaves it unavailable."""

    def __init__(self, coordinator: HMRadioCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{self.radio_id}_{key}"

    @property
    def _alarm(self) -> dict:
        return self._s.get("alarm") or {}

    @property
    def available(self) -> bool:
        return super().available and bool(self._alarm)

    async def _set(self, **changes) -> None:
        alarm = await self._send(self.coordinator.client.set_alarm(changes))
        self.coordinator.push({**self._s, "alarm": alarm})
