"""The alarm on holidays: the calendars it follows, the rings it leaves out, what it keeps offline."""
import asyncio
import datetime as dt

import httpx
import pytest

from hmradiod import alarm as al
from hmradiod import holidays as hol

from .test_alarm import MemStore
from .test_daemon import env, login  # noqa: F401

NOW = dt.datetime(2026, 12, 23, 20, 0)  # Wednesday
SCHOOL = "https://home.example/closings.ics?key=private-token"


def ics(*events):
    body = "".join(f"BEGIN:VEVENT\r\nUID:{i}\r\nDTSTAMP:20260101T000000Z\r\n{e}\r\nEND:VEVENT\r\n" for i, e in enumerate(events))
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//t//EN\r\n{body}END:VCALENDAR\r\n".encode()


XMAS = "DTSTART;VALUE=DATE:20261224\r\nDTEND;VALUE=DATE:20270109\r\nSUMMARY:Weihnachtsferien"
BRIDGE = "DTSTART;VALUE=DATE:20270111\r\nSUMMARY:Studientag"


class Conf:
    def __init__(self, urls):
        self.urls = urls

    def values(self, reveal=False):
        return {"alarm.holidays": self.urls}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def rig(answers, urls=SCHOOL, store=None):
    """answers: url -> bytes, a status or an exception; changed in place by a test."""
    def handle(req):
        a = answers[str(req.url)]
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a) if isinstance(a, int) else httpx.Response(200, content=a)
    store = store or MemStore()
    clock = {"now": NOW}
    h = hol.Holidays(Conf(urls), store, transport=httpx.MockTransport(handle), clock=lambda: clock["now"])
    rang = []

    async def ring(a):
        rang.append(clock["now"])
    a = al.Alarm(store, ring, clock=lambda: clock["now"], holidays=h)
    h.on_change.append(a.holidays_changed)
    return h, a, clock, rang, store


WEEK = {"enabled": True, "hour": 6, "minute": 45, "days": [0, 1, 2, 3, 4], "skip_holidays": True}


def test_the_alarm_is_quiet_through_the_holidays_and_rings_after():
    h, a, clock, rang, _ = rig({SCHOOL: ics(XMAS)})
    a.update(WEEK)
    assert a.armed == dt.datetime(2026, 12, 24, 6, 45) and a.view()["skipped"] is None  # nothing read yet
    assert run(h.refresh()) is True
    assert a.armed == dt.datetime(2027, 1, 11, 6, 45)
    assert a.view()["skipped"] == {"title": "Weihnachtsferien", "until": "2027-01-09T00:00:00"}
    assert a.view()["text"] == "Alarm on: 06:45, Mon–Fri, not on holidays"
    clock["now"] = dt.datetime(2026, 12, 24, 6, 45, 1)
    run(a.tick())
    assert rang == []
    clock["now"] = dt.datetime(2027, 1, 11, 6, 45, 1)
    run(a.tick())
    assert len(rang) == 1 and a.armed == dt.datetime(2027, 1, 12, 6, 45)


def test_switched_off_or_once_it_rings_on_a_holiday():
    h, a, clock, rang, _ = rig({SCHOOL: ics(XMAS)})
    run(h.refresh())
    a.update({**WEEK, "skip_holidays": False})
    assert a.armed == dt.datetime(2026, 12, 24, 6, 45)
    a.update({"days": [], "skip_holidays": True})
    assert a.armed == dt.datetime(2026, 12, 24, 6, 45) and a.view()["skipped"] is None
    assert "holidays" not in a.view()["text"]


def test_two_calendars_add_up_and_one_taken_out_goes():
    two = "webcal://club.example/off.ics"
    h, a, *_ = rig({SCHOOL: ics(XMAS), "https://club.example/off.ics": ics(BRIDGE)}, urls=f"{SCHOOL} {two}")
    a.update(WEEK)
    run(h.refresh())
    assert a.armed == dt.datetime(2027, 1, 12, 6, 45)
    h.settings.urls = SCHOOL
    run(h.refresh())
    assert a.armed == dt.datetime(2027, 1, 11, 6, 45)


