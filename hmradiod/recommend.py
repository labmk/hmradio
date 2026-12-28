"""More like this: library tracks and radio stations like what plays now.

Tracks: the same artist's, then the same genre's, both from the radio's own library. Stations: the
radio-browser directory by tag, the more tags in common the higher; saved stations are left out,
they are already on the Radio screen. The tags are the playing station's own, else the genres the
library knows for the song or its artist. A song from Spotify or AirPlay carries no genre, so with
an artist the library does not have there is nothing to go by.

Spotify's own recommendations are not used: its Web API refuses them to apps in
development mode, the only kind a household can register.
"""
import asyncio
import random
import re
import time

import httpx

DIRECTORY = "https://all.api.radio-browser.info/json/stations"
ARTIST_TRACKS, GENRE_TRACKS, STATIONS = 10, 20, 12
MAX_TAGS = 4
TTL = 3600  # s: the directory is asked about the same tags at most this often
# Tags that say nothing about the music.
NOISE = {"music", "radio", "fm", "am", "online", "webradio", "web radio", "internet radio", "live", "stream",
         "streaming", "station", "test", "other", "unknown", "various", "misc"}
# What a music tag contains. A station also tags its owner, town and kind ("public radio",
# "srg ssr"), and those would rank its sister stations above the same music.
GENRE = re.compile(
    r"\b(jazz|blues|swing|bebop|bossa|soul|funk|r&b|rnb|motown|gospel|rock|metal|punk|grunge|indie|alternative|"
    r"pop|k-?pop|j-?pop|schlager|disco|dance|edm|house|techno|trance|electro\w*|synth\w*|dubstep|dub|drum|breakbeat|"
    r"ambient|chill\w*|lounge|downtempo|trip[- ]?hop|new age|meditation|hip[- ]?hop|rap|trap|reggae\w*|ska|dancehall|"
    r"latin\w*|salsa|bachata|merengue|cumbia|tango|flamenco|fado|samba|classic|classical|opera|baroque|symphon\w*|"
    r"piano|choral|orchestra\w*|folk\w*|country|bluegrass|americana|celtic|world|afro\w*|chanson|singer|acoustic|"
    r"instrumental|easy listening|soundtracks?|oldies|[4-9]0'?s|[12]0s|progressive|psychedelic|hard\w*|goth\w*|"
    r"industrial|experimental|avant\w*|minimal|garage|grime|lo-?fi)\b")


def genres_first(tags: list[str]) -> list[str]:
    """Only the tags that name music; all of them when none does (a news or talk station)."""
    return [t for t in tags if GENRE.search(t)] or tags


def tags_of(words) -> list[str]:
    """Directory tags from genres or a tag list: split, lower case, without noise or repeats."""
    out = []
    for w in words:
        for t in re.split(r"[,;/|]", w or ""):
            t = " ".join(t.lower().split())
            if len(t) > 1 and t not in NOISE and t not in out:
                out.append(t)
    return out


def station_row(s: dict) -> dict:
    return {"name": (s.get("name") or "").strip(), "url": s.get("url_resolved") or s.get("url") or "",
            "favicon": s.get("favicon") or "", "country": s.get("countrycode") or "",
            "codec": s.get("codec") or "", "bitrate": s.get("bitrate") or 0}


