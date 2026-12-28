"""The radio's one alarm: a 24-hour time, on or off, once or on chosen weekdays (Monday first).

The parser understands the alarm without a model; the reply about an alarm is always built
from what was stored, never from the request.
"""
import asyncio
import datetime as dt
import logging
import re

log = logging.getLogger("hmradio.alarm")

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
FULL = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
GROUPS = {"weekdays": [0, 1, 2, 3, 4], "workdays": [0, 1, 2, 3, 4], "weekend": [5, 6], "weekends": [5, 6],
          "daily": list(range(7)), "everyday": list(range(7))}
DEFAULT = {"enabled": False, "hour": 7, "minute": 0, "days": [0, 1, 2, 3, 4], "station": None, "volume": 30,
           "fallback": None, "skip_holidays": False}
GRACE = dt.timedelta(minutes=5)
AHEAD = 400  # days looked ahead for a ring that is no holiday

TIME_RE = re.compile(r"^(\d{1,2})(?:[:. ](\d{2})|(\d{2}))$")
AMPM_RE = re.compile(r"\d\s*([ap]\.?m\.?)(?![a-z])", re.I)
WORD_RE = re.compile(r"^/?(alarm|wake)(?:@\w+)?\b", re.I)


class Invalid(ValueError):
    pass


def day_index(word: str) -> int | None:
    """`mo`, `mon`, `monday` -> 0; two letters at least."""
    w = word.lower()
    if len(w) < 2:
        return None
    return next((i for i, full in enumerate(FULL) if full.startswith(w)), None)


def parse_time(text: str) -> tuple[int, int]:
    """`6:55`, `06:55`, `0655`, `6 55`, `6.55` -> (6, 55). 24-hour only."""
    if AMPM_RE.search(text):
        raise Invalid("24-hour time only, for example 18:30")
    m = TIME_RE.match(text.strip())
    if not m:
        raise Invalid(f"not a time: {text.strip()!r}, write it as 6:55 or 0655")
    h, mi = int(m.group(1)), int(m.group(2) or m.group(3))
    if len(m.group(1)) == 1 and m.group(3):  # "655" is not one of the forms
        raise Invalid(f"not a time: {text.strip()!r}, write it as 6:55 or 0655")
    if h > 23 or mi > 59:
        raise Invalid(f"no such time: {h:02d}:{mi:02d}")
    return h, mi


def parse_days(words: list[str]) -> list[int] | None:
    """Day words to sorted indexes (Monday = 0); [] means once; None means none given."""
    if not words:
        return None
    out: set[int] = set()
    once = False
    for raw in words:
        for w in re.split(r"[,\s]+", raw.lower()):
            if not w or w in ("and", "on", "every", "day", "days"):
                continue
            if w == "once":
                once = True
            elif w in GROUPS:
                out |= set(GROUPS[w])
            elif re.fullmatch(r"[a-z]+-[a-z]+", w):
                a, b = (day_index(x) for x in w.split("-"))
                if a is None or b is None:
                    raise Invalid(f"not a day range: {w}")
                i = a
                while True:
                    out.add(i)
                    if i == b:
                        break
                    i = (i + 1) % 7
            elif (i := day_index(w)) is not None:
                out.add(i)
            else:
                raise Invalid(f"not a day: {w}")
    if once and out:
        raise Invalid("either once or days, not both")
    return [] if once else sorted(out)


def parse(text: str) -> dict | None:
    """An alarm message to the changes it asks for, or None when it is not about the alarm.

    `alarm` alone -> {} (show it); `alarm on|off`; `alarm 6:55 [days]`; `wake 7:00 sat sun`.
    Raises Invalid when it is about the alarm but cannot be understood.
    """
    t = text.strip()
    m = WORD_RE.match(t)
    if not m:
        return None
    rest = t[m.end():].strip().lstrip(":").strip()
    rest = re.sub(r"^(me\s+)?(up\s+)?(at\s+)?", "", rest, flags=re.I)
    if not rest:
        return {}
    if rest.lower() in ("on", "off"):
        return {"enabled": rest.lower() == "on"}
    if AMPM_RE.search(rest):
        raise Invalid("24-hour time only, for example 18:30")
    tm = re.match(r"^(\d{1,2}(?:[:. ]\d{2})?|\d{4})(?=\s|$)(.*)$", rest)
    if not tm:
        raise Invalid("write the alarm as: alarm 6:55 mon-fri")
    h, mi = parse_time(tm.group(1))
    changes = {"hour": h, "minute": mi, "enabled": True}
    days = parse_days(tm.group(2).split())
    if days is not None:
        changes["days"] = days
    return changes


def validate(changes: dict) -> dict:
    """Check every field a caller (the web UI, a command, a model) may set."""
    out = {}
    for k, v in changes.items():
        if k in ("enabled", "skip_holidays"):
            if not isinstance(v, bool):
                raise Invalid(f"{k}: true or false")
        elif k in ("hour", "minute"):
            top = 23 if k == "hour" else 59
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= top:
                raise Invalid(f"{k}: a whole number 0 to {top}")
        elif k == "days":
            if not isinstance(v, list) or not all(isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in v):
                raise Invalid("days: numbers 0 (Monday) to 6 (Sunday), empty for once")
            v = sorted(set(v))
        elif k == "station":
            if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
                raise Invalid("station: a saved station's id")
        elif k == "fallback":  # a library track played on repeat when no station sounds
            if v is not None and (not isinstance(v, str) or not v.strip() or len(v) > 500
                                  or "://" in v or v.startswith("/") or ".." in v.split("/")):
                raise Invalid("fallback: a track from the music library")
            v = v or None
        elif k == "volume":
            if isinstance(v, bool) or not isinstance(v, int) or not 5 <= v <= 100:
                raise Invalid("volume: 5 to 100")
        else:
            raise Invalid(f"unknown alarm field: {k}")
        out[k] = v
    return out


