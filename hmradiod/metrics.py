"""Observability inside the radio: system and app metrics each minute, a Status screen, alerts.

Every minute one sample per metric goes into `metrics_raw` (kept 7 days) and into its hour of
`metrics_hour` (min, avg, max, kept for good). The 24 h chart reads the raw samples in 5-minute
buckets, 7 days the hours, a year the hours folded into days.

Counters (songs, play time, API requests and tokens, Telegram messages) are counted where they
happen through `count()`, and sampled as the amount in that minute.

An alert starts when its value stays at or over the threshold for ALERT_MINUTES and ends when it
falls HYSTERESIS below it; each names the likely cause and the fix. Alerts go to Telegram (start
and end) and to the Needs attention light while they last.
"""
import asyncio
import logging
import os
import threading
import time
from pathlib import Path

log = logging.getLogger("hmradio.metrics")

SCHEMA = """
CREATE TABLE IF NOT EXISTS metrics_raw (ts INTEGER NOT NULL, name TEXT NOT NULL, value REAL NOT NULL);
CREATE INDEX IF NOT EXISTS metrics_raw_name_ts ON metrics_raw(name, ts);
CREATE TABLE IF NOT EXISTS metrics_hour (
  ts INTEGER NOT NULL, name TEXT NOT NULL, min REAL NOT NULL, max REAL NOT NULL, sum REAL NOT NULL, n INTEGER NOT NULL,
  PRIMARY KEY (name, ts));
"""
RAW_DAYS = 7
TICK_S = 60
ALERT_MINUTES = 5
HYSTERESIS = 10  # percentage points (or percent of the API limit) under the threshold to end

METRICS = {  # name: (label, unit)
    "cpu": ("CPU", "%"), "ram": ("Memory", "%"), "disk_root": ("Disk: system", "%"), "disk_data": ("Disk: data", "%"),
    "temp": ("Temperature", "°C"), "net_rx": ("Network in", "kB/s"), "net_tx": ("Network out", "kB/s"),
    "songs": ("Songs started", "/min"), "volume": ("Volume", ""),
    "play_radio": ("Play time: radio", "s"), "play_library": ("Play time: library", "s"), "play_podcast": ("Play time: podcasts", "s"),
    "play_catalogue": ("Play time: free music", "s"), "play_spotify": ("Play time: Spotify", "s"), "play_airplay": ("Play time: AirPlay", "s"),
    "api_requests": ("API requests", "/min"), "api_tokens": ("API tokens", "/min"), "api_errors": ("API errors", "/min"),
    "telegram": ("Telegram messages", "/min"),
}
RANGES = {"24h": (86400, 300, "raw"), "7d": (7 * 86400, 3600, "hour"), "1y": (365 * 86400, 86400, "hour")}

_counts: dict[str, float] = {}
_lock = threading.Lock()


def count(name: str, n: float = 1):
    """Add to a counter from anywhere (the assistant, the bot); read and reset once a minute."""
    with _lock:
        _counts[name] = _counts.get(name, 0) + n


def take_counts() -> dict:
    with _lock:
        out = dict(_counts)
        _counts.clear()
    return out


class System:
    """What a sample reads from the machine. Tests replace it."""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir

    def read(self, path) -> str:
        try:
            return Path(path).read_text()
        except OSError:
            return ""

    def cpu_times(self) -> tuple[float, float]:
        f = self.read("/proc/stat").split("\n", 1)[0].split()[1:]
        v = [float(x) for x in f]
        return (v[3] + (v[4] if len(v) > 4 else 0), sum(v)) if v else (0.0, 0.0)  # idle+iowait, total

    def mem(self) -> float:
        m = {}
        for line in self.read("/proc/meminfo").splitlines():
            k, _, rest = line.partition(":")
            m[k] = float(rest.split()[0]) if rest.split() else 0
        tot = m.get("MemTotal", 0)
        return 100 * (1 - m.get("MemAvailable", tot) / tot) if tot else 0.0

    def disk(self, path) -> float:
        try:
            s = os.statvfs(path)
        except OSError:
            return 0.0
        return 100 * (1 - s.f_bavail / s.f_blocks) if s.f_blocks else 0.0

    def temp(self) -> float | None:
        t = self.read("/sys/class/thermal/thermal_zone0/temp").strip()
        return int(t) / 1000 if t.lstrip("-").isdigit() else None

    def net(self) -> tuple[float, float]:
        rx = tx = 0.0
        for line in self.read("/proc/net/dev").splitlines()[2:]:
            name, _, rest = line.partition(":")
            if name.strip() == "lo" or not rest.split():
                continue
            f = rest.split()
            rx, tx = rx + float(f[0]), tx + float(f[8])
        return rx, tx

    def processes(self) -> list[dict]:
        """name, cpu ticks and resident kB of every process."""
        out = []
        for d in Path("/proc").iterdir() if Path("/proc").exists() else []:
            if not d.name.isdigit():
                continue
            st = self.read(d / "stat")
            if not st or ")" not in st:
                continue
            name = st[st.index("(") + 1:st.rindex(")")]
            f = st[st.rindex(")") + 2:].split()
            rss = 0
            for line in self.read(d / "status").splitlines():
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1])
            out.append({"pid": int(d.name), "name": name, "ticks": int(f[11]) + int(f[12]), "rss": rss})
        return out

    def biggest(self) -> list[tuple[str, int]]:
        """The largest things on the data partition: the music copied to the radio, the database."""
        out = []
        for p in (self.data_dir / "music", self.data_dir / "hmradio.db", self.data_dir / "hmradio.db-wal"):
            try:
                if p.is_dir():
                    n = sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and "share" not in f.parts)
                else:
                    n = p.stat().st_size
            except OSError:
                continue
            out.append((p.name, n))
        return sorted(out, key=lambda x: -x[1])


