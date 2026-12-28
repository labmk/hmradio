import asyncio
import base64
import threading

import pytest
from fastapi.testclient import TestClient

from hmradiod import system
from hmradiod.app import create_app
from hmradiod.config import Paths
from hmradiod.core import split_icy
from hmradiod.inputs import Rotary
from hmradiod.sources import parse_items

from .fakes import FakeMPD, FakeRunner


@pytest.fixture
def env(tmp_path, monkeypatch):
    fake = FakeMPD()
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    holder = {}

    def serve():
        asyncio.set_event_loop(loop)
        srv = loop.run_until_complete(asyncio.start_server(fake.handle, "127.0.0.1", 0))
        holder["port"] = srv.sockets[0].getsockname()[1]
        ready.set()
        loop.run_forever()
    threading.Thread(target=serve, daemon=True).start()
    ready.wait(5)
    runner = FakeRunner()
    monkeypatch.setattr(system, "Runner", runner)
    (tmp_path / "static").mkdir()
    (tmp_path / "static" / "index.html").write_text('<!doctype html><meta name="hmradio-version" content="__VERSION__"><title>HMRadio</title>')
    (tmp_path / "static" / "sw.js").write_text("const CACHE = 'hmradio-__VERSION__';")
    paths = Paths(state=tmp_path / "state", static=tmp_path / "static", helper="/bin/true",
                  mpd=f"127.0.0.1:{holder['port']}", spotify_api="http://127.0.0.1:9", airplay_pipe=str(tmp_path / "nope"))
    app = create_app(paths, start_tasks=False)
    with TestClient(app) as c:
        yield c, fake, runner, app
    loop.call_soon_threadsafe(loop.stop)


def login(c):
    assert c.post("/api/auth/setup", json={"passphrase": "secret1"}).status_code == 200


def test_health_and_shell(env):
    c, *_ = env
    h = c.get("/api/health").json()
    assert h["ok"] and h["db"] and h["version"]
    assert "HMRadio" in c.get("/").text and "HMRadio" in c.get("/radio/deep/link").text
    assert c.get("/../../etc/passwd").status_code in (200, 404)
    assert "__VERSION__" not in c.get("/sw.js").text and h["version"] in c.get("/sw.js").text
    assert c.get("/api/stations").headers["cache-control"] == "no-store"
    assert "root:" not in c.get("/..%2f..%2fetc/passwd").text


def test_station_flow_pauses_nothing_else_and_parses_icy(env):
    c, fake, runner, _ = env
    assert c.post("/api/stations", json={"name": "X", "url": "ftp://x"}).status_code == 400
    s = c.post("/api/stations", json={"name": "Jazz", "url": "http://s/jazz"}).json()
    s2 = c.post("/api/stations", json={"name": "Rock", "url": "http://s/rock"}).json()
    st = c.post(f"/api/stations/{s['id']}/play").json()
    assert st["source"] == "radio" and st["playing"] and st["station"] == "Jazz"
    assert st["artist"] == "Band" and st["title"] == "Song"
    assert fake.queue == ["http://s/jazz"]
    c.post("/api/player/next")
    assert fake.queue == ["http://s/rock"]
    assert [x["id"] for x in c.post("/api/stations/order", json={"ids": [s2["id"], s["id"]]}).json()] == [s2["id"], s["id"]]
    c.delete(f"/api/stations/{s['id']}")
    assert [x["name"] for x in c.get("/api/stations").json()] == ["Rock"]


def test_library(env):
    c, fake, *_ = env
    assert c.get("/api/library/browse").json()["dirs"] == [{"path": "Artist A", "name": "Artist A"}]
    tracks = c.get("/api/library/browse", params={"path": "Artist A/Album 1"}).json()["tracks"]
    assert [t["title"] for t in tracks] == ["One", "Two"] and tracks[0]["duration"] == 200.5
    assert c.get("/api/library/artists").json() == ["Artist A"]
    assert c.get("/api/library/albums", params={"artist": "Artist A"}).json() == ["Album 1"]
    st = c.post("/api/library/play", json={"uris": [t["uri"] for t in tracks], "pos": 1}).json()
    assert st["source"] == "library" and st["title"] == "Two" and st["duration"] == 180.0
    assert c.get("/api/queue").json()["pos"] == 1
    assert c.get("/api/art", params={"v": "2"}).content == b"PNG"


