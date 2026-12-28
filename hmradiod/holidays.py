"""The days the alarm may skip: school holidays and days off, from one or more ICS addresses
(Settings › Alarm). Every event in them counts, so the addresses hold holidays and nothing else.

What was read last is kept in the store: a restart or a dead network never turns a holiday into
a working day, and a failed read never adds one.
"""
import asyncio
import datetime as dt
import hashlib
import logging
import time

import httpx

from . import version

log = logging.getLogger("hmradio.holidays")

KEY = "holidays"
AHEAD = 400  # days read ahead: past the longest school holidays
MAX_BYTES = 2 * 1024 * 1024
STALE = 2 * 86400  # a failing address is worth a person's time after this long


def _local(v) -> dt.datetime:
    """A DATE or DATE-TIME as the radio's own wall clock, like the alarm's times."""
    if not isinstance(v, dt.datetime):
        return dt.datetime.combine(v, dt.time())
    return v.astimezone().replace(tzinfo=None) if v.tzinfo else v


def parse(ics: bytes, today: dt.date) -> list[list[str]]:
    """[[start, end, title]] from yesterday on; the end is exclusive."""
    import icalendar
    import recurring_ical_events
    cal = icalendar.Calendar.from_ical(ics)
    out = []
    for ev in recurring_ical_events.of(cal).between(today - dt.timedelta(days=1), today + dt.timedelta(days=AHEAD)):
        if str(ev.get("STATUS", "")).upper() == "CANCELLED" or not ev.get("DTSTART"):
            continue
        first = ev["DTSTART"].dt
        if ev.get("DTEND"):
            last = ev["DTEND"].dt
        elif ev.get("DURATION"):
            last = first + ev["DURATION"].dt
        else:
            last = first if isinstance(first, dt.datetime) else first + dt.timedelta(days=1)
        a, b = _local(first), _local(last)
        if b > a:
            out.append([a.isoformat(), b.isoformat(), str(ev.get("SUMMARY") or "Holiday").strip()[:200]])
    return sorted(out)


def addresses(text: str) -> list[str]:
    return (text or "").split()


def _id(url: str) -> str:
    """An address may carry a private token, so the store names it by its hash."""
    return hashlib.sha256(url.encode()).hexdigest()[:16]


class Holidays:
    EVERY, RETRY = 6 * 3600, 15 * 60

    def __init__(self, settings, store, transport=None, clock=None):
        self.settings, self.store, self.transport = settings, store, transport
        self.clock = clock or dt.datetime.now
        self.on_change = []
        self.event = asyncio.Event()
        self.task = None
        self._why = {}  # address id -> why its last read failed
        self._load()

    def _load(self):
        self.feeds = self.store.get(KEY) or {}  # address id -> {"ok": time, "spans": [...]}
        self.spans = sorted((dt.datetime.fromisoformat(a), dt.datetime.fromisoformat(b), title)
                            for f in self.feeds.values() for a, b, title in f["spans"])

    def urls(self) -> list[str]:
        return addresses(self.settings.values(reveal=True).get("alarm.holidays") or "")

    def at(self, when: dt.datetime) -> tuple[dt.datetime, str] | None:
        """(end, title) of the holiday `when` falls into, the one that lasts longest."""
        found = [(b, title) for a, b, title in self.spans if a <= when < b]
        return max(found) if found else None

    @property
    def last_error(self) -> str:
        """Said once a calendar was never read, or not for two days: the known days still hold."""
        for n, url in enumerate(self.urls(), 1):
            why = self._why.get(_id(url))
            if why and time.time() - self.feeds.get(_id(url), {}).get("ok", 0) > STALE:
                return f"Holiday calendar {n} could not be read ({why})."
        return ""

    def status(self) -> dict:
        return {"calendars": len(self.urls()), "error": self.last_error}

    async def _read(self, client, url) -> list:
        r = await client.get(url.replace("webcal://", "https://", 1), follow_redirects=True,
                             headers={"Accept": "text/calendar, */*;q=0.5"})
        if r.status_code != 200:
            raise ValueError(f"HTTP {r.status_code}")
        if len(r.content) > MAX_BYTES:
            raise ValueError("too large")
        try:
            return await asyncio.to_thread(parse, r.content, self.clock().date())
        except Exception as e:  # noqa: BLE001 - whatever the parser meets, it is no calendar
            raise ValueError("not a calendar") from e

    async def refresh(self) -> bool:
        """Read every address; False when one failed. An address taken out takes its days along."""
        feeds, why = {}, {}
        async with httpx.AsyncClient(timeout=20, transport=self.transport,
                                     headers={"User-Agent": f"HMRadio/{version()}"}) as c:
            for url in self.urls():
                k = _id(url)
                try:
                    feeds[k] = {"ok": time.time(), "spans": await self._read(c, url)}
                except (httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
                    # Never the address: it can carry a private token.
                    why[k] = str(e) if type(e) is ValueError else type(e).__name__
                    log.info("holiday calendar: %s", why[k])
                    if k in self.feeds:
                        feeds[k] = self.feeds[k]
        before = self.spans
        self._why = why
        self.store.put(KEY, feeds)
        self._load()
        if self.spans != before:
            for f in self.on_change:
                f()
        return not why

    def poke(self):
        """Settings changed: read again now."""
        self.event.set()

    async def run(self):
        while True:
            self.event.clear()
            try:
                ok = await self.refresh()
            except Exception as e:  # noqa: BLE001 - the alarm goes on with the days it knows
                log.warning("holidays: %s", type(e).__name__)
                ok = False
            try:
                await asyncio.wait_for(self.event.wait(), self.EVERY if ok else self.RETRY)
            except asyncio.TimeoutError:
                pass

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self.run())