def days_label(days: list[int]) -> str:
    if not days:
        return "once"
    if days == list(range(7)):
        return "daily"
    # Runs of three or more read as a range: Mon–Fri, Sat–Sun stays a list.
    parts, i = [], 0
    while i < len(days):
        j = i
        while j + 1 < len(days) and days[j + 1] == days[j] + 1:
            j += 1
        parts.append(f"{LABELS[days[i]]}–{LABELS[days[j]]}" if j - i >= 2 else ", ".join(LABELS[d] for d in days[i:j + 1]))
        i = j + 1
    return ", ".join(parts)


def describe(a: dict) -> str:
    quiet = ", not on holidays" if a.get("skip_holidays") and a["days"] else ""
    return f"Alarm {'on' if a['enabled'] else 'off'}: {a['hour']:02d}:{a['minute']:02d}, {days_label(a['days'])}{quiet}"


def when(at: dt.datetime, now: dt.datetime) -> str:
    """`Mon 06:55`, with the date once the weekday alone would mislead."""
    far = (at.date() - now.date()).days > 6
    return f"{LABELS[at.weekday()]} {f'{at.day} {at:%b} ' if far else ''}{at:%H:%M}"


def next_fire(a: dict, now: dt.datetime, off=None) -> dt.datetime | None:
    """The next moment at or after `now` the alarm rings, or None when it is off. `off(at)` says a
    ring falls on a holiday; a ring asked for once is meant for its day and rings anyway."""
    if not a["enabled"]:
        return None
    skip = off if off and a["days"] and a.get("skip_holidays") else None
    for add in range(AHEAD if skip else 8):
        day = (now + dt.timedelta(days=add)).date()
        at = dt.datetime.combine(day, dt.time(a["hour"], a["minute"]), now.tzinfo)
        if at < now.replace(second=0, microsecond=0):
            continue
        if (not a["days"] or day.weekday() in a["days"]) and not (skip and skip(at)):
            return at
    return None


class Alarm:
    """The stored alarm and the loop that rings it."""
    TICK = 15

    def __init__(self, store, ring, clock=None, holidays=None):
        self.store, self.ring = store, ring  # ring(alarm) is awaited when it fires
        self.holidays = holidays  # .at(when) -> (end, title) or None, .status()
        self.clock = clock or dt.datetime.now
        self.event = asyncio.Event()
        self.task = None
        self.on_change = []
        # The minute it last rang, so a restart in the same minute does not ring twice.
        self.armed = self._armed_from(self.clock())

    def get(self) -> dict:
        return {**DEFAULT, **(self.store.get("alarm") or {})}

    def _armed_from(self, now):
        """The next ring to wait for; a ring missed by less than GRACE still counts."""
        return self._next(self.get(), now - GRACE)

    def _next(self, a, now):
        """next_fire, past the minute it already rang (a restart or an edit must not ring twice)."""
        off = self.holidays.at if self.holidays else None
        at = next_fire(a, now, off)
        if at and self.store.get("alarm_rang") == at.isoformat():
            at = next_fire(a, at + dt.timedelta(minutes=1), off)
        return at

    def holidays_changed(self):
        """Other days off were read. A ring already due stays due."""
        now = self.clock()
        self.armed = self._next(self.get(), min(now, self.armed) if self.armed else now)
        self.event.set()
        self._tell()

    def _tell(self):
        a = self.get()
        for f in self.on_change:
            f(a)

    def update(self, changes: dict) -> dict:
        a = {**self.get(), **validate(changes)}
        self.store.put("alarm", a)
        self.armed = self._next(a, self.clock())
        self.event.set()
        self._tell()
        return a

    def skipped(self) -> dict | None:
        """The holiday that takes the ring the alarm would have next: {title, until}."""
        a = self.get()
        at = next_fire(a, self.clock())
        if not (at and self.holidays and a["days"] and a["skip_holidays"]) or not (h := self.holidays.at(at)):
            return None
        return {"title": h[1], "until": h[0].isoformat()}

    def view(self) -> dict:
        a = self.get()
        return {**a, "text": describe(a), "next": self.armed.isoformat() if self.armed else None,
                "skipped": self.skipped(), "holidays": self.holidays.status() if self.holidays else {"calendars": 0, "error": ""}}

    async def tick(self):
        now = self.clock()
        at = self.armed
        if not at or now < at:
            return
        a = rang = self.get()
        self.store.put("alarm_rang", at.isoformat())
        if not a["days"]:
            a = {**a, "enabled": False}
            self.store.put("alarm", a)
        self.armed = self._next(a, at + dt.timedelta(minutes=1))
        self._tell()
        if now - at > GRACE:
            log.info("alarm %s skipped, missed by %s", at, now - at)
            return
        log.info("alarm rings: %s", describe(rang))
        try:
            await self.ring(rang)
        except Exception as e:  # noqa: BLE001 - a failed ring must not stop the scheduler
            log.warning("alarm ring failed: %s", e)

    async def run(self):
        while True:
            await self.tick()
            self.event.clear()
            # Wake on the ring itself, not up to a tick late; the tick bounds clock jumps.
            wait = self.TICK
            if self.armed:
                wait = max(0.2, min(wait, (self.armed - self.clock()).total_seconds()))
            try:
                await asyncio.wait_for(self.event.wait(), wait)
            except asyncio.TimeoutError:
                pass

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self.run())
