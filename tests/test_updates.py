"""The update window: when the radio starts its own update, and when it reboots for one."""
import asyncio
import json
import time

import pytest

from hmradiod import updates


@pytest.fixture(autouse=True)
def utc(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def at(hhmm, day=20):
    return time.mktime((2026, 12, day, int(hhmm[:2]), int(hhmm[3:]), 0, 0, 0, -1))


@pytest.mark.parametrize("spec,ok", [("03:00-05:00", True), ("23:30-01:00", True), ("03:00-03:00", False),
                                     ("3:00-5:00", False), ("24:00-01:00", False), ("", False)])
def test_valid_window(spec, ok):
    assert updates.valid_window(spec) is ok


def test_inside_and_across_midnight():
    assert updates.inside("03:00-05:00", at("03:00")) and not updates.inside("03:00-05:00", at("05:00"))
    assert updates.inside("23:30-01:00", at("23:45")) and updates.inside("23:30-01:00", at("00:30"))
    assert not updates.inside("23:30-01:00", at("12:00"))


def test_due_once_per_window():
    assert updates.due("03:00-05:00", {}, at("03:10"))
    assert not updates.due("03:00-05:00", {"started": at("03:05")}, at("03:10"))
    assert updates.due("03:00-05:00", {"started": at("03:05", day=19)}, at("03:10"))
    # across midnight: started at 23:40 yesterday counts for the window still open at 00:30
    assert not updates.due("23:30-01:00", {"started": at("23:40", day=19)}, at("00:30"))
    assert not updates.due("03:00-05:00", {}, at("12:00"))


class S(dict):
    get = dict.get


def window(tmp_path, state=None, auto=True, playing=False):
    calls = []
    p = tmp_path / "update.json"
    if state is not None:
        p.write_text(json.dumps(state))

    async def start():
        calls.append("update")

    async def reboot():
        calls.append("reboot")
    w = updates.Window(S({"update.auto": auto, "update.window": "03:00-05:00"}), p, start, reboot, lambda: playing)
    return w, calls


def test_tick_starts_inside_the_window_only(tmp_path):
    w, calls = window(tmp_path)
    asyncio.run(w.tick(at("12:00")))
    asyncio.run(w.tick(at("03:01")))
    assert calls == ["update"]
    w, calls = window(tmp_path, auto=False)
    asyncio.run(w.tick(at("03:01")))
    assert calls == []


def test_reboot_waits_for_window_and_silence(tmp_path, monkeypatch):
    flag = tmp_path / "reboot-required"
    flag.touch()
    monkeypatch.setattr(updates, "REBOOT_FLAG", flag)
    done = {"started": at("03:01"), "running": False, "ok": True}
    w, calls = window(tmp_path, done, playing=True)
    asyncio.run(w.tick(at("03:30")))
    assert calls == []
    w, calls = window(tmp_path, done)
    asyncio.run(w.tick(at("12:00")))
    asyncio.run(w.tick(at("03:30")))
    assert calls == ["reboot"]


def run_update(tmp_path, monkeypatch, fail=None, after="0.08.0"):
    from tests.test_sound import helper_module
    h = helper_module()
    ran, ver = [], {"v": "0.07.0"}
    monkeypatch.setattr(h, "UPDATE_STATE", tmp_path / "update.json")
    monkeypatch.setattr(h, "_installed", lambda p: ver["v"] if p in ("hmradio", "hmradio-spotify") else None)
    monkeypatch.setattr(h, "_candidate", lambda p: "0.08.0")

    class R:
        def __init__(self, rc):
            self.returncode, self.stdout, self.stderr = rc, "", "E: boom" if rc else ""

    def fake_run(argv, **kw):
        ran.append(argv[:2])
        if argv[0] == "apt-get" and argv[1] == "install":
            ver["v"] = after
        return R(1 if fail and argv[0] == fail else 0)
    monkeypatch.setattr(h.subprocess, "run", fake_run)
    try:
        h.run_update(now=1.0)
    except SystemExit:
        pass
    return ran, json.loads((tmp_path / "update.json").read_text())


def test_run_update_finishes_dpkg_then_ours_then_os(tmp_path, monkeypatch):
    ran, st = run_update(tmp_path, monkeypatch)
    assert ran == [["dpkg", "--configure"], ["apt-get", "update"], ["apt-get", "install"], ["unattended-upgrade", "-v"]]
    assert st["ok"] and st["from"] == "0.07.0" and st["to"] == "0.08.0" and not st["running"]


def test_run_update_records_a_failure(tmp_path, monkeypatch):
    ran, st = run_update(tmp_path, monkeypatch, fail="dpkg")
    assert ran == [["dpkg", "--configure"]] and st["ok"] is False and "boom" in st["error"]
    _, st = run_update(tmp_path, monkeypatch, after="0.07.0")
    assert st["ok"] is False and "0.08.0 is available" in st["error"]
