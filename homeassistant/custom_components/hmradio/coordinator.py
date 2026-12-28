"""State and stations: pushed over the event socket, polled as a safety net."""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AuthFailed, CannotConnect, HMRadioClient
from .const import DOMAIN, POLL_SECONDS

_LOGGER = logging.getLogger(__name__)


class HMRadioCoordinator(DataUpdateCoordinator[dict]):
    """data = {"state": {...}, "stations": [...], "version": str, "at": datetime}."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: HMRadioClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN,
                         update_interval=timedelta(seconds=POLL_SECONDS))
        self.client = client
        self.listener = None

    async def _async_update_data(self) -> dict:
        try:
            state = await self.client.state()
            stations = await self.client.stations()
            health = await self.client.health()
        except AuthFailed as e:
            raise ConfigEntryAuthFailed("the radio refused the token") from e
        except CannotConnect as e:
            raise UpdateFailed(str(e)) from e
        return {"state": state, "stations": stations, "version": health.get("version", ""), "at": dt_util.utcnow()}

    def push(self, state: dict) -> None:
        if self.data is None:
            return
        self.async_set_updated_data({**self.data, "state": state, "at": dt_util.utcnow()})

    def start_listening(self) -> None:
        def up(ok: bool) -> None:
            if ok:  # stations may have changed while the socket was down
                self.hass.async_create_task(self.async_request_refresh())
        self.listener = self.config_entry.async_create_background_task(
            self.hass, self.client.listen(self.push, up), f"{DOMAIN} events")

    async def refresh_stations(self) -> None:
        try:
            stations = await self.client.stations()
        except (AuthFailed, CannotConnect):
            return
        if self.data and stations != self.data["stations"]:
            self.async_set_updated_data({**self.data, "stations": stations})
