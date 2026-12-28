"""Podcasts: subscribe by search (the iTunes directory, no key) or by feed address, an episode list
per show, playback through MPD with the position kept per episode and resumed.

Feeds are read every six hours; an episode that appears after the subscription is new until its
show is opened. The position is saved while an episode plays (every 15 s and on every pause) and
an episode heard to within 90 s of its end counts as played and starts from the top next time.
"""
import asyncio
import email.utils
import logging
import re
import time
import xml.etree.ElementTree as ET

import httpx

from . import version

log = logging.getLogger("hmradio.podcasts")

SCHEMA = """
CREATE TABLE IF NOT EXISTS podcasts (
  id INTEGER PRIMARY KEY, feed TEXT NOT NULL UNIQUE, title TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
  image TEXT NOT NULL DEFAULT '', added REAL NOT NULL, checked REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS episodes (
  id INTEGER PRIMARY KEY, podcast INTEGER NOT NULL, guid TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL,
  published REAL NOT NULL DEFAULT 0, duration REAL NOT NULL DEFAULT 0, position REAL NOT NULL DEFAULT 0,
  played INTEGER NOT NULL DEFAULT 0, new INTEGER NOT NULL DEFAULT 0, UNIQUE(podcast, guid));
"""
ITUNES = "https://itunes.apple.com/search"
NS = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}
KEEP = 200  # episodes per show
REFRESH_S = 6 * 3600
SAVE_S = 15
END_S = 90  # this close to the end counts as heard
MAX_FEED = 20 * 1024 * 1024


class Invalid(ValueError):
    pass


def _seconds(text: str) -> float:
    text = (text or "").strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", text):
        n = 0.0
        for part in text.split(":"):
            n = n * 60 + int(part)
        return n
    return 0.0


def _when(text: str) -> float:
    try:
        return email.utils.parsedate_to_datetime((text or "").strip()).timestamp()
    except (TypeError, ValueError, IndexError):
        return 0.0


def parse_feed(data: bytes) -> tuple[dict, list[dict]]:
    """An RSS podcast feed: the show and its episodes that carry an audio enclosure."""
    if b"<!ENTITY" in data[:4096] or b"<!ENTITY" in data:
        raise Invalid("the feed declares XML entities; refused")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise Invalid(f"not a podcast feed ({e})")
    ch = root.find("channel")
    if ch is None:
        raise Invalid("not a podcast feed (no RSS channel)")
    img = ch.find("itunes:image", NS)
    show = {"title": (ch.findtext("title") or "").strip()[:200],
            "author": (ch.findtext("itunes:author", namespaces=NS) or "").strip()[:200],
            "image": (img.get("href") if img is not None else "") or (ch.findtext("image/url") or "").strip()}
    eps = []
    for it in ch.findall("item"):
        enc = it.find("enclosure")
        url = (enc.get("url") if enc is not None else "") or ""
        if not url.startswith(("http://", "https://")):
            continue
        guid = (it.findtext("guid") or url).strip()
        eimg = it.find("itunes:image", NS)
        eps.append({"guid": guid[:500], "title": (it.findtext("title") or "Episode").strip()[:300], "url": url[:2000],
                    "published": _when(it.findtext("pubDate")),
                    "duration": _seconds(it.findtext("itunes:duration", namespaces=NS)),
                    "image": eimg.get("href", "") if eimg is not None else ""})
    if not show["title"]:
        raise Invalid("not a podcast feed (no title)")
    return show, eps


async def fetch(url: str) -> bytes:
    if not re.match(r"^https?://\S+$", url or ""):
        raise Invalid("a feed address starts with http:// or https://")
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=True,
                                     headers={"User-Agent": f"HMRadio/{version()}"}) as c:
            r = await c.get(url)
            r.raise_for_status()
            if len(r.content) > MAX_FEED:
                raise Invalid("the feed is larger than 20 MB")
            return r.content
    except httpx.HTTPError as e:
        raise Invalid(f"the feed did not load: {e}")


