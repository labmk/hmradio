"""A tiny stand-in for the hmradiod HTTP API, for rendering the web UI without a daemon.

Stdlib only. Serves hmradiod/static at the site root (like the real daemon) and canned JSON for
every route in docs/architecture.md, including a hand-rolled WS /api/events. Every request is
logged so a test can assert what the UI sent.
"""
import base64
import hashlib
import json
import mimetypes
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

STATIC = Path(__file__).resolve().parents[2] / "hmradiod" / "static"
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")

ART = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 160">'
    '<rect width="160" height="160" fill="#192d48"/>'
    '<path d="M0 128 48 78 83 120 122 67 160 113V160H0Z" fill="#25585d"/>'
    '<path d="M0 151 53 114 99 143 160 100V160H0Z" fill="#4a8374"/>'
    '<circle cx="87" cy="58" r="29" fill="#f3bf80"/>'
    '<path d="M8 80H64M107 67h38M31 53h29M109 87h30" fill="none" stroke="#192d48" stroke-width="2"/>'
    '<path d="m22 27 3-7 3 7-3 7zm112 10 3-7 3 7-3 7z" fill="#f6dbac"/>'
    '</svg>'
)


def track(n, title, artist="Miles Davis", album="Kind of Blue", dur=300):
    return {"uri": f"file:///music/{artist}/{album}/{n:02d}.flac", "title": title, "artist": artist,
            "album": album, "duration": dur, "track": n}


ALBUM = [track(1, "So What", dur=562), track(2, "Freddie Freeloader", dur=589),
         track(3, "Blue in Green", dur=337), track(4, "All Blues", dur=693),
         track(5, "Flamenco Sketches with an exceptionally long title that must be cut off with an ellipsis", dur=566)]