def test_switching_source_pauses_mpd(env):
    c, fake, runner, app = env
    s = c.post("/api/stations", json={"name": "Jazz", "url": "http://s/jazz"}).json()
    c.post(f"/api/stations/{s['id']}/play")
    radio = app.state.radio
    run = c.portal.call  # the radio's MPD connection lives on the client's loop
    run(radio.airplay_event, "ssnc/pbeg", b"")
    run(radio.airplay_event, "core/minm", "Air song".encode())
    assert ["pause", "1"] in fake.log
    st = c.get("/api/state").json()
    assert st["source"] == "airplay" and st["title"] == "Air song"
    run(radio.spotify_event, "metadata", {"name": "Spot", "artist_names": ["S"], "duration": 1000})
    run(radio.spotify_event, "playing", {})
    st = c.get("/api/state").json()
    assert st["source"] == "spotify" and st["title"] == "Spot"
    assert any(a[0][-2:] == ["/bin/true", "airplay-stop"] for a in runner.calls)


def test_volume_scales_to_max(env):
    c, fake, runner, _ = env
    assert c.post("/api/volume", json={"level": 40}).json()["volume"] == 40
    assert runner.mixer == 40
    login(c)
    c.put("/api/settings", json={"audio.max_volume": 50})
    c.post("/api/volume", json={"level": 100})
    assert runner.mixer == 50


def test_auth_and_settings(env):
    c, fake, runner, _ = env
    assert c.get("/api/settings").status_code == 401
    assert c.get("/api/auth/status").json() == {"configured": False, "signed_in": False}
    assert c.post("/api/auth/setup", json={"passphrase": "abc"}).status_code == 400
    login(c)
    assert c.post("/api/auth/setup", json={"passphrase": "another1"}).status_code == 409
    r = c.put("/api/settings", json={"name": "Kitchen", "library.share_password": "pw", "library.share": "//nas/music"})
    assert r.status_code == 200 and r.json()["values"]["library.share_password"] == ""
    verbs = [a[0][3] for a in runner.calls if a[0][0] == "sudo"]
    assert "apply-name" in verbs and "mount-share" in verbs
    stdin = [a[1] for a in runner.calls if a[0][0] == "sudo" and a[0][3] == "mount-share"][0]
    assert b'"password": "pw"' in stdin
    assert c.put("/api/settings", json={"name": "bad/name"}).status_code == 400
    assert c.put("/api/settings", json={"inputs.buttons": [{"pin": 17, "action": "explode"}]}).status_code == 400
    assert c.put("/api/settings", json={"inputs.buttons": '[{"pin": 17, "action": "toggle"}]'}).status_code == 200
    assert c.get("/api/settings").json()["values"]["inputs.buttons"] == [{"pin": 17, "action": "toggle"}]
    assert c.get("/api/system/update").json()["candidate"] == "0.02.0"
    c.post("/api/auth/logout")
    assert c.get("/api/settings").status_code == 401
    assert c.post("/api/auth/login", json={"passphrase": "wrong"}).status_code == 401
    assert c.post("/api/auth/login", json={"passphrase": "secret1"}).status_code == 200


def test_rotary_detents():
    r = Rotary(1, 1)
    cw = [(1, 0), (0, 0), (0, 1), (1, 1)]
    assert [r.update(a, b) for a, b in cw] == [0, 0, 0, 1]
    assert [r.update(a, b) for a, b in reversed([(1, 1)] + cw[:-1])][-1] == -1


def test_split_icy_and_airplay_metadata():
    assert split_icy("Band - Song - Live") == ("Band", "Song - Live")
    assert split_icy("Just news") == ("", "Just news")
    item = (b'<item><type>636f7265</type><code>6d696e6d</code><length>5</length>\n'
            b'<data encoding="base64">\n' + base64.b64encode(b"Hello") + b'</data></item>\n'
            b'<item><type>73736e63</type><code>70626567</code><length>0</length></item>\n<item><type>')
    items, rest = parse_items(item)
    assert items == [("core", "minm", b"Hello"), ("ssnc", "pbeg", b"")] and rest.strip() == b"<item><type>"


def test_history_says_what_played_and_why(env):
    c, fake, runner, app = env
    s = c.post("/api/stations", json={"name": "Jazz", "url": "http://s/jazz"}).json()
    c.post(f"/api/stations/{s['id']}/play")
    radio, run = app.state.radio, c.portal.call
    run(radio.airplay_event, "ssnc/snam", "Ann's iPhone".encode())
    run(radio.airplay_event, "ssnc/pbeg", b"")
    run(radio.airplay_event, "core/minm", "Air song".encode())  # comes late: fills the same entry
    c.post("/api/player/pause")
    items = c.get("/api/history").json()["items"]
    assert [(i["event"], i["source"], i["title"], i["cause"]) for i in items] == [
        ("stop", "airplay", "Air song", "web"),
        ("play", "airplay", "Air song", "AirPlay: Ann's iPhone"),
        ("play", "radio", "Song", "web")]