class Recommend:
    def __init__(self, store, mpd, radio, agent: str):
        self.store, self.mpd, self.radio, self.agent = store, mpd, radio, agent
        self._cache = {}  # (path, params) -> (when, rows)

    def client(self):
        return httpx.AsyncClient(timeout=8, headers={"User-Agent": self.agent})

    async def _ask(self, c, path: str, **params) -> list[dict]:
        key = (path, tuple(sorted(params.items())))
        at, rows = self._cache.get(key, (0.0, None))
        if rows is not None and time.monotonic() - at < TTL:
            return rows
        r = await c.get(f"{DIRECTORY}/{path}", params=params)
        r.raise_for_status()
        rows = [s for s in r.json() if isinstance(s, dict)]
        if len(self._cache) >= 50:
            self._cache.clear()
        self._cache[key] = (time.monotonic(), rows)
        return rows

    async def _station_tags(self, c, st: dict) -> list[str]:
        """The playing station's own tags: by its address, else by its exact name."""
        rows = await self._ask(c, "byurl", url=st["url"]) if st.get("url") else []
        if not any(tags_of([s.get("tags")]) for s in rows) and st.get("name"):
            rows = await self._ask(c, "search", name=st["name"], nameExact="true", limit=5)
        return genres_first(tags_of(s.get("tags") for s in rows))

    async def _stations(self, c, tags: list[str]) -> list[dict]:
        saved = self.store.stations()
        cur = self.radio.station if self.radio.source == "radio" else None
        urls = {s["url"] for s in saved} | {(cur or {}).get("url")}
        names = {s["name"].casefold() for s in saved} | {((cur or {}).get("name") or "").casefold()}
        found = await asyncio.gather(*(self._ask(c, "search", tag=t, tagExact="true", hidebroken="true",
                                                 order="votes", reverse="true", limit=40) for t in tags))
        rows = [s for part in found for s in part]

        def rank(s):
            have = set(genres_first(tags_of([s.get("tags")])))
            shared = len(have & set(tags))
            # a station that tags every genre there is comes after those that mean it
            return -shared, shared * 3 < len(have), -(s.get("votes") or 0)
        rows.sort(key=rank)
        out = []
        for s in map(station_row, rows):
            if (not s["name"] or not s["url"].startswith(("http://", "https://"))
                    or s["url"] in urls or s["name"].casefold() in names):
                continue
            urls.add(s["url"])
            names.add(s["name"].casefold())
            out.append(s)
        return out[:STATIONS]

    async def _by_artist(self, artist: str) -> list[dict]:
        """The artist's tracks whatever the case; of several artists the first one the library has."""
        for name in dict.fromkeys([artist, *re.split(r", | feat\.? | ft\.? | & ", artist)]):
            name = name.strip()
            if not name:
                continue
            items = await self.mpd.items("search", "artist", name, "window", "0:300", start=("file",))
            hit = [i for i in items if i.get("Artist", "").casefold() == name.casefold()]
            if hit:
                return hit
        return []

    async def _by_genre(self, genre: str) -> list[dict]:
        """Up to 200 tracks from a random place, so a big genre does not always give its first ones."""
        n = int((await self.mpd.one("count", "genre", genre)).get("songs", 0) or 0)
        at = random.randint(0, max(0, n - 200))
        return await self.mpd.items("find", "genre", genre, "window", f"{at}:{at + 200}", start=("file",))

    async def now(self) -> dict:
        """{artist, tags, tracks (MPD items), stations, error}: like what plays now."""
        s = self.radio.state()
        src, artist = s.get("source"), s.get("artist") or ""
        out = {"artist": "", "tags": [], "tracks": [], "stations": [], "error": ""}
        if not src or src == "podcast":  # a show's name is not an artist
            return out
        same = await self._by_artist(artist) if artist else []
        genres = []
        if src == "library":
            genres = [v for k, v in await self.mpd.raw("currentsong") if k == "Genre"]
        genres = genres or list(dict.fromkeys(i["Genre"] for i in same if i.get("Genre")))
        tags = tags_of(genres)
        async with self.client() as c:
            try:
                if src == "radio" and self.radio.station:
                    tags = await self._station_tags(c, self.radio.station) or tags
                out["tags"] = tags = tags[:MAX_TAGS]
                out["stations"] = await self._stations(c, tags) if tags else []
            except (httpx.HTTPError, ValueError):
                out["tags"] = tags[:MAX_TAGS]
                out["error"] = "The station directory cannot be reached."
        if not genres and tags:
            have = {v.casefold(): v for k, v in await self.mpd.raw("list", "genre") if v}
            genres = [have[t] for t in tags if t in have]
        near = []
        for g in genres[:MAX_TAGS]:
            near += await self._by_genre(g)
        seen = {((s.get("title") or "").casefold(), artist.casefold())}
        for pool, n in ((same, ARTIST_TRACKS), (near, GENRE_TRACKS)):
            for i in random.sample(pool, len(pool)):
                key = ((i.get("Title") or i["file"]).casefold(), i.get("Artist", "").casefold())
                if n and key not in seen:
                    seen.add(key)
                    out["tracks"].append(i)
                    n -= 1
        out["artist"] = artist if same else ""
        return out