class Mock:
    def __init__(self):
        self.httpd = None
        self.cond = threading.Condition()
        self.reset()

    def reset(self, auth="signed_in", ws=True, playing=True):
        self.log = []
        self.ws_enabled = ws
        self.down = False   # answer every /api route with 503, like a daemon that is restarting
        self.page_version = "0.1.0"  # stamped into index.html, like the daemon; another value = an old page
        self.update_ok = False  # how the last update ended
        self.stop = False
        self.auth = {"configured": auth != "setup", "signed_in": auth == "signed_in"}
        self.stations = [
            {"id": "s1", "name": "Radio Paradise", "url": "http://stream.example/rp", "favicon": "/mock-art.svg", "country": "US", "codec": "FLAC", "bitrate": 1411},
            {"id": "s2", "name": "SomaFM Groove Salad", "url": "http://stream.example/gs", "favicon": "", "country": "US", "codec": "MP3", "bitrate": 128},
            {"id": "s3", "name": "BBC World Service, a station with a very long name that has to truncate nicely", "url": "http://stream.example/bbc", "favicon": "", "country": "GB", "codec": "AAC", "bitrate": 96},
            {"id": "s4", "name": "Jazz FM", "url": "http://stream.example/jazz", "favicon": "", "country": "", "codec": "", "bitrate": 0},
        ]
        self.settings = {
            "name": "Kitchen radio", "output": "miniamp", "max_volume": 80, "keypad_on": True,
            "layout": {"font": "mono", "rows": 2}, "share_url": "", "share_password": "", "auto_update": True,
            "assistant.provider": "openai", "assistant.model": "",
        }
        self.state = self.playing_state() if playing else self.idle_state()
        self.ver = 0
        self.tokens = [{"id": 1, "name": "Home Assistant", "created": 1797600000, "last_used": 1797660000}]
        self.chats = [{"id": 42, "name": "Anna (@anna)", "state": "waiting", "seen": 1797660000},
                      {"id": 7, "name": "Ben", "state": "approved", "seen": 1797500000, "approved": 1797500100}]
        self.alarm = {"enabled": True, "hour": 6, "minute": 55, "days": [0, 1, 2, 3, 4], "station": None, "volume": 30,
                      "skip_holidays": False}

    def schema(self):
        return [
            {"key": "name", "type": "string", "label": "Radio name", "group": "General", "default": "HMRadio"},
            {"key": "output", "type": "enum", "label": "Speakers", "group": "Sound", "default": "jack",
             "choices": [{"value": "jack", "label": "3.5 mm jack"}, {"value": "miniamp", "label": "HiFiBerry MiniAmp (2 × 3 W)"}, {"value": "hdmi", "label": "HDMI"}]},
            {"key": "max_volume", "type": "int", "label": "Maximum volume", "group": "Sound", "default": 100, "min": 10, "max": 100},
            {"key": "keypad_on", "type": "bool", "label": "Use a USB keypad", "group": "Buttons", "default": True},
            {"key": "layout", "type": "json", "label": "Button layout", "group": "Buttons", "default": {}},
            {"key": "share_url", "type": "string", "label": "Music share", "group": "Music share", "default": ""},
            {"key": "share_password", "type": "string", "label": "Share password", "group": "Music share", "default": "", "secret": True},
            {"key": "auto_update", "type": "bool", "label": "Update automatically", "group": "Updates", "default": True},
            {"key": "update.window", "type": "string", "label": "Update window (local time, HH:MM-HH:MM)", "group": "Updates",
             "default": "03:00-05:00"},
            {"key": "assistant.provider", "type": "enum", "label": "Assistant for free text", "group": "Assistant", "default": "none",
             "choices": [{"value": "none", "label": "None"}, {"value": "openai", "label": "OpenAI"}]},
            {"key": "assistant.key", "type": "string", "label": "API key", "group": "Assistant", "default": "", "secret": True,
             "test": "/api/assistant/test"},
            {"key": "assistant.model", "type": "string", "label": "Model", "group": "Assistant", "default": "",
             "choices_from": "/api/assistant/models"},
        ]

    @staticmethod
    def playing_state():
        return {"source": "library", "playing": True, "title": "Blue in Green", "artist": "Miles Davis", "album": "Kind of Blue",
                "station": "", "art": "/mock-art.svg", "elapsed": 83, "duration": 337, "volume": 42, "name": "Kitchen radio",
                "sources": {"spotify": {"available": True}, "airplay": {"available": True}}}

    @staticmethod
    def idle_state():
        return {"source": None, "playing": False, "title": "", "artist": "", "album": "", "station": "", "art": "",
                "elapsed": 0, "duration": 0, "volume": 30, "name": "Kitchen radio",
                "sources": {"spotify": {"available": True}, "airplay": {"available": False}}}

    def set_state(self, **kw):
        with self.cond:
            self.state = {**self.state, **kw}
            self.ver += 1
            self.cond.notify_all()

    def calls(self, method, prefix):
        return [e for e in self.log if e[0] == method and e[1].startswith(prefix)]

    def start(self):
        mock = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def send(self, code, body=b"", ctype="application/json", extra=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def js(self, obj, code=200):
                self.send(code, json.dumps(obj).encode())

            def body(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                try:
                    return json.loads(raw) if raw else {}
                except ValueError:
                    return {}

            def need_auth(self):
                if mock.auth["signed_in"]:
                    return False
                self.js({"detail": "Sign in first"}, 401)
                return True

            def do_GET(self):
                self.route("GET")

            def do_POST(self):
                self.route("POST")

            def do_PUT(self):
                self.route("PUT")

            def do_DELETE(self):
                self.route("DELETE")

            def route(self, method):
                u = urlparse(self.path)
                p = unquote(u.path)
                qs = {k: v[0] for k, v in parse_qs(u.query).items()}
                body = self.body() if method in ("POST", "PUT") else None
                if p.startswith("/api/") and p != "/api/events":
                    mock.log.append((method, p + (("?" + u.query) if u.query else ""), body))
                if p == "/api/events":
                    return self.ws()
                if not p.startswith("/api/"):
                    return self.static(p)
                return self.api(method, p, qs, body)

            def static(self, p):
                if p == "/mock-art.svg":
                    return self.send(200, ART.encode(), "image/svg+xml")
                if p == "/":
                    p = "/index.html"
                f = (STATIC / p.lstrip("/")).resolve()
                if not str(f).startswith(str(STATIC)) or not f.is_file():
                    return self.send(404, b"not found", "text/plain")
                ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
                data = f.read_bytes()
                if f.name == "index.html":
                    data = data.replace(b"__VERSION__", mock.page_version.encode())
                self.send(200, data, ctype)

            def api(self, m, p, qs, b):
                s = mock.state
                if mock.down:
                    return self.js({"detail": "restarting"}, 503)
                if p == "/api/health":
                    return self.js({"ok": True, "version": "0.1.0", "db": True})
                if p == "/api/state":
                    return self.js(s)
                if p.startswith("/api/player/") and m == "POST":
                    act = p.rsplit("/", 1)[1]
                    if act in ("toggle", "play", "pause"):
                        mock.set_state(playing=(not s["playing"]) if act == "toggle" else act == "play")
                    return self.js({"ok": True})
                if p == "/api/volume" and m == "POST":
                    mock.set_state(volume=int(b.get("level", 0)))
                    return self.js({"ok": True})
                if p == "/api/alarm":
                    if m == "PUT":
                        if not (0 <= b.get("hour", 0) <= 23 and 0 <= b.get("minute", 0) <= 59):
                            return self.js({"detail": "hour: a whole number 0 to 23"}, 400)
                        mock.alarm.update(b)
                    a = mock.alarm
                    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
                    d = a["days"]
                    days = "once" if not d else "Mon–Fri" if d == [0, 1, 2, 3, 4] else ", ".join(names[i] for i in d)
                    text = f"Alarm {'on' if a['enabled'] else 'off'}: {a['hour']:02d}:{a['minute']:02d}, {days}"
                    return self.js({**a, "text": text, "next": "2026-12-21T06:55:00" if a["enabled"] else None,
                                    "holidays": {"calendars": 1, "error": ""}, "skipped": {
                                        "title": "Weihnachtsferien", "until": "2027-01-09T00:00:00"} if a["skip_holidays"] else None})
                if p == "/api/metrics":
                    if self.need_auth():
                        return
                    names = [("cpu", "CPU", "%", 23.4), ("ram", "Memory", "%", 61.0), ("disk_root", "Disk: system", "%", 48.0),
                             ("disk_data", "Disk: data", "%", 12.0), ("temp", "Temperature", "°C", 51.5), ("net_rx", "Network in", "kB/s", 18.2),
                             ("net_tx", "Network out", "kB/s", 1.1), ("songs", "Songs started", "/min", 0), ("volume", "Volume", "", 30),
                             ("play_radio", "Play time: radio", "s", 60), ("api_requests", "API requests", "/min", 0),
                             ("api_tokens", "API tokens", "/min", 0), ("api_errors", "API errors", "/min", 0), ("telegram", "Telegram messages", "/min", 1)]
                    return self.js({"ts": 1797600000, "tokens_today": 4321, "metrics": [{"name": n, "label": l, "unit": u, "value": v} for n, l, u, v in names],
                                    "alerts": [{"key": "alert:disk", "level": "yellow", "title": "Disk nearly full", "since": 1797590000,
                                                "text": "Disk at 93% (largest: music 9000 MB). Clear the play history, move the music to the share (Settings › Music), or use a larger card."}]})
                if p == "/api/metrics/series":
                    if self.need_auth():
                        return
                    import math
                    t0 = 1797513600
                    return self.js({"points": [[t0 + i * 300, 10 + 8 * math.sin(i / 20), 20 + 10 * math.sin(i / 20), 35 + 12 * math.sin(i / 20)] for i in range(288)]})
                if p == "/api/catalogues":
                    return self.js({"items": [{"id": "archive", "name": "Internet Archive", "kind": "albums", "ready": True, "why": ""},
                                              {"id": "fma", "name": "Free Music Archive", "kind": "albums", "ready": True, "why": ""},
                                              {"id": "jamendo", "name": "Jamendo", "kind": "tracks", "ready": False, "why": "Jamendo needs its key under Settings › Free music"},
                                              {"id": "soundcloud", "name": "SoundCloud", "kind": "tracks", "ready": False, "why": "SoundCloud needs its key"}]})
                if p.startswith("/api/catalogues/") and "/search" in p:
                    return self.js({"albums": [{"id": "AEM004_RAUL-7080", "title": "AEM004 RAUL", "artist": "RAUL", "art": ""}], "tracks": []})
                if p.startswith("/api/catalogues/") and "/album/" in p:
                    return self.js({"id": "AEM004_RAUL-7080", "title": "AEM004 RAUL", "artist": "RAUL", "art": "", "tracks": [
                        {"title": "Campaign Trail Mix", "artist": "RAUL", "album": "AEM004 RAUL", "duration": 293, "url": "https://archive.org/download/x/1.mp3", "art": ""},
                        {"title": "Latin America", "artist": "RAUL", "album": "AEM004 RAUL", "duration": 202, "url": "https://archive.org/download/x/2.mp3", "art": ""}]})
                if p == "/api/catalogues/play" and m == "POST":
                    return self.js({"ok": True, "tracks": 2})
                if p == "/api/podcasts" and m == "GET":
                    return self.js({"items": [{"id": 1, "title": "Night Talk", "author": "A. Host", "image": "", "feed": "https://ex.example/feed", "checked": 0, "error": "", "new": 2},
                                              {"id": 2, "title": "Old Show", "author": "", "image": "", "feed": "https://ex.example/old", "checked": 0, "error": "the feed did not load: 404", "new": 0}]})
                if p == "/api/podcasts/1" and m == "GET":
                    return self.js({"show": {"id": 1, "title": "Night Talk", "new": 2},
                                    "episodes": [{"id": 11, "title": "Three: a very long episode title that has to stop before the row ends", "published": 1796292000, "duration": 3600, "position": 0, "played": 0, "new": 1},
                                                 {"id": 12, "title": "Two", "published": 1796205600, "duration": 3600, "position": 754, "played": 0, "new": 0},
                                                 {"id": 13, "title": "One", "published": 1796119200, "duration": 1800, "position": 0, "played": 1, "new": 0}]})
                if p == "/api/podcasts/search":
                    return self.js({"results": [{"title": "Night Talk", "author": "A. Host", "feed": "https://ex.example/feed", "image": ""},
                                                {"title": "Morning Facts", "author": "B", "feed": "https://ex.example/m", "image": ""}]})
                if p.startswith("/api/podcasts/") and p.endswith("/seen") and m == "POST":
                    return self.js({"ok": True})
                if p.startswith("/api/episodes/") and m == "POST":
                    return self.js({"id": 12, "start": 754})
                if p == "/api/stations" and m == "GET":
                    return self.js(mock.stations)
                if p == "/api/stations" and m == "POST":
                    if not b.get("name") or not b.get("url"):
                        return self.js({"detail": "Name and address are required"}, 422)
                    mock.stations.append({"id": f"n{len(mock.stations) + 1}", **b})
                    return self.js({"id": mock.stations[-1]["id"]})
                if p == "/api/stations/order" and m == "POST":
                    by = {x["id"]: x for x in mock.stations}
                    mock.stations = [by[i] for i in b["ids"]]
                    return self.js({"ok": True})
                if p == "/api/stations/search":
                    q = qs.get("q", "").lower()
                    if "jazz" in q:
                        return self.js([
                            {"name": "Jazz FM", "url": "http://stream.example/jazz", "favicon": "", "country": "UK", "codec": "MP3", "bitrate": 128},
                            {"name": "Smooth Jazz Florida", "url": "http://stream.example/sjf", "favicon": "/mock-art.svg", "country": "US", "codec": "AAC", "bitrate": 64},
                            {"name": "Radio Swiss Jazz", "url": "http://stream.example/rsj", "favicon": "", "country": "CH", "codec": "MP3", "bitrate": 128}])
                    return self.js([])
                if p == "/api/recommendations":
                    return self.js({"artist": "Miles Davis", "tags": ["jazz", "modal jazz"], "error": "", "tracks": [ALBUM[0], ALBUM[4]],
                                    "stations": [{"name": "Radio Swiss Jazz", "url": "http://stream.example/rsj", "favicon": "/mock-art.svg",
                                                  "country": "CH", "codec": "MP3", "bitrate": 128}]})
                if p == "/api/stations/play" and m == "POST":
                    mock.set_state(source="radio", playing=True, title="", station=b["name"], artist="", album="", art="", duration=0, elapsed=0)
                    return self.js({"ok": True})
                if p.startswith("/api/stations/"):
                    rest = p[len("/api/stations/"):]
                    if rest.endswith("/play") and m == "POST":
                        sid = rest[:-5]
                        st = next((x for x in mock.stations if x["id"] == sid), None)
                        if st:
                            mock.set_state(source="radio", playing=True, title="", station=st["name"], artist="", album="", art="", duration=0, elapsed=0)
                        return self.js({"ok": True})
                    if m == "DELETE":
                        mock.stations = [x for x in mock.stations if x["id"] != rest]
                        return self.js({"ok": True})
                if p == "/api/library/browse":
                    path = qs.get("path", "")
                    if path == "":
                        return self.js({"dirs": [{"path": "Jazz", "name": "Jazz"}, {"path": "Rock", "name": "Rock"}], "tracks": [track(1, "Loose track at the top", "Various", "Singles", 201)]})
                    if path == "Jazz":
                        return self.js({"dirs": [{"path": "Jazz/Kind of Blue", "name": "Kind of Blue"}], "tracks": ALBUM[:2]})
                    if path == "Rock":
                        return self.js({"dirs": [], "tracks": []})
                    return self.js({"dirs": [], "tracks": ALBUM})
                if p == "/api/library/artists":
                    return self.js(["Miles Davis", "John Coltrane", "Nino Rota"])
                if p == "/api/library/albums":
                    return self.js(["Kind of Blue", "Sketches of Spain"])
                if p == "/api/library/album":
                    return self.js({"tracks": ALBUM})
                if p.startswith("/api/telegram/chats"):
                    if self.need_auth():
                        return
                    cid = p.split("/")[4] if p.count("/") >= 4 else None
                    if m == "POST":
                        for c in mock.chats:
                            if str(c["id"]) == cid:
                                c.update(state="approved", approved=1797670000)
                        return self.js({"ok": True})
                    if m == "DELETE":
                        mock.chats = [c for c in mock.chats if str(c["id"]) != cid]
                        return self.js({"ok": True})
                    return self.js({"items": mock.chats})
                if p == "/api/tokens" or p.startswith("/api/tokens/"):
                    if self.need_auth():
                        return
                    if m == "POST":
                        t = {"id": len(mock.tokens) + 1, "name": b.get("name") or "Home Assistant", "created": 1797670000, "last_used": None}
                        mock.tokens.append(t)
                        return self.js({**t, "token": "hmr_mockTokenThatIsLongEnoughToWrapOnAPhoneScreen0123456789"})
                    if m == "DELETE":
                        mock.tokens = [t for t in mock.tokens if str(t["id"]) != p.rsplit("/", 1)[1]]
                        return self.js({"ok": True})
                    return self.js({"items": mock.tokens})
                if p == "/api/backup/nightly":
                    if self.need_auth():
                        return
                    return self.js({"share": True, "on": True, "ok": True, "ts": 1797600000, "file": "HMRadio-2026-12-19.json"})
                if p == "/api/assistant/models" and m == "POST":
                    if self.need_auth():
                        return
                    return self.js({"auto": "gpt-5.2-mini", "models": [{"id": "gpt-5.2-mini", "tier": "cheap"}, {"id": "gpt-5.2", "tier": "larger"}]})
                if p == "/api/assistant/test" and m == "POST":
                    if self.need_auth():
                        return
                    return self.js({"ok": True, "model": "gpt-5.2-mini", "automatic": True, "tier": "cheap", "reply": "ready",
                                    "models": [{"id": "gpt-5.2-mini", "tier": "cheap"}, {"id": "gpt-5.2", "tier": "larger"}]})
                if p == "/api/attention":
                    if self.need_auth():
                        return
                    return self.js({"level": "red", "red": 1, "yellow": 1, "checked_at": 1797660000, "version": "0.1.0", "items": [
                        {"key": "power:volt", "level": "red", "title": "Power", "since": 1797650000,
                         "text": "Under-voltage: the power supply is too weak"},
                        {"key": "update", "level": "yellow", "title": "Update available", "since": None, "action": "update",
                         "text": "Version 0.2.0 is ready; 0.1.0 is installed."}]})
                if p == "/api/history":
                    return self.js({"items": [
                        {"ts": 1766130000, "event": "play", "source": "radio", "title": "Song", "artist": "Band",
                         "station": "Jazz FM", "cause": "alarm"},
                        {"ts": 1766129000, "event": "stop", "source": "airplay", "title": "", "artist": "", "station": "",
                         "cause": "AirPlay"}]})
                if p == "/api/library/search":
                    q = qs.get("q", "").lower()
                    return self.js({"tracks": [t for t in ALBUM if q in t["title"].lower()]})
                if p == "/api/library/play" and m == "POST":
                    mock.set_state(source="library", playing=True, title="Played", station="")
                    return self.js({"ok": True})
                if p == "/api/queue":
                    return self.js({"tracks": ALBUM, "pos": 2})
                if p == "/api/auth/status":
                    return self.js(mock.auth)
                if p == "/api/auth/setup" and m == "POST":
                    mock.auth = {"configured": True, "signed_in": False}
                    return self.js({"ok": True})
                if p == "/api/auth/login" and m == "POST":
                    if b.get("passphrase") == "correct horse":
                        mock.auth["signed_in"] = True
                        return self.js({"ok": True})
                    return self.js({"detail": "Wrong passphrase"}, 401)
                if p == "/api/auth/logout" and m == "POST":
                    mock.auth["signed_in"] = False
                    return self.js({"ok": True})
                if p == "/api/settings":
                    if self.need_auth():
                        return
                    if m == "PUT":
                        mock.settings.update(b)
                        return self.js({"ok": True})
                    vals = {k: ("" if k == "share_password" else v) for k, v in mock.settings.items()}
                    return self.js({"schema": mock.schema(), "values": vals})
                if p in ("/api/library/update", "/api/system/reboot", "/api/system/sound-test") and m == "POST":
                    if self.need_auth():
                        return
                    return self.js({"ok": True})
                if p.startswith("/api/system/health") or p in ("/api/system/notify/test", "/api/system/protect"):
                    if self.need_auth():
                        return
                    if p == "/api/system/notify/test" or p == "/api/system/protect":
                        return self.js({"ok": True})
                    return self.js({"checked_at": 1797660000, "queued": 0, "send_error": "", "channel": True,
                                    "issues": [{"key": "power:volt", "since": 1797650000,
                                                "text": "Under-voltage: the power supply is too weak"}],
                                    "rootfs": {"protected": True, "read_only": True, "data": True, "holders": [],
                                               "reboot_needed": False, "repart_pending": False, "repart_log": ""}})
                if p == "/api/system/update":
                    if self.need_auth():
                        return
                    if m == "POST":
                        return self.js({"ok": True})
                    return self.js({"installed": "0.1.0", "candidate": "0.2.0", "last_run": "2026-12-17T15:05:00", "running": False, "ok": mock.update_ok,
                                    "error": "" if mock.update_ok else "apt-get install failed: E: boom", "auto": True, "window": "03:00-05:00"})
                return self.js({"detail": "no such route"}, 404)

            def ws(self):
                key = self.headers.get("Sec-WebSocket-Key")
                if not mock.ws_enabled or not key:
                    return self.send(403, b"no sockets here", "text/plain")
                accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
                self.send_response(101)
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", accept)
                self.end_headers()
                self.close_connection = True
                last = -1

                def frame(op, data):
                    n = len(data)
                    head = bytes([0x80 | op]) + (bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n))
                    self.wfile.write(head + data)
                    self.wfile.flush()
                try:
                    while not mock.stop and mock.ws_enabled:
                        with mock.cond:
                            mock.cond.wait_for(lambda: mock.ver != last, timeout=1)
                            ver, st = mock.ver, mock.state
                        if ver != last:
                            frame(1, json.dumps(st).encode())
                            last = ver
                        else:
                            frame(9, b"")
                except OSError:
                    pass

        class Quiet(ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass  # a browser closing a socket mid-request is not news

        self.httpd = Quiet(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self):
        self.stop = True
        with self.cond:
            self.cond.notify_all()
        self.httpd.shutdown()