async def search(term: str) -> list[dict]:
    """The iTunes podcast directory: shows with a feed address."""
    if not isinstance(term, str) or len(term.strip()) < 2:
        raise Invalid("search for at least two letters")
    try:
        async with httpx.AsyncClient(timeout=8, headers={"User-Agent": f"HMRadio/{version()}"}) as c:
            r = await c.get(ITUNES, params={"media": "podcast", "entity": "podcast", "limit": 25, "term": term.strip()})
            r.raise_for_status()
            rows = r.json().get("results", [])
    except (httpx.HTTPError, ValueError):
        raise Invalid("the podcast directory is not reachable")
    return [{"title": x.get("collectionName", ""), "author": x.get("artistName", ""), "feed": x["feedUrl"],
             "image": x.get("artworkUrl600") or x.get("artworkUrl100", "")}
            for x in rows if x.get("feedUrl")]


class Podcasts:
    def __init__(self, store, radio, mpd, fetcher=None):
        self.store, self.radio, self.mpd = store, radio, mpd
        self.fetch = fetcher or fetch
        with store.lock:
            store.db.executescript(SCHEMA)
        self.task = None
        radio.on_change.append(self.on_state)

    # ---------- shows ----------
    def shows(self) -> list[dict]:
        return self.store.q("SELECT p.id, p.title, p.author, p.image, p.feed, p.checked, p.error, "
                            "(SELECT COUNT(*) FROM episodes e WHERE e.podcast=p.id AND e.new=1) AS new "
                            "FROM podcasts p ORDER BY p.title COLLATE NOCASE")

    def show(self, pid: int) -> dict | None:
        rows = [s for s in self.shows() if s["id"] == pid]
        return rows[0] if rows else None

    def episodes(self, pid: int) -> list[dict]:
        return self.store.q("SELECT id, title, url, published, duration, position, played, new FROM episodes "
                            "WHERE podcast=? ORDER BY published DESC, id DESC", (pid,))

    def episode(self, eid: int) -> dict | None:
        rows = self.store.q("SELECT e.*, p.title AS show, p.image AS show_image FROM episodes e "
                            "JOIN podcasts p ON p.id=e.podcast WHERE e.id=?", (eid,))
        return rows[0] if rows else None

    def _store_episodes(self, pid: int, eps: list[dict], new: bool) -> int:
        added = 0
        with self.store.lock:
            db = self.store.db
            db.execute("BEGIN")
            for e in eps:
                cur = db.execute("INSERT OR IGNORE INTO episodes(podcast,guid,title,url,published,duration,new) "
                                 "VALUES(?,?,?,?,?,?,?)", (pid, e["guid"], e["title"], e["url"], e["published"],
                                                           e["duration"], 1 if new else 0))
                added += cur.rowcount
                if not cur.rowcount:  # a feed may move its files or fix a title
                    db.execute("UPDATE episodes SET title=?, url=?, duration=CASE WHEN ?>0 THEN ? ELSE duration END "
                               "WHERE podcast=? AND guid=?", (e["title"], e["url"], e["duration"], e["duration"], pid, e["guid"]))
            db.execute("DELETE FROM episodes WHERE podcast=? AND id NOT IN (SELECT id FROM episodes WHERE podcast=? "
                       "ORDER BY published DESC, id DESC LIMIT ?)", (pid, pid, KEEP))
            db.execute("COMMIT")
        return added

    async def subscribe(self, feed: str) -> dict:
        feed = (feed or "").strip()
        have = self.store.q("SELECT id FROM podcasts WHERE feed=?", (feed,))
        if have:
            return self.show(have[0]["id"])
        show, eps = parse_feed(await self.fetch(feed))
        pid = self.store.x("INSERT INTO podcasts(feed,title,author,image,added,checked) VALUES(?,?,?,?,?,?)",
                           (feed, show["title"], show["author"], show["image"], time.time(), time.time()))
        self._store_episodes(pid, eps, new=False)
        return self.show(pid)

    def unsubscribe(self, pid: int):
        self.store.x("DELETE FROM episodes WHERE podcast=?", (pid,))
        self.store.x("DELETE FROM podcasts WHERE id=?", (pid,))

    def seen(self, pid: int):
        self.store.x("UPDATE episodes SET new=0 WHERE podcast=?", (pid,))

    async def refresh(self, pid: int) -> int:
        row = self.store.q("SELECT feed FROM podcasts WHERE id=?", (pid,))
        if not row:
            return 0
        try:
            show, eps = parse_feed(await self.fetch(row[0]["feed"]))
        except Invalid as e:
            self.store.x("UPDATE podcasts SET checked=?, error=? WHERE id=?", (time.time(), str(e)[:300], pid))
            return 0
        self.store.x("UPDATE podcasts SET title=?, author=?, image=?, checked=?, error='' WHERE id=?",
                     (show["title"], show["author"], show["image"], time.time(), pid))
        # a show restored from a backup has no episodes yet: its back catalogue is not "new"
        had = self.store.q("SELECT COUNT(*) AS n FROM episodes WHERE podcast=?", (pid,))[0]["n"]
        return self._store_episodes(pid, eps, new=bool(had))

    async def refresh_all(self) -> int:
        n = 0
        for s in self.shows():
            n += await self.refresh(s["id"])
        return n

    # ---------- playback ----------
    async def play(self, eid: int, by: str = "web") -> dict:
        e = self.episode(eid)
        if not e:
            raise Invalid("no such episode")
        start = e["position"] if not e["played"] and e["position"] > 5 and (
            not e["duration"] or e["position"] < e["duration"] - END_S) else 0.0
        if e["played"]:
            self.store.x("UPDATE episodes SET played=0, position=0 WHERE id=?", (eid,))
        self.store.x("UPDATE episodes SET new=0 WHERE id=?", (eid,))
        await self.radio.play_episode({"id": e["id"], "title": e["title"], "show": e["show"], "image": e["show_image"],
                                       "url": e["url"], "duration": e["duration"]}, start=start, by=by)
        return {"id": eid, "start": start}

    def match(self, name: str) -> dict | None:
        n = (name or "").strip().casefold()
        shows = self.shows()
        for s in shows:
            if s["title"].casefold() == n:
                return s
        hits = [s for s in shows if n and n in s["title"].casefold()]
        return hits[0] if len(hits) == 1 else None

    async def play_latest(self, name: str, by: str = "telegram") -> str:
        s = self.match(name)
        if not s:
            names = ", ".join(x["title"] for x in self.shows()) or "none yet"
            return f"No subscribed podcast matches “{(name or '').strip()}”. Subscribed: {names}."
        eps = self.episodes(s["id"])
        if not eps:
            return f"{s['title']} has no episodes."
        await self.play(eps[0]["id"], by=by)
        return f"Playing {s['title']}: {eps[0]['title']}."

    def save(self, eid: int, elapsed: float, duration: float = 0):
        if duration and elapsed >= duration - END_S:
            self.store.x("UPDATE episodes SET played=1, position=0, new=0 WHERE id=?", (eid,))
        elif elapsed > 0:
            self.store.x("UPDATE episodes SET position=? WHERE id=?", (elapsed, eid))

    def on_state(self, s: dict):
        ep = getattr(self.radio, "episode", None)
        if s.get("source") != "podcast" or not ep:
            return
        if s.get("elapsed"):
            self.save(ep["id"], float(s["elapsed"]), float(s.get("duration") or ep.get("duration") or 0))
        elif not s.get("playing"):
            # MPD stopped at the end of the file: the last saved position tells whether it was heard
            row = self.store.q("SELECT position, duration FROM episodes WHERE id=?", (ep["id"],))
            if row and row[0]["duration"] and row[0]["position"] >= row[0]["duration"] - END_S - SAVE_S:
                self.save(ep["id"], row[0]["duration"], row[0]["duration"])

    async def keep_position(self):
        """While an episode plays, its position every SAVE_S seconds (no redraw, no emit)."""
        ep = getattr(self.radio, "episode", None)
        if self.radio.source != "podcast" or not ep:
            return
        st = await self.mpd.one("status")
        if st.get("state") == "play" and st.get("elapsed"):
            self.save(ep["id"], float(st["elapsed"]), float(st.get("duration") or ep.get("duration") or 0))

    async def run(self):
        last = 0.0
        while True:
            try:
                await self.keep_position()
                if time.time() - last > REFRESH_S:
                    last = time.time()
                    await self.refresh_all()
            except Exception as e:  # noqa: BLE001 - the loop keeps going
                log.warning("podcasts: %s", e)
            await asyncio.sleep(SAVE_S)

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self.run())
