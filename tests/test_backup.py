import asyncio
import json

import pytest

from hmradiod import backup, system
from hmradiod.settings import Invalid

from .test_daemon import env, login  # noqa: F401 - the fixture


def test_backup_restores_stations_alarm_and_settings_on_a_fresh_radio(env, tmp_path):  # noqa: F811
    c, _, _, app = env
    login(c)
    a = c.post("/api/stations", json={"name": "Jazz", "url": "http://jazz.example/s"}).json()
    c.post("/api/stations", json={"name": "News", "url": "http://news.example/s"})
    c.put("/api/alarm", json={"enabled": True, "hour": 6, "minute": 45, "station": a["id"]})
    c.put("/api/settings", json={"name": "Kitchen", "telegram.token": "123456:" + "A" * 35, "system.leds": True})
    r = c.get("/api/backup")
    assert r.status_code == 200 and "Kitchen-" in r.headers["content-disposition"]
    plain = r.json()
    assert "telegram.token" not in plain["settings"] and "history" not in plain
    full = c.get("/api/backup?secrets=true&history=true").json()
    assert full["settings"]["telegram.token"].startswith("123456:") and isinstance(full["history"], list)

    # a fresh radio: other stations, other ids
    store = app.state.store
    for s in store.stations():
        store.delete_station(s["id"])
    store.add_station("Old", "http://old.example/s")
    app.state.settings.update({"name": "HMRadio", "system.leds": False})
    res = c.post("/api/backup/restore", json=plain).json()
    assert res["stations"] == 2 and "name" in res["changed"]
    names = [s["name"] for s in c.get("/api/stations").json()]
    assert names == ["Jazz", "News"]
    al = c.get("/api/alarm").json()
    jazz = next(s for s in c.get("/api/stations").json() if s["name"] == "Jazz")
    assert al["enabled"] and (al["hour"], al["minute"]) == (6, 45) and al["station"] == jazz["id"]
    v = app.state.settings.values(reveal=True)
    assert v["name"] == "Kitchen" and v["system.leds"] is True
    assert v["telegram.token"].startswith("123456:")  # a file without secrets keeps the radio's own


def test_a_bad_backup_changes_nothing(env):  # noqa: F811
    c, _, _, app = env
    login(c)
    c.post("/api/stations", json={"name": "Jazz", "url": "http://jazz.example/s"})
    good = c.get("/api/backup").json()
    assert c.post("/api/backup/restore", json={"format": "other"}).status_code == 400
    bad = {**good, "stations": [], "settings": {**good["settings"], "audio.max_volume": 5000}}
    r = c.post("/api/backup/restore", json=bad)
    assert r.status_code == 400 and "audio.max_volume" in r.json()["detail"]
    assert [s["name"] for s in c.get("/api/stations").json()] == ["Jazz"]
    assert c.post("/api/backup/restore", json={**good, "version": 2}).status_code == 400
    c.post("/api/auth/logout")
    assert c.get("/api/backup").status_code == 401
    assert c.post("/api/backup/restore", json=good).status_code == 401


def test_the_nightly_backup_goes_to_the_share_once_per_window(env):  # noqa: F811
    c, _, runner, app = env
    login(c)
    n = backup.Nightly(app.state.store, app.state.settings, system.Helper("/bin/true"), "0.0.0")
    app.state.settings.update({"update.window": "03:00-05:00"})
    import time
    t = time.localtime()
    at = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 3, 30, 0, 0, 0, -1))
    assert asyncio.run(n.tick(at)) is None  # no share, no copy
    app.state.settings.update({"library.share": "//nas/music"})
    runner.calls.clear()
    first = asyncio.run(n.tick(at))
    assert first["ok"] and first["file"].endswith(".json")
    argv, stdin = runner.calls[-1]
    assert argv[-1] == "backup-copy"
    sent = json.loads(stdin)
    assert sent["data"]["format"] == "hmradio-backup" and not sent["data"]["secrets"]
    assert asyncio.run(n.tick(at + 600)) is None  # once per window
    assert asyncio.run(n.tick(at + 86400)) is not None
    assert c.get("/api/backup/nightly").json()["ok"]


def test_the_nightly_backup_failure_shows_in_needs_attention(env, monkeypatch):  # noqa: F811
    c, _, runner, app = env
    login(c)
    app.state.settings.update({"library.share": "//nas/music"})

    async def fail(argv, stdin=None):
        return (1, "the music share is not mounted") if argv[-1] == "backup-copy" else (0, "")
    monkeypatch.setattr(system, "Runner", fail)
    r = c.post("/api/backup/nightly").json()
    assert not r["ok"] and "not mounted" in r["error"]
    items = c.get("/api/attention").json()["items"]
    assert any(i["key"] == "backup" and "not mounted" in i["text"] for i in items)


def test_backup_file_names_are_safe():
    assert backup.filename("Kitchen radio/../x", 0).startswith("Kitchen-radio----x-")
    with pytest.raises(Invalid):
        backup._check({"format": "hmradio-backup", "version": 1, "stations": [{"name": "x", "url": "file:///etc/passwd"}]})


def test_the_helper_writes_the_backup_to_the_share_and_keeps_fourteen(tmp_path, monkeypatch):
    import io
    import subprocess
    from .test_sound import helper_module
    h = helper_module()
    monkeypatch.setattr(h, "MUSIC", tmp_path)
    (tmp_path / "share" / h.BACKUPS).mkdir(parents=True)
    for d in range(1, 16):
        (tmp_path / "share" / h.BACKUPS / f"r-2026-01-{d:02d}.json").write_text("{}")
    calls = []
    monkeypatch.setattr(h, "sh", lambda *a, check=True: calls.append(a))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"name": "r-2026-02-01.json", "data": {"format": "hmradio-backup"}})))
    h.backup_copy()
    files = sorted(p.name for p in (tmp_path / "share" / h.BACKUPS).iterdir())
    assert len(files) == 14 and files[-1] == "r-2026-02-01.json" and "r-2026-01-01.json" not in files
    assert [c[2] for c in calls] == ["remount,rw", "remount,ro"]
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"name": "../../etc/x.json", "data": {}})))
    with pytest.raises(SystemExit):
        h.backup_copy()
