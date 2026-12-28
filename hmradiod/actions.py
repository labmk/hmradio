"""One tool layer for the bot's commands, the model and later hmobile.

Every function validates its arguments and returns a short plain-text reply built from what
the radio did, never from what was asked.
"""
import asyncio
import logging

import httpx

from . import alarm as alarm_mod, system
from . import version

log = logging.getLogger("hmradio.actions")

RADIO_BROWSER = "https://all.api.radio-browser.info/json/stations/search"


class Refused(ValueError):
    pass


def beeps(rate: int = 22050) -> bytes:
    """Four short 880 Hz beeps and a pause, four seconds, as a WAV file."""
    import io
    import math
    import struct
    import wave
    frames = bytearray()
    for i in range(rate * 4):
        t = i / rate
        k = t % 2.0
        on = k < 1.0 and (k % 0.25) < 0.13
        v = int(12000 * math.sin(2 * math.pi * 880 * t)) if on else 0
        frames += struct.pack("<h", v)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return buf.getvalue()


class Actions:
    SETTLE = 15  # seconds a station gets to start sounding before the alarm tries the next
    ATTEMPTS = 3  # station tries before the fallback track
    RAMP_START, RAMP_STEP, RAMP_EVERY = 10, 10, 60  # the alarm's volume: from 10, +10 a minute

    def __init__(self, radio, store, alarm, mpd, tone_path=None):
        self.radio, self.store, self.alarm, self.mpd = radio, store, alarm, mpd
        self.tone_path = tone_path
        self.podcasts = None  # set by the app

    # ---------- playback ----------
    def now_playing(self) -> str:
        s = self.radio.state()
        if not s.get("source") or not (s.get("title") or s.get("station")):
            return "Nothing is playing."
        head = s.get("station") or s["source"].capitalize()
        what = " · ".join(x for x in (s.get("title"), s.get("artist")) if x)
        state = "" if s.get("playing") else " (paused)"
        vol = f", volume {s['volume']}" if s.get("volume") is not None else ""
        return f"{head}: {what or 'playing'}{state}{vol}"

    def _match_station(self, name: str):
        n = name.strip().casefold()
        st = self.store.stations()
        for s in st:
            if s["name"].casefold() == n:
                return s
        hits = [s for s in st if n in s["name"].casefold()]
        return hits[0] if len(hits) == 1 else None

    async def play_station(self, name: str, by: str = "telegram") -> str:
        """A saved station by name; falls back to the station directory."""
        if not isinstance(name, str) or not name.strip():
            raise Refused("which station?")
        s = self._match_station(name)
        if s:
            await self.radio.play_station(self.store.station(s["id"]), by=by)
            return f"Playing {s['name']}."
        return await self.search_and_play_radio(name, by)

    async def search_and_play_radio(self, query: str, by: str = "telegram") -> str:
        if not isinstance(query, str) or len(query.strip()) < 2:
            raise Refused("search for at least two letters")
        try:
            async with httpx.AsyncClient(timeout=8, headers={"User-Agent": f"HMRadio/{version()}"}) as c:
                r = await c.get(RADIO_BROWSER, params={"name": query.strip(), "limit": 5, "hidebroken": "true",
                                                       "order": "clickcount", "reverse": "true"})
                r.raise_for_status()
                rows = [x for x in r.json() if x.get("url_resolved") or x.get("url")]
        except (httpx.HTTPError, ValueError):
            return "The station directory is not reachable."
        if not rows:
            return f"No station found for “{query.strip()}”."
        x = rows[0]
        st = {"id": None, "name": x.get("name", "").strip() or query, "favicon": x.get("favicon", ""),
              "url": x.get("url_resolved") or x["url"]}
        await self.radio.play_station(st, by=by)
        return f"Playing {st['name']} (from the station directory)."

    async def play_library(self, query: str, by: str = "telegram") -> str:
        if not isinstance(query, str) or len(query.strip()) < 2:
            raise Refused("search for at least two letters")
        items = await self.mpd.items("search", "any", query.strip(), "window", "0:200", start=("file",))
        uris = [i["file"] for i in items if i.get("file")]
        if not uris:
            return f"Nothing in the music library matches “{query.strip()}”."
        await self.radio.play_uris(uris, by=by)
        return f"Playing {len(uris)} tracks matching “{query.strip()}”."

    async def play_podcast(self, name: str, by: str = "telegram") -> str:
        """The newest episode of a followed podcast."""
        if not isinstance(name, str) or not name.strip():
            raise Refused("which podcast?")
        if not getattr(self, "podcasts", None):
            return "Podcasts are not available."
        return await self.podcasts.play_latest(name, by=by)

    async def control(self, action: str, by: str = "telegram") -> str:
        if action not in ("play", "pause", "next", "prev", "stop"):
            raise Refused("play, pause, next, prev or stop")
        await self.radio.control(action, by=by)
        return {"play": "Playing.", "pause": "Paused.", "stop": "Stopped."}.get(action) or self.now_playing()

    async def set_volume(self, level, by: str = "telegram") -> str:
        if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 100:
            raise Refused("volume: 0 to 100")
        await self.radio.set_volume(level, by=by)
        return f"Volume {self.radio.vol}."

    # ---------- the alarm ----------
    def get_alarm(self) -> str:
        return self.alarm.view()["text"]

    def set_alarm(self, changes: dict) -> str:
        try:
            a = self.alarm.update(changes)
        except alarm_mod.Invalid as e:
            raise Refused(str(e)) from None
        return alarm_mod.describe(a)

    async def ring(self, a: dict):
        """Wake someone, whatever fails. Three tries at a station (the alarm's, else the last one,
        then the other saved ones), then the fallback track from the library, else a beeping tone,
        both on repeat; the speaker tone only when MPD plays nothing at all. The volume starts at
        RAMP_START and climbs by RAMP_STEP every minute to the alarm's volume."""
        saved = [r["id"] for r in self.store.stations()]
        first = a.get("station") or (self.store.get("last_station") or {}).get("id")
        order = ([first] if first in saved else []) + [i for i in saved if i != first]
        tries = (order * self.ATTEMPTS)[:self.ATTEMPTS]
        target = int(a.get("volume", 30))
        await self.radio.set_volume(min(self.RAMP_START, target), by="alarm")
        for sid in tries:
            try:
                await self.radio.play_station(self.store.station(sid), by="alarm")
                if await self._sounding():
                    self.radio.ramp(self.RAMP_START, target, self.RAMP_STEP, self.RAMP_EVERY)
                    return
            except Exception as e:  # noqa: BLE001 - try the next one
                log.warning("alarm: station %s failed: %s", sid, e)
        for uri in [u for u in (a.get("fallback"), self.tone_uri()) if u]:
            log.warning("alarm: no station played, playing %s", uri)
            try:
                await self.radio.play_loop(uri, by="alarm fallback")
                if await self._sounding():
                    self.radio.ramp(self.RAMP_START, target, self.RAMP_STEP, self.RAMP_EVERY)
                    return
            except Exception as e:  # noqa: BLE001 - the next fallback
                log.warning("alarm: fallback %s failed: %s", uri, e)
        log.warning("alarm: MPD plays nothing, sounding the speaker tone")
        await self.radio.set_volume(target, by="alarm")
        await system.run(["speaker-test", "-D", "hmradio", "-c", "2", "-t", "sine", "-f", "880", "-l", "4"], timeout=40)

    def tone_uri(self) -> str | None:
        """A beeping tone MPD can loop, written once next to the radio's state."""
        if not self.tone_path:
            return None
        try:
            if not self.tone_path.exists():
                self.tone_path.write_bytes(beeps())
                self.tone_path.chmod(0o644)
            return "file://" + str(self.tone_path)
        except OSError as e:
            log.warning("alarm tone: %s", e)
            return None

    async def _sounding(self) -> bool:
        for _ in range(self.SETTLE):
            await asyncio.sleep(1)
            st = await self.mpd.one("status")
            if st.get("state") == "play" and float(st.get("elapsed", 0) or 0) > 0:
                return True
        return False
