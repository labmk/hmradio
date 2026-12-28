"""The radio as one media player: transport, volume, stations as sources and in the browser."""
from __future__ import annotations

from typing import Any

from homeassistant.components.media_player import (
    BrowseMedia,
    MediaClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature as F,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import HMRadioEntity

STATION = "station:"
SOURCES = {"radio": "Radio", "library": "Music", "podcast": "Podcast", "catalogue": "Free music",
           "spotify": "Spotify", "airplay": "AirPlay"}


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([HMRadioPlayer(entry.runtime_data)])


class HMRadioPlayer(HMRadioEntity, MediaPlayerEntity):
    _attr_name = None
    _attr_media_image_remotely_accessible = False
    _attr_supported_features = (F.PLAY | F.PAUSE | F.STOP | F.NEXT_TRACK | F.PREVIOUS_TRACK | F.VOLUME_SET
                                | F.VOLUME_STEP | F.SELECT_SOURCE | F.PLAY_MEDIA | F.BROWSE_MEDIA)

    # ---- state ----
    @property
    def state(self) -> MediaPlayerState:
        if not self._s.get("source"):
            return MediaPlayerState.IDLE
        return MediaPlayerState.PLAYING if self._s.get("playing") else MediaPlayerState.PAUSED

    @property
    def volume_level(self) -> float:
        return (self._s.get("volume") or 0) / 100

    @property
    def media_content_type(self) -> MediaType:
        return MediaType.CHANNEL if self._s.get("source") == "radio" else MediaType.MUSIC

    @property
    def media_title(self) -> str | None:
        return self._s.get("title") or self._s.get("station") or None

    @property
    def media_artist(self) -> str | None:
        return self._s.get("artist") or None

    @property
    def media_album_name(self) -> str | None:
        return self._s.get("album") or None

    @property
    def media_channel(self) -> str | None:
        return self._s.get("station") or None

    @property
    def media_duration(self) -> float | None:
        return self._s.get("duration") or None

    @property
    def media_position(self) -> float | None:
        return self._s.get("elapsed") if self._s.get("duration") else None

    @property
    def media_position_updated_at(self):
        return self.coordinator.data["at"] if self._s.get("duration") else None

    @property
    def media_image_url(self) -> str | None:
        art = self._s.get("art") or ""
        return self.coordinator.client.base + art if art.startswith("/") else (art or None)

    async def async_get_media_image(self) -> tuple[bytes | None, str | None]:
        art = self._s.get("art") or ""
        if art.startswith("/"):  # on the radio: needs the token
            return await self.coordinator.client.bytes(art)
        return await super().async_get_media_image()

    @property
    def source(self) -> str | None:
        if self._s.get("source") == "radio":
            return self._s.get("station") or None
        return SOURCES.get(self._s.get("source") or "")

    @property
    def source_list(self) -> list[str]:
        return [s["name"] for s in self.coordinator.data["stations"]]

    # ---- commands ----
    async def _do(self, coro) -> None:
        state = await self._send(coro)
        if isinstance(state, dict) and "source" in state:
            self.coordinator.push(state)

    async def async_media_play(self) -> None:
        await self._do(self.coordinator.client.player("play"))

    async def async_media_pause(self) -> None:
        await self._do(self.coordinator.client.player("pause"))

    async def async_media_stop(self) -> None:
        await self._do(self.coordinator.client.player("stop"))

    async def async_media_next_track(self) -> None:
        await self._do(self.coordinator.client.player("next"))

    async def async_media_previous_track(self) -> None:
        await self._do(self.coordinator.client.player("prev"))

    async def async_set_volume_level(self, volume: float) -> None:
        await self._do(self.coordinator.client.volume(round(volume * 100)))
        await self.coordinator.async_request_refresh()

    def _station(self, key: str) -> dict:
        for s in self.coordinator.data["stations"]:
            if key in (s["name"], f"{STATION}{s['id']}", str(s["id"])):
                return s
        raise ServiceValidationError(f"No saved station {key}")

    async def async_select_source(self, source: str) -> None:
        await self._do(self.coordinator.client.play_station(self._station(source)["id"]))

    async def async_play_media(self, media_type: MediaType | str, media_id: str, **kwargs: Any) -> None:
        await self._do(self.coordinator.client.play_station(self._station(media_id)["id"]))

    async def async_browse_media(self, media_content_type=None, media_content_id=None) -> BrowseMedia:
        await self.coordinator.refresh_stations()
        base = self.coordinator.client.base
        kids = [BrowseMedia(media_class=MediaClass.CHANNEL, media_content_id=f"{STATION}{s['id']}",
                            media_content_type=MediaType.CHANNEL, title=s["name"], can_play=True, can_expand=False,
                            thumbnail=(base + s["favicon"]) if s.get("favicon", "").startswith("/") else (s.get("favicon") or None))
                for s in self.coordinator.data["stations"]]
        return BrowseMedia(media_class=MediaClass.DIRECTORY, media_content_id="stations",
                           media_content_type=MediaType.CHANNELS, title="Stations", can_play=False, can_expand=True,
                           children=kids, children_media_class=MediaClass.CHANNEL)
