"""The radio: one source at a time, its state, and the controls."""
import asyncio
import logging
import time

from .mpdclient import MPD, MPDError

log = logging.getLogger("hmradio")

MPD_SOURCES = ("radio", "library", "podcast", "catalogue")
AUTOSTART_WINDOW = 120  # seconds of MPD uptime in which a play nobody asked for is a restore
UNMUTE_LEVEL = 20  # when the volume was turned down to 0 by hand, not muted
CAUSE_TTL = 30  # seconds a stated cause waits for the change it explains


def split_icy(title: str) -> tuple[str, str]:
    """A stream's 'Artist - Title' into (artist, title)."""
    if " - " in title:
        a, t = title.split(" - ", 1)
        return a.strip(), t.strip()
    return "", title


class Radio:
    def __init__(self, store, settings, volume, helper, mpd: MPD, spotify=None, airplay=None):
        self.store, self.settings, self.volume, self.helper = store, settings, volume, helper
        self.mpd, self.spotify, self.airplay = mpd, spotify, airplay
        self.source = store.get("last_source")
        self.station = store.get("last_station")  # {id, name, favicon, url} while radio plays; id None when not saved
        self.episode = store.get("last_episode")  # {id, title, show, image, duration} while a podcast plays
        self.items = store.get("last_items") or []  # the free-catalogue queue: [{title, artist, album, art, duration, catalogue}]
        self.meta = {"playing": False, "title": "", "artist": "", "album": "", "art": "",
                     "elapsed": 0.0, "duration": 0.0}
        self.vol = None
        self._vol_lock = asyncio.Lock()  # a fast knob: each step starts from the one before
        self.airplay_art = b""
        self.airplay_art_n = 0
        self.listeners: set[asyncio.Queue] = set()
        self.alarm = None  # callable: the alarm as the API shows it, part of the state
        self.on_change = []  # callables(state), e.g. the display
        self._last = None
        self.tasks = []
        self._cause = (None, 0.0)  # (who asked, when): the next history entry's cause
        self._item = None  # what the last "play" history entry was about
        self._item_row = (None, 0.0)  # its row and when, to fill in metadata that comes late
        self._was_playing = False
        self._ramp = None  # the alarm's volume ramp
        self._looping = False  # MPD repeats one file (the alarm's fallback)
        self.airplay_sender = ""

    # ---------- state ----------
    def state(self) -> dict:
        return {"source": self.source, **self.meta,
                "station": (self.station or {}).get("name", "") if self.source == "radio" else "",
                "episode": (self.episode or {}).get("id") if self.source == "podcast" else None,
                "volume": self.vol, "name": self.settings.get("name"),
                **({"alarm": self.alarm()} if self.alarm else {}),
                "sources": {"spotify": {"available": bool(self.spotify and self.spotify.available)},
                            "airplay": {"available": bool(self.airplay and self.airplay.available)}}}

    def emit(self):
        s = self.state()
        if s == self._last:
            return
        self._last = s
        try:
            self._history(s)
        except Exception as e:  # noqa: BLE001 - history never stops playback
            log.warning("history: %s", e)
        for q in list(self.listeners):
            if q.qsize() < 20:
                q.put_nowait(s)
        for f in self.on_change:
            f(s)

    # ---------- history ----------
    def cause(self, by: str | None):
        """Who asked for the next change: web, button, telegram, assistant, alarm."""
        if by:
            self._cause = (by, time.monotonic())

    def _take_cause(self, default: str) -> str:
        by, at = self._cause
        self._cause = (None, 0.0)
        return by if by and time.monotonic() - at < CAUSE_TTL else default

    def _cause_fresh(self) -> bool:
        by, at = self._cause
        return bool(by) and time.monotonic() - at < CAUSE_TTL

    def _history(self, s: dict):
        src = s.get("source") or ""
        playing = bool(s.get("playing")) and bool(src)
        item = (src, s.get("title") or "", s.get("artist") or "", s.get("station") or "")
        now = time.time()
        if playing and item != self._item:
            row, at = self._item_row
            prev = self._item
            # Metadata that arrives a moment after the start fills the same entry.
            if (row and prev and prev[0] == src and not (prev[1] or prev[3]) and now - at < 15):
                self.store.update_history(row, title=item[1], artist=item[2], station=item[3])
                self._item = item
                return
            same_src = self._was_playing and prev and prev[0] == src
            default = {"spotify": "Spotify app",
                       "airplay": "AirPlay" + (f": {self.airplay_sender}" if self.airplay_sender else "")
                       }.get(src, "track change" if same_src else "started by MPD")
            rid = self.store.add_history(now, "play", src, item[1], item[2], item[3], self._take_cause(default))
            self._item, self._item_row = item, (rid, now)
        elif not playing and self._was_playing and self._item:
            default = {"spotify": "Spotify app", "airplay": "AirPlay"}.get(self._item[0], "player")
            self.store.add_history(now, "stop", self._item[0], self._item[1], self._item[2], self._item[3],
                                   self._take_cause(default))
            self._item = None
        self._was_playing = playing

    # ---------- the alarm's volume ramp ----------
    def ramp(self, start: int, target: int, step: int = 10, every: float = 60):
        """Volume from `start` up by `step` every `every` seconds to `target`; any other volume
        change, a pause or another source ends it."""
        self.stop_ramp()
        self._ramp = asyncio.get_running_loop().create_task(self._ramp_run(start, target, step, every))

    async def _ramp_run(self, start, target, step, every):
        level = min(start, target)
        await self.set_volume(level, by="alarm")
        while level < target:
            await asyncio.sleep(every)
            level = min(target, level + step)
            await self.set_volume(level, by="alarm")
        self._ramp = None

    def stop_ramp(self):
        if self._ramp and not self._ramp.done() and self._ramp is not asyncio.current_task():
            self._ramp.cancel()
        self._ramp = None

    # ---------- source arbitration ----------
    async def take(self, src: str):
        """`src` is starting: pause every other source."""
        prev = self.source
        if prev == src:
            return
        self.stop_ramp()
        if prev in MPD_SOURCES and src not in MPD_SOURCES:
            try:
                await self.mpd.raw("pause", 1)
            except (MPDError, OSError) as e:
                log.warning("mpd pause: %s", e)
        if prev == "spotify" and self.spotify:
            await self.spotify.post("/player/pause")
        if prev == "airplay":
            try:
                await self.helper("airplay-stop")
            except RuntimeError as e:
                log.warning("%s", e)
        self.source = src
        self.store.put("last_source", src)

    # ---------- MPD ----------
    async def refresh_mpd(self):
        if self.source not in MPD_SOURCES:
            return
        st = await self.mpd.one("status")
        song = await self.mpd.one("currentsong")
        playing = st.get("state") == "play"
        if self.source == "radio":
            artist, title = split_icy(song.get("Title", ""))
            self.meta.update(playing=playing, title=title or song.get("Name", ""), artist=artist,
                             album="", art=(self.station or {}).get("favicon", ""), elapsed=0.0, duration=0.0)
        elif self.source == "catalogue":
            pos = int(st.get("song", 0) or 0)
            it = self.items[pos] if 0 <= pos < len(self.items) else {}
            self.meta.update(playing=playing, title=it.get("title") or song.get("Title", ""), artist=it.get("artist", ""),
                             album=it.get("album", ""), art=it.get("art", ""), elapsed=float(st.get("elapsed", 0) or 0),
                             duration=float(st.get("duration", 0) or it.get("duration") or 0))
        elif self.source == "podcast":
            ep = self.episode or {}
            self.meta.update(playing=playing, title=ep.get("title") or song.get("Title", ""), artist=ep.get("show", ""),
                             album="", art=ep.get("image", ""), elapsed=float(st.get("elapsed", 0) or 0),
                             duration=float(st.get("duration", 0) or ep.get("duration") or 0))
        else:
            self.meta.update(playing=playing, title=song.get("Title") or song.get("file", "").rsplit("/", 1)[-1],
                             artist=song.get("Artist", ""), album=song.get("Album", ""),
                             art=f"/api/art?v={song.get('Id', '')}" if song else "",
                             elapsed=float(st.get("elapsed", 0) or 0),
                             duration=float(st.get("duration", 0) or song.get("duration", 0) or 0))
        self.emit()

    async def guard_autostart(self):
        """MPD restores what it played before a restart or an update; nothing may start by
        itself. A play within MPD's first minutes that the radio did not ask for is paused."""
        st = await self.mpd.one("status")
        if st.get("state") != "play" or self._cause_fresh():
            return
        up = int((await self.mpd.one("stats")).get("uptime", AUTOSTART_WINDOW + 1) or 0)
        if up > AUTOSTART_WINDOW:
            return
        await self.mpd.raw("pause", 1)
        log.info("mpd played by itself %ss after its start: paused", up)
        self.store.add_history(time.time(), "stop", self.source or "", "", "", "", "started by itself after a restart")

    async def watch_mpd(self, address):
        while True:
            idle = MPD(address)
            try:
                try:
                    await self.guard_autostart()
                except MPDError as e:
                    log.warning("mpd autostart check: %s", e)
                await self.refresh_mpd()
                while True:
                    await idle.idle("player", "playlist")
                    await self.refresh_mpd()
            except (MPDError, OSError, ConnectionError) as e:
                log.info("mpd: %s", e)
                await idle.close()
                await asyncio.sleep(3)

    async def _unloop(self):
        if self._looping:
            await self.mpd.raw("repeat", 0)
            await self.mpd.raw("single", 0)
            self._looping = False

    async def play_station(self, station: dict, by: str = "web"):
        self.cause(by)
        if by != "alarm":
            self.stop_ramp()
        await self.take("radio")
        self.station = {k: station[k] for k in ("id", "name", "favicon", "url")}
        self.store.put("last_station", self.station)
        await self.mpd.raw("clear")
        await self._unloop()
        await self.mpd.raw("add", station["url"])
        await self.mpd.raw("play")
        await self.refresh_mpd()

    async def play_uris(self, uris: list[str], pos: int = 0, by: str = "web"):
        self.cause(by)
        if by != "alarm":
            self.stop_ramp()
        await self.take("library")
        await self.mpd.raw("clear")
        await self._unloop()
        for u in uris:
            await self.mpd.raw("add", u)
        await self.mpd.raw("play", max(0, min(pos, len(uris) - 1)))
        await self.refresh_mpd()

    async def play_episode(self, ep: dict, start: float = 0.0, by: str = "web"):
        """A podcast episode, from `start` seconds (MPD's seek starts it there, no jump from 0)."""
        self.cause(by)
        self.stop_ramp()
        await self.take("podcast")
        self.episode = {k: ep.get(k) for k in ("id", "title", "show", "image", "duration")}
        self.store.put("last_episode", self.episode)
        await self.mpd.raw("clear")
        await self._unloop()
        await self.mpd.raw("add", ep["url"])
        if start > 0:
            await self.mpd.raw("seek", 0, f"{start:.1f}")
        else:
            await self.mpd.raw("play", 0)
        await self.refresh_mpd()

    async def play_items(self, items: list[dict], pos: int = 0, by: str = "web"):
        """Tracks from a free catalogue, each {url, title, artist, album, art, duration, catalogue}."""
        self.cause(by)
        self.stop_ramp()
        await self.take("catalogue")
        self.items = [{k: it.get(k) for k in ("title", "artist", "album", "art", "duration", "catalogue")} for it in items]
        self.store.put("last_items", self.items)
        await self.mpd.raw("clear")
        await self._unloop()
        for it in items:
            await self.mpd.raw("add", it["url"])
        await self.mpd.raw("play", max(0, min(pos, len(items) - 1)))
        await self.refresh_mpd()

    async def play_loop(self, uri: str, by: str = "alarm"):
        """One file, over and over: the alarm's fallback when no station plays."""
        await self.play_uris([uri], by=by)
        await self.mpd.raw("repeat", 1)
        await self.mpd.raw("single", 1)
        self._looping = True

    # ---------- Spotify ----------
    async def spotify_event(self, typ, data):
        if typ in ("connected", "metadata"):
            t = data.get("track") if typ == "connected" else data
            if t and (self.source == "spotify" or typ == "metadata"):
                self._spotify_meta = t
                if self.source == "spotify":
                    self._apply_spotify(t)
        elif typ == "playing":
            await self.take("spotify")
            self.meta["playing"] = True
            self._apply_spotify(getattr(self, "_spotify_meta", None) or {})
        elif typ in ("paused", "not_playing", "stopped", "inactive"):
            if self.source == "spotify":
                self.meta["playing"] = False
        elif typ == "volume" and self.source == "spotify" and "value" in data and data.get("max"):
            await self.set_volume(round(100 * data["value"] / data["max"]))
        self.emit()

    def _apply_spotify(self, t):
        if not t:
            return
        self.meta.update(title=t.get("name", ""), artist=", ".join(t.get("artist_names") or []),
                         album=t.get("album_name", ""), art=t.get("album_cover_url", ""),
                         elapsed=(t.get("position") or 0) / 1000, duration=(t.get("duration") or 0) / 1000)

    # ---------- AirPlay ----------
    async def airplay_event(self, code, data: bytes):
        if code == "ssnc/snam":  # the sending device's name, before the play begins
            self.airplay_sender = data.decode("utf-8", "replace")[:60]
        if code in ("ssnc/pbeg", "ssnc/prsm"):
            if self.source != "airplay":  # the last source's title must not show as AirPlay's
                self.meta.update(title="", artist="", album="", art="")
            await self.take("airplay")
            self.meta.update(playing=True, elapsed=0.0, duration=0.0)
        elif code in ("ssnc/pend", "ssnc/paus", "ssnc/pfls"):
            if self.source == "airplay":
                self.meta["playing"] = False
        elif code == "ssnc/mdst" and self.source == "airplay":
            self.meta.update(title="", artist="", album="")
        elif code in ("core/minm", "core/asar", "core/asal") and self.source == "airplay":
            self.meta[{"core/minm": "title", "core/asar": "artist", "core/asal": "album"}[code]] = data.decode("utf-8", "replace")
        elif code == "ssnc/PICT" and self.source == "airplay" and data:
            self.airplay_art, self.airplay_art_n = data, self.airplay_art_n + 1
            self.meta["art"] = f"/api/art?v=airplay-{self.airplay_art_n}"
        elif code == "ssnc/pvol" and self.source == "airplay":
            # "airplay_volume,volume,lowest,highest"; airplay -30..0, -144 is mute
            try:
                av = float(data.decode().split(",")[0])
                await self.set_volume(0 if av <= -30 else round((av + 30) * 100 / 30))
            except (ValueError, IndexError):
                pass
        self.emit()

    # ---------- controls ----------
    async def control(self, action: str, by: str = "web"):
        src = self.source
        self.cause(by)
        if not action.startswith("volume_"):
            self.stop_ramp()
        if action.startswith("preset_"):
            n = int(action.split("_")[1]) - 1
            st = self.store.stations()
            if 0 <= n < len(st):
                full = self.store.station(st[n]["id"])
                await self.play_station(full, by=by)
            return
        if action in ("volume_up", "volume_down"):
            step = int((self.settings.get("inputs.rotary") or {}).get("step", 3))
            async with self._vol_lock:
                level = self.vol or 0
                if action == "volume_up" and level == 0:
                    level = self.store.get("muted_from") or 0  # turning up ends the mute
                await self.set_volume(level + (step if action == "volume_up" else -step), by=by)
            return
        if action == "mute":
            async with self._vol_lock:
                if self.vol:
                    level = self.vol
                    await self.set_volume(0, by=by)
                    self.store.put("muted_from", level)
                else:
                    await self.set_volume(self.store.get("muted_from") or UNMUTE_LEVEL, by=by)
            return
        if src == "spotify" and self.spotify:
            path = {"play": "/player/resume", "pause": "/player/pause", "toggle": "/player/playpause",
                    "next": "/player/next", "prev": "/player/prev", "stop": "/player/pause"}[action]
            await self.spotify.post(path)
            return
        if src == "airplay":
            if action in ("stop", "pause", "toggle"):
                await self.helper("airplay-stop")
                self.meta["playing"] = False
                self.emit()
            return
        # radio, library, or nothing yet: MPD resumes what it had
        if src is None:
            await self.take("library")
        if action == "toggle":
            st = await self.mpd.one("status")
            action = "pause" if st.get("state") == "play" else "play"
        cmd = {"play": ("play",), "pause": ("pause", 1), "next": ("next",), "prev": ("previous",), "stop": ("stop",)}[action]
        if src == "radio" and action in ("next", "prev"):
            await self._step_station(1 if action == "next" else -1, by)
            return
        if src == "podcast" and action in ("next", "prev"):  # one episode: skip 30 s, back 15 s
            await self.mpd.raw("seekcur", "+30" if action == "next" else "-15")
            await self.refresh_mpd()
            return
        await self.mpd.raw(*cmd)
        await self.refresh_mpd()

    async def _step_station(self, d, by="web"):
        st = self.store.stations()
        if not st:
            return
        ids = [s["id"] for s in st]
        cur = (self.station or {}).get("id")
        i = (ids.index(cur) + d) % len(ids) if cur in ids else 0
        await self.play_station(self.store.station(ids[i]), by=by)

    async def set_volume(self, level: int, by: str | None = None):
        if by != "alarm":
            self.stop_ramp()
        level = max(0, min(100, int(level)))
        await self.volume.set(level)
        self.vol = level
        self.store.put("volume", level)
        if self.store.get("muted_from"):
            self.store.put("muted_from", 0)  # any other volume change ends the mute
        self.emit()

    async def poll_volume(self):
        """Follow the mixer. When the control (re)appears, a new sound card after a speaker change
        or a reboot, it starts at full scale, so the last level the radio had goes back first."""
        seen = False
        while True:
            v = await self.volume.get()
            if v is None:
                seen = False
            elif not seen:
                seen = True
                last = self.store.get("volume")
                if last is not None and v != last:
                    await self.set_volume(last)
                elif v != self.vol:
                    self.vol = v
                    self.emit()
            elif v != self.vol:
                self.vol = v
                self.store.put("volume", v)
                self.emit()
            await asyncio.sleep(10)

    def start(self, mpd_address):
        loop = asyncio.get_running_loop()
        self.tasks = [loop.create_task(self.watch_mpd(mpd_address)), loop.create_task(self.poll_volume())]
        if self.spotify:
            self.tasks.append(loop.create_task(self.spotify.watch()))
        if self.airplay:
            self.tasks.append(loop.create_task(self.airplay.watch()))

    async def stop(self):
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
