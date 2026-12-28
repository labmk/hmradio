import time

from hmradiod import metrics as M

from .test_daemon import env, login  # noqa: F401 - the fixture


class Sys(M.System):
    """A machine whose numbers the test sets."""

    def __init__(self, tmp):
        super().__init__(tmp)
        self.idle, self.total, self.ram, self.rx, self.tx = 0.0, 0.0, 40.0, 0.0, 0.0
        self.disk_pct, self.procs = 30.0, [{"pid": 1, "name": "mpd", "ticks": 0, "rss": 50_000},
                                           {"pid": 2, "name": "go-librespot", "ticks": 0, "rss": 300_000}]

    def cpu_times(self):
        return self.idle, self.total

    def mem(self):
        return self.ram

    def disk(self, path):
        return self.disk_pct

    def temp(self):
        return 51.5

    def net(self):
        return self.rx, self.tx

    def processes(self):
        return [dict(p) for p in self.procs]

    def biggest(self):
        return [("music", 9_000_000_000), ("hmradio.db", 40_000_000)]


def minute(s, busy=10.0, mpd_ticks=0):
    s.idle += 6000 * (1 - busy / 100)
    s.total += 6000
    s.rx += 60_000
    s.procs[0]["ticks"] += mpd_ticks


def test_metrics_sample_store_and_chart_ranges(env, tmp_path):  # noqa: F811
    c, _, _, app = env
    m, s = app.state.metrics, Sys(tmp_path)
    m.sys = s
    t0 = 1_800_000_000.0
    M.count("api_tokens", 1200)
    M.count("api_requests")
    for i in range(3):
        minute(s, busy=25)
        c.portal.call(m.tick, t0 + 60 * i)
    v = m.current["values"]
    assert v["cpu"] == 25.0 and v["ram"] == 40.0 and v["temp"] == 51.5 and v["net_rx"] == 1.0
    assert v["api_tokens"] == 0 and v["songs"] == 0  # counted in the first minute, then reset
    first = app.state.store.q("SELECT value FROM metrics_raw WHERE name='api_tokens' ORDER BY ts LIMIT 1")[0]["value"]
    assert first == 1200
    h = app.state.store.q("SELECT min, max, sum, n FROM metrics_hour WHERE name='ram'")
    assert len(h) == 1 and h[0]["n"] == 3 and h[0]["sum"] == 120
    pts = m.series("ram", "24h", now=t0 + 180)
    assert pts and all(p[2] == 40.0 for p in pts)
    assert m.series("ram", "7d", now=t0 + 180)[0][1:] == [40.0, 40.0, 40.0]
    assert len(m.series("ram", "1y", now=t0 + 180)) == 1
    # raw samples older than a week go, the hours stay
    c.portal.call(m.tick, t0 + 8 * 86400)
    assert app.state.store.q("SELECT MIN(ts) AS t FROM metrics_raw")[0]["t"] == int(t0 + 8 * 86400)
    assert app.state.store.q("SELECT COUNT(*) AS n FROM metrics_hour WHERE name='ram'")[0]["n"] == 2

    login(c)
    st = c.get("/api/metrics").json()
    assert {x["name"] for x in st["metrics"]} >= {"cpu", "ram", "disk_root", "temp", "api_tokens", "telegram", "play_radio"}
    assert c.get("/api/metrics/series?name=ram&range=7d").json()["points"]
    assert c.get("/api/metrics/series?name=nope").status_code == 400


def test_metrics_alerts_name_the_cause_with_hysteresis(env, tmp_path):  # noqa: F811
    c, _, _, app = env
    m, s = app.state.metrics, Sys(tmp_path)
    m.sys = s
    sent = []
    m.notify = sent.append
    t = time.time()
    minute(s)
    c.portal.call(m.tick, t)
    s.ram = 95.0
    for i in range(1, 5):  # four minutes over: not yet
        minute(s)
        c.portal.call(m.tick, t + 60 * i)
    assert not m.alerts and not sent
    minute(s)
    c.portal.call(m.tick, t + 300)
    assert "ram" in m.alerts and "go-librespot" in m.alerts["ram"]["text"] and "Restart hmradio-spotify" in m.alerts["ram"]["text"]
    assert sent and sent[-1].startswith("⚠️ Memory nearly full")
    login(c)
    items = c.get("/api/attention").json()["items"]
    assert any(i["key"] == "alert:ram" and i["level"] == "yellow" for i in items)
    s.ram = 85.0  # under the threshold but inside the band: still on
    minute(s)
    c.portal.call(m.tick, t + 360)
    assert "ram" in m.alerts
    s.ram = 70.0
    minute(s)
    c.portal.call(m.tick, t + 420)
    assert "ram" not in m.alerts and sent[-1].startswith("✅ Memory nearly full: resolved")

    # the disk names what is large; the CPU names its process
    s.disk_pct = 97.0
    for i in range(5):
        minute(s, busy=99, mpd_ticks=5000)
        c.portal.call(m.tick, t + 480 + 60 * i)
    assert "music 9000 MB" in m.alerts["disk"]["text"] and "move the music to the share" in m.alerts["disk"]["text"]
    assert "mpd uses the most" in m.alerts["cpu"]["text"]


def test_metrics_api_usage_alert_and_counters(env, tmp_path):  # noqa: F811
    c, _, _, app = env
    m, s = app.state.metrics, Sys(tmp_path)
    m.sys = s
    app.state.settings.update({"alerts.api_tokens_day": 1000})
    M.count("api_tokens", 1500)
    minute(s)
    c.portal.call(m.tick, time.time())
    assert "api" in m.alerts and "cheaper model" in m.alerts["api"]["text"] and "1500 of 1000" in m.alerts["api"]["text"]
    # songs started: a new title while playing counts once
    m.on_state({"source": "radio", "playing": True, "title": "A", "station": "Jazz"})
    m.on_state({"source": "radio", "playing": True, "title": "A", "station": "Jazz", "elapsed": 3})
    m.on_state({"source": "radio", "playing": True, "title": "B", "station": "Jazz"})
    assert M.take_counts()["songs"] == 2


def test_metrics_assistant_and_telegram_are_counted(monkeypatch):
    import asyncio
    import httpx
    from hmradiod.llm import Model
    M.take_counts()

    def reply(req):
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 321}})
    m = Model("openai", "gpt-x", "k", transport=httpx.MockTransport(reply))
    asyncio.run(m._post([{"role": "user", "content": "hi"}], tools=False))
    m2 = Model("openai", "gpt-x", "k", transport=httpx.MockTransport(lambda r: httpx.Response(500, json={})))
    try:
        asyncio.run(m2._post([{"role": "user", "content": "hi"}], tools=False))
    except Exception:  # noqa: BLE001
        pass
    got = M.take_counts()
    assert got["api_requests"] == 2 and got["api_tokens"] == 321 and got["api_errors"] == 1