@pytest.mark.parametrize("bad", [500, httpx.ConnectError("down"), b"<html>sign in</html>"])
def test_a_failed_read_keeps_the_known_days_even_after_a_restart(bad):
    answers = {SCHOOL: ics(XMAS)}
    h, a, _, _, store = rig(answers)
    a.update(WEEK)
    run(h.refresh())
    answers[SCHOOL] = bad
    assert run(h.refresh()) is False and h.last_error == ""  # fresh enough, no reason to bother anyone
    assert a.armed == dt.datetime(2027, 1, 11, 6, 45)
    h2, a2, *_ = rig(answers, store=store)
    assert a2.armed == dt.datetime(2027, 1, 11, 6, 45)
    next(iter(h2.feeds.values()))["ok"] -= 3 * 86400
    run(h2.refresh())
    assert h2.last_error.startswith("Holiday calendar 1 could not be read") and "private-token" not in h2.last_error
    assert "private-token" not in str(store.d)


def test_a_first_read_that_fails_is_told_and_the_alarm_rings():
    h, a, *_ = rig({SCHOOL: 401})
    a.update(WEEK)
    run(h.refresh())
    assert "HTTP 401" in h.last_error and a.armed == dt.datetime(2026, 12, 24, 6, 45)


def test_a_ring_already_due_is_not_lost_when_the_calendar_changes():
    h, a, clock, rang, _ = rig({SCHOOL: ics(BRIDGE)})
    a.update(WEEK)
    clock["now"] = dt.datetime(2026, 12, 24, 6, 46, 30)  # due, the loop has not come round yet
    run(h.refresh())
    run(a.tick())
    assert len(rang) == 1


def test_a_timed_day_off_covers_only_its_hours_and_cancelled_ones_nothing():
    spans = hol.parse(ics("DTSTART:20261224T110000\r\nDTEND:20261224T150000\r\nSUMMARY:Hitzefrei",
                          "DTSTART;VALUE=DATE:20261228\r\nSUMMARY:Gone\r\nSTATUS:CANCELLED",
                          "DTSTART;VALUE=DATE:20261230\r\nSUMMARY:One day"), NOW.date())
    assert spans == [["2026-12-24T11:00:00", "2026-12-24T15:00:00", "Hitzefrei"],
                     ["2026-12-30T00:00:00", "2026-12-31T00:00:00", "One day"]]


def test_the_date_is_told_once_the_weekday_would_mislead():
    assert al.when(dt.datetime(2026, 12, 28, 6, 45), NOW) == "Mon 06:45"
    assert al.when(dt.datetime(2027, 1, 11, 6, 45), NOW) == "Mon 11 Jan 06:45"


def test_settings_api_and_state(env):  # noqa: F811
    c, _, _, app = env
    login(c)
    assert c.put("/api/settings", json={"alarm.holidays": "file:///etc/passwd"}).status_code == 400
    assert c.put("/api/settings", json={"alarm.holidays": f"{SCHOOL} webcal://b.example/x.ics"}).status_code == 200
    assert "private-token" not in c.get("/api/settings").text
    with c.websocket_connect("/api/events") as ws:
        assert ws.receive_json()["alarm"]["enabled"] is False
        r = c.put("/api/alarm", json={"enabled": True, "skip_holidays": True}).json()
        assert r["skip_holidays"] is True and r["holidays"]["calendars"] == 2
        assert ws.receive_json()["alarm"]["skip_holidays"] is True  # pushed, not polled
    assert "private-token" not in c.get("/api/state").text + c.get("/api/alarm").text
    assert c.put("/api/alarm", json={"skip_holidays": "yes"}).status_code == 400
