"""The one alarm: the 24-hour parser, the days, the scheduler and its API."""
import asyncio
import datetime as dt

import pytest

from hmradiod import alarm as al

from .test_daemon import env  # noqa: F401


class MemStore:
    def __init__(self):
        self.d = {}

    def get(self, k, default=None):
        return self.d.get(k, default)

    def put(self, k, v):
        self.d[k] = v


@pytest.mark.parametrize("text", ["6:55", "06:55", "0655", "6 55", "6.55"])
def test_every_accepted_time_form(text):
    assert al.parse_time(text) == (6, 55)


@pytest.mark.parametrize("text", ["6:55am", "6:55 pm", "7pm", "655", "24:00", "7:60", "7", "seven", "6:5"])
def test_times_that_are_refused(text):
    with pytest.raises(al.Invalid):
        al.parse_time(text)


def test_am_pm_is_refused_with_a_hint():
    with pytest.raises(al.Invalid, match="24-hour"):
        al.parse("alarm 6:55 am")


def test_days_monday_first():
    assert al.parse_days(["mon-fri"]) == [0, 1, 2, 3, 4]
    assert al.parse_days(["sat", "sun"]) == [5, 6]
    assert al.parse_days(["fri-mon"]) == [0, 4, 5, 6]
    assert al.parse_days(["weekdays"]) == [0, 1, 2, 3, 4]
    assert al.parse_days(["weekend"]) == [5, 6]
    assert al.parse_days(["daily"]) == list(range(7))
    assert al.parse_days(["tu,th"]) == [1, 3]
    assert al.parse_days(["on", "Wednesday"]) == [2]
    assert al.parse_days(["once"]) == []
    assert al.parse_days([]) is None
    for bad in (["mon", "once"], ["xyz"], ["t"]):
        with pytest.raises(al.Invalid):
            al.parse_days(bad)


def test_parse_messages():
    assert al.parse("hello") is None and al.parse("play jazz") is None
    assert al.parse("/alarm") == {} and al.parse("/alarm@hmradio_bot") == {}
    assert al.parse("/alarm off") == {"enabled": False}
    assert al.parse("/alarm 6:55") == {"hour": 6, "minute": 55, "enabled": True}
    assert al.parse("/alarm 0655 mon-fri") == {"hour": 6, "minute": 55, "enabled": True, "days": [0, 1, 2, 3, 4]}
    assert al.parse("/alarm 6 55 once") == {"hour": 6, "minute": 55, "enabled": True, "days": []}
    assert al.parse("wake me up at 7:00 sat sun")["days"] == [5, 6]
    assert al.parse("Alarm 06:55 weekdays")["hour"] == 6
    with pytest.raises(al.Invalid):
        al.parse("/alarm 655")


def test_labels():
    assert al.days_label([0, 1, 2, 3, 4]) == "Mon–Fri"
    assert al.days_label([5, 6]) == "Sat, Sun"
    assert al.days_label([0, 2, 3, 4, 6]) == "Mon, Wed–Fri, Sun"
    assert al.days_label([]) == "once" and al.days_label(list(range(7))) == "daily"
    assert al.describe({**al.DEFAULT, "enabled": True, "hour": 6, "minute": 5}) == "Alarm on: 06:05, Mon–Fri"


def test_validate_refuses_what_a_model_might_send():
    for bad in ({"hour": 24}, {"minute": "55"}, {"hour": 6.5}, {"enabled": "yes"}, {"days": [7]},
                {"volume": 0}, {"snooze": 5}, {"hour": True}):
        with pytest.raises(al.Invalid):
            al.validate(bad)


# Friday 2026-12-18 06:00
FRI = dt.datetime(2026, 12, 18, 6, 0)


def test_next_fire_skips_to_the_next_chosen_day():
    a = {**al.DEFAULT, "enabled": True, "hour": 6, "minute": 30, "days": [0, 1, 2, 3, 4]}
    assert al.next_fire(a, FRI) == dt.datetime(2026, 12, 18, 6, 30)
    assert al.next_fire(a, FRI.replace(hour=7)) == dt.datetime(2026, 12, 21, 6, 30)  # Monday
    assert al.next_fire({**a, "enabled": False}, FRI) is None
    assert al.next_fire({**a, "days": []}, FRI.replace(hour=7)) == dt.datetime(2026, 12, 19, 6, 30)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def scheduler(now):
    clock = {"now": now}
    rang = []

    async def ring(a):
        rang.append(clock["now"])
    store = MemStore()
    return al.Alarm(store, ring, clock=lambda: clock["now"]), store, clock, rang


def test_rings_on_its_days_and_once_switches_off():
    a, store, clock, rang = scheduler(FRI)
    a.update({"enabled": True, "hour": 6, "minute": 30, "days": [4]})
    run(a.tick())
    assert rang == []
    clock["now"] = FRI.replace(minute=30, second=10)
    run(a.tick())
    run(a.tick())
    assert len(rang) == 1 and a.armed == dt.datetime(2026, 12, 25, 6, 30)
    a.update({"days": []})  # once: the next 06:30 is tomorrow
    clock["now"] = dt.datetime(2026, 12, 19, 6, 30)
    run(a.tick())
    assert len(rang) == 2 and a.get()["enabled"] is False and a.armed is None


def test_restart_rings_a_just_missed_alarm_once_and_skips_an_old_one():
    a, store, clock, rang = scheduler(FRI)
    a.update({"enabled": True, "hour": 6, "minute": 0, "days": [4]})
    # the radio was rebooting at 06:00 and is back at 06:03
    b = al.Alarm(store, a.ring, clock=lambda: FRI + dt.timedelta(minutes=3))
    run(b.tick())
    assert len(rang) == 1
    c = al.Alarm(store, a.ring, clock=lambda: FRI + dt.timedelta(minutes=4))
    run(c.tick())
    assert len(rang) == 1  # rang already: not twice
    d = al.Alarm(MemStore(), a.ring, clock=lambda: FRI + dt.timedelta(minutes=20))
    d.store.put("alarm", store.get("alarm"))
    d.armed = d._armed_from(FRI + dt.timedelta(minutes=20))
    assert d.armed == dt.datetime(2026, 12, 25, 6, 0)


def test_alarm_api(env):  # noqa: F811
    c, _, _, _ = env
    v = c.get("/api/alarm").json()
    assert v["enabled"] is False and v["text"].startswith("Alarm off")
    r = c.put("/api/alarm", json={"enabled": True, "hour": 6, "minute": 55, "days": [0, 1, 2, 3, 4]})
    assert r.status_code == 200 and r.json()["text"] == "Alarm on: 06:55, Mon–Fri" and r.json()["next"]
    assert c.put("/api/alarm", json={"hour": 25}).status_code == 400
    assert c.put("/api/alarm", json={"station": 999}).status_code == 400
    assert c.get("/api/alarm").json()["hour"] == 6