def test_mpd_playing_by_itself_after_its_start_is_paused(env):
    c, fake, runner, app = env
    radio, run = app.state.radio, c.portal.call
    fake.queue, fake.state, fake.uptime = ["http://s/jazz"], "play", 5  # MPD restored a play
    run(radio.guard_autostart)
    assert fake.state == "pause"
    assert c.get("/api/history").json()["items"][0]["cause"] == "started by itself after a restart"
    fake.state, fake.uptime = "play", 3600  # long running: the daemon restarted, leave it
    run(radio.guard_autostart)
    assert fake.state == "play"
    fake.uptime = 5
    radio.cause("alarm")  # the radio asked for it a moment ago
    run(radio.guard_autostart)
    assert fake.state == "play"


def test_alarm_ramp_climbs_and_a_touch_stops_it(env):
    c, fake, runner, app = env
    radio, run = app.state.radio, c.portal.call

    async def ramp_and_wait():
        radio.ramp(10, 30, 10, 0.01)
        await asyncio.sleep(0.2)
    run(ramp_and_wait)
    assert radio.vol == 30 and radio._ramp is None

    async def ramp_then_touch():
        radio.ramp(10, 90, 10, 0.05)
        await asyncio.sleep(0.07)
        await radio.set_volume(55)
        await asyncio.sleep(0.2)
    run(ramp_then_touch)
    assert radio.vol == 55


def test_play_loop_repeats_one_file_and_a_station_ends_it(env):
    c, fake, runner, app = env
    radio, run = app.state.radio, c.portal.call
    run(radio.play_loop, "Artist A/Album 1/01.flac")
    assert (fake.repeat, fake.single) == ("1", "1")
    s = c.post("/api/stations", json={"name": "Jazz", "url": "http://s/jazz"}).json()
    c.post(f"/api/stations/{s['id']}/play")
    assert (fake.repeat, fake.single) == ("0", "0")


def test_airplay_pipe_is_read_without_a_thread_and_stops(tmp_path):
    import os
    from hmradiod.sources import AirPlay
    pipe = tmp_path / "airplay"
    os.mkfifo(pipe)
    got = []

    async def on_event(code, data):
        got.append((code, data))

    async def main():
        ap = AirPlay(str(pipe), on_event)
        task = asyncio.create_task(ap.watch())
        await asyncio.sleep(0.05)
        fd = os.open(pipe, os.O_WRONLY | os.O_NONBLOCK)
        item = b"<item><type>73736e63</type><code>70626567</code><length>0</length></item>"
        os.write(fd, item)
        os.close(fd)  # shairport-sync closing its end is not the end of the reader
        await asyncio.sleep(0.05)
        fd = os.open(pipe, os.O_WRONLY | os.O_NONBLOCK)
        os.write(fd, item)
        os.close(fd)
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return ap
    ap = asyncio.run(asyncio.wait_for(main(), 5))
    assert got == [("ssnc/pbeg", b""), ("ssnc/pbeg", b"")] and ap.available


def test_attention_lists_issues_and_an_update_worst_first(env, monkeypatch):
    c, *_ = env
    assert c.get("/api/attention").status_code == 401           # administration: signed in only
    login(c)
    root = c.get("/").text
    assert "__VERSION__" not in root and c.get("/api/health").json()["version"] in root

    async def status(auto, window, path):
        return {"installed": "0.06.0", "candidate": "0.07.0", "last_run": None, "auto": auto}
    monkeypatch.setattr(system, "update_status", status)
    a = c.get("/api/attention").json()
    assert a["level"] == "yellow" and a["yellow"] == 1 and a["items"][0]["action"] == "update"


def test_board_lights_are_off_by_default_and_follow_the_setting(env):
    c, _, runner, app = env
    login(c)
    assert app.state.settings.get("system.leds") is False
    runner.calls.clear()
    assert c.put("/api/settings", json={"system.leds": True}).status_code == 200
    assert [a[0][3:] for a in runner.calls if a[0][0] == "sudo"] == [["apply-leds", "on"]]


def test_the_helper_darkens_and_restores_the_board_lights(tmp_path):
    from .test_sound import helper_module
    h = helper_module()
    for name in ("ACT", "PWR"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "trigger").write_text("x")
        (tmp_path / name / "brightness").write_text("255")
    h.apply_leds(False, root=tmp_path)
    assert [(tmp_path / n / "trigger").read_text() for n in ("ACT", "PWR")] == ["none", "none"]
    assert (tmp_path / "PWR" / "brightness").read_text() == "0"
    h.apply_leds(True, root=tmp_path)
    assert [(tmp_path / n / "trigger").read_text() for n in ("ACT", "PWR")] == ["mmc0", "default-on"]