def service_of(proc: str) -> str:
    return {"mpd": "mpd", "shairport-sync": "shairport-sync", "go-librespot": "hmradio-spotify", "nqptp": "hmradio-nqptp",
            "python3": "hmradiod", "uvicorn": "hmradiod"}.get(proc, proc)


class Metrics:
    def __init__(self, store, settings, radio, system: System, notify=None):
        self.store, self.settings, self.radio, self.sys = store, settings, radio, system
        self.notify = notify  # callable(text): Telegram, or None
        with store.lock:
            store.db.executescript(SCHEMA)
        self.prev = None  # the last raw counters: cpu, net, process ticks
        self.current = {}
        self.over = {}  # alert key -> consecutive minutes over
        self.alerts = {}  # alert key -> {level, title, text, since}
        self.task = None
        self._song = None
        radio.on_change.append(self.on_state)

    def on_state(self, s: dict):
        key = (s.get("source"), s.get("title"), s.get("station")) if s.get("playing") else None
        if key and key != self._song:
            count("songs")
        self._song = key

    # ---------- sampling ----------
    def sample(self, now: float) -> dict:
        idle, total = self.sys.cpu_times()
        rx, tx = self.sys.net()
        procs = self.sys.processes()
        v = {"ram": self.sys.mem(), "disk_root": self.sys.disk("/"), "disk_data": self.sys.disk(str(self.sys.data_dir))}
        t = self.sys.temp()
        if t is not None:
            v["temp"] = t
        p = self.prev
        if p:
            dt = max(1.0, now - p["now"])
            dtotal = total - p["total"]
            v["cpu"] = 100 * (1 - (idle - p["idle"]) / dtotal) if dtotal > 0 else 0.0
            v["net_rx"] = max(0.0, rx - p["rx"]) / dt / 1000
            v["net_tx"] = max(0.0, tx - p["tx"]) / dt / 1000
            before = {x["pid"]: x["ticks"] for x in p["procs"]}
            self.top_cpu = max(procs, key=lambda x: x["ticks"] - before.get(x["pid"], x["ticks"]), default=None)
        self.top_ram = max(procs, key=lambda x: x["rss"], default=None)
        self.prev = {"now": now, "idle": idle, "total": total, "rx": rx, "tx": tx, "procs": procs}
        s = self.radio.state()
        if s.get("volume") is not None:
            v["volume"] = float(s["volume"])
        c = take_counts()
        for k in ("songs", "api_requests", "api_tokens", "api_errors", "telegram"):
            v[k] = float(c.get(k, 0))
        for src in ("radio", "library", "podcast", "catalogue", "spotify", "airplay"):
            v[f"play_{src}"] = float(TICK_S if s.get("playing") and s.get("source") == src else 0)
        return {k: round(x, 2) for k, x in v.items()}

    def write(self, now: float, values: dict):
        ts, hour = int(now), int(now) // 3600 * 3600
        with self.store.lock:
            db = self.store.db
            db.execute("BEGIN")
            for k, x in values.items():
                db.execute("INSERT INTO metrics_raw(ts,name,value) VALUES(?,?,?)", (ts, k, x))
                db.execute("INSERT INTO metrics_hour(ts,name,min,max,sum,n) VALUES(?,?,?,?,?,1) ON CONFLICT(name,ts) DO UPDATE "
                           "SET min=MIN(min,excluded.min), max=MAX(max,excluded.max), sum=sum+excluded.sum, n=n+1",
                           (hour, k, x, x, x))
            db.execute("DELETE FROM metrics_raw WHERE ts < ?", (ts - RAW_DAYS * 86400,))
            db.execute("COMMIT")

    def series(self, name: str, rng: str, now: float | None = None) -> list[list]:
        span, step, table = RANGES[rng]
        now = now or time.time()
        if table == "raw":
            rows = self.store.q("SELECT (ts/?)*? AS t, MIN(value) AS lo, AVG(value) AS av, MAX(value) AS hi FROM metrics_raw "
                                "WHERE name=? AND ts>=? GROUP BY t ORDER BY t", (step, step, name, int(now - span)))
        else:
            rows = self.store.q("SELECT (ts/?)*? AS t, MIN(min) AS lo, SUM(sum)/SUM(n) AS av, MAX(max) AS hi FROM metrics_hour "
                                "WHERE name=? AND ts>=? GROUP BY t ORDER BY t", (step, step, name, int(now - span)))
        return [[r["t"], round(r["lo"], 2), round(r["av"], 2), round(r["hi"], 2)] for r in rows]

    def tokens_today(self, now: float) -> float:
        lt = time.localtime(now)
        midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        return self.store.q("SELECT COALESCE(SUM(value),0) AS n FROM metrics_raw WHERE name='api_tokens' AND ts>=?",
                            (int(midnight),))[0]["n"]

    # ---------- alerts ----------
    def checks(self, v: dict, now: float) -> dict:
        """key -> (value as a share of its threshold in %, threshold, title, cause and fix)."""
        s = self.settings
        out = {}
        if "cpu" in v:
            top = getattr(self, "top_cpu", None)
            who = f"{top['name']} uses the most" if top else "no single process stands out"
            out["cpu"] = (v["cpu"], s.get("alerts.cpu"), "CPU busy",
                          f"CPU at {v['cpu']:.0f}%: {who}. Restart {service_of(top['name']) if top else 'the radio'} "
                          f"if it stays like this.")
        top = getattr(self, "top_ram", None)
        out["ram"] = (v["ram"], s.get("alerts.ram"), "Memory nearly full",
                      f"Memory at {v['ram']:.0f}%: {top['name'] if top else 'a process'} holds the most "
                      f"({(top['rss'] if top else 0) // 1024} MB). Restart {service_of(top['name']) if top else 'the radio'}.")
        disk = max(v["disk_root"], v["disk_data"])
        big = self.sys.biggest()
        what = ", ".join(f"{n} {b // 1_000_000} MB" for n, b in big[:2]) or "nothing large of the radio's own"
        out["disk"] = (disk, s.get("alerts.disk"), "Disk nearly full",
                       f"Disk at {disk:.0f}% (largest: {what}). Clear the play history, move the music to the share "
                       f"(Settings › Music), or use a larger card.")
        cap = s.get("alerts.api_tokens_day")
        if cap:
            used = self.tokens_today(now)
            out["api"] = (100 * used / cap, 100, "Assistant usage high",
                          f"{used:.0f} of {cap} API tokens today. Pick a cheaper model (Settings › Assistant), ask it less, "
                          f"or raise the daily limit (Settings › Alerts).")
        return out

    def evaluate(self, v: dict, now: float) -> list[tuple[str, str]]:
        """Update the alerts; returns the Telegram messages to send: ("start"|"end", text)."""
        msgs = []
        for key, (val, limit, title, text) in self.checks(v, now).items():
            if not limit:
                continue
            if key in self.alerts:
                if val < limit - HYSTERESIS:
                    del self.alerts[key]
                    self.over[key] = 0
                    msgs.append(("end", f"✅ {title}: resolved ({val:.0f}%)."))
                else:
                    self.alerts[key]["text"] = text
                continue
            self.over[key] = self.over.get(key, 0) + 1 if val >= limit else 0
            if self.over[key] >= (1 if key == "api" else ALERT_MINUTES):
                self.alerts[key] = {"key": f"alert:{key}", "level": "yellow", "title": title, "text": text, "since": now}
                msgs.append(("start", f"⚠️ {title}\n{text}"))
        return msgs

    def items(self) -> list[dict]:
        return list(self.alerts.values())

    async def tick(self, now: float | None = None):
        now = now or time.time()
        v = await asyncio.to_thread(self.sample, now)
        await asyncio.to_thread(self.write, now, v)
        self.current = {"ts": now, "values": v}
        for _, text in self.evaluate(v, now):
            if self.notify:
                try:
                    await asyncio.to_thread(self.notify, text)
                except Exception as e:  # noqa: BLE001 - an alert that cannot be sent still shows on the light
                    log.info("alert not sent: %s", e)

    def status(self) -> dict:
        v = self.current.get("values", {})
        return {"ts": self.current.get("ts"), "metrics": [{"name": k, "label": METRICS[k][0], "unit": METRICS[k][1],
                                                            "value": v.get(k)} for k in METRICS],
                "alerts": self.items(), "tokens_today": self.tokens_today(time.time())}

    async def run(self):
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("metrics")
            await asyncio.sleep(TICK_S)

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self.run())
