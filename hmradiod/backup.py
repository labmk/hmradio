"""Backup and restore: one JSON file with the settings, the stations, the alarm and, on request,
the secrets and the play history. A restore on a fresh radio brings all of it back.

Station ids are not kept: a restore replaces the station list and the alarm's station is mapped to
the station it named. Everything is validated before anything is written, so a bad file changes
nothing. A file without secrets keeps the radio's own (a secret left empty is never written).

The nightly copy goes to the music share (`HMRadio backups/`, the newest 14 kept), without secrets,
once in each update window. The share stays mounted read-only; the root helper remounts it to write.
"""
import asyncio
import json
import logging
import time

from . import alarm as alarm_mod
from . import updates
from .settings import BY_KEY, SCHEMA, Invalid, validate

log = logging.getLogger(__name__)

FORMAT = "hmradio-backup"
LAST_KEY = "backup_last"
TICK_S = 600


def export(store, settings, version: str, secrets=False, history=False) -> dict:
    values = settings.values(reveal=True)
    out = {
        "format": FORMAT, "version": 1, "app_version": version, "created": time.time(), "secrets": bool(secrets),
        "settings": {s["key"]: values[s["key"]] for s in SCHEMA if secrets or not s.get("secret")},
        "stations": [{"id": s["id"], "name": s["name"], "url": s["url"], "favicon": s["favicon"]}
                     for s in store.stations()],
        "alarm": {k: v for k, v in (store.get("alarm") or {}).items() if k in alarm_mod.DEFAULT},
        "podcasts": _podcasts(store),
    }
    if history:
        out["history"] = list(reversed(store.history(10 ** 6)))
    return out


def _podcasts(store) -> list:
    try:
        return store.q("SELECT feed, title, author, image FROM podcasts ORDER BY id")
    except Exception:  # noqa: BLE001 - a store without the podcasts table (tests, an old radio)
        return []


def _check(data) -> tuple[dict, list, dict, list]:
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise Invalid("not an HMRadio backup file")
    if data.get("version") != 1:
        raise Invalid(f"backup format {data.get('version')} is newer than this radio; update the radio first")
    raw = data.get("settings") or {}
    stations = data.get("stations") or []
    alarm = data.get("alarm") or {}
    history = data.get("history") or []
    if not isinstance(raw, dict) or not isinstance(stations, list) or not isinstance(alarm, dict) or not isinstance(history, list):
        raise Invalid("the backup file is damaged")
    clean = {}
    for k, v in raw.items():
        if k not in BY_KEY:
            continue  # a setting this version no longer has
        if BY_KEY[k].get("secret") and v == "":
            continue
        clean[k] = validate(k, v)
    for s in stations:
        if not (isinstance(s, dict) and isinstance(s.get("name"), str) and isinstance(s.get("url"), str)
                and s["name"].strip() and s["url"].startswith(("http://", "https://"))):
            raise Invalid("a station in the backup has no name or no http(s) address")
    a = {k: v for k, v in alarm.items() if k in alarm_mod.DEFAULT}
    if a.get("station") is not None and a["station"] not in {s.get("id") for s in stations}:
        a["station"] = None
    alarm_mod.validate({k: v for k, v in a.items() if k != "station"})
    pods = data.get("podcasts") or []
    if not isinstance(pods, list) or not all(isinstance(p, dict) and isinstance(p.get("feed"), str)
                                             and p["feed"].startswith(("http://", "https://")) for p in pods):
        raise Invalid("a podcast in the backup has no feed address")
    for h in history:
        if not (isinstance(h, dict) and isinstance(h.get("ts"), (int, float)) and isinstance(h.get("event"), str)):
            raise Invalid("the play history in the backup is damaged")
    return clean, stations, a, history


def restore(store, settings, alarm, data) -> dict:
    """Validate the whole file, then replace stations and alarm and write the settings."""
    clean, stations, a, history = _check(data)
    for s in store.stations():
        store.delete_station(s["id"])
    ids = {}
    for s in stations:
        ids[s.get("id")] = store.add_station(s["name"].strip()[:100], s["url"][:500], str(s.get("favicon") or "")[:500])
    if a.get("station") is not None:
        a["station"] = ids.get(a["station"])
    alarm.update(a)
    changed = settings.update(clean)
    pods = data.get("podcasts") or []
    for p in pods:  # the episodes come with the next feed check
        store.x("INSERT OR IGNORE INTO podcasts(feed,title,author,image,added,checked) VALUES(?,?,?,?,?,0)",
                (p["feed"][:2000], str(p.get("title") or p["feed"])[:200], str(p.get("author") or "")[:200],
                 str(p.get("image") or "")[:2000], time.time()))
    if history:
        for h in history:
            store.add_history(h["ts"], h["event"], *(str(h.get(k) or "") for k in ("source", "title", "artist", "station", "cause")))
    return {"changed": changed, "stations": len(stations), "history": len(history), "podcasts": len(pods), "secrets": bool(data.get("secrets"))}


def filename(name: str, when: float | None = None) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in name).strip("-") or "hmradio"
    return f"{safe}-{time.strftime('%Y-%m-%d', time.localtime(when))}.json"


class Nightly:
    """Once per update window, a copy without secrets to the music share."""

    def __init__(self, store, settings, helper, version):
        self.store, self.settings, self.helper, self.version = store, settings, helper, version
        self.task = None

    @property
    def last(self) -> dict:
        return self.store.get(LAST_KEY) or {}

    @property
    def last_error(self) -> str:
        if not self.settings.get("library.share") or not self.settings.get("backup.nightly"):
            return ""
        return self.last.get("error", "")

    async def copy(self, now: float | None = None) -> dict:
        now = now or time.time()
        data = export(self.store, self.settings, self.version, secrets=False, history=False)
        body = json.dumps({"name": filename(self.settings.get("name"), now), "data": data}).encode()
        try:
            await self.helper("backup-copy", stdin=body)
            res = {"ts": now, "ok": True, "error": "", "file": json.loads(body)["name"]}
        except (RuntimeError, OSError) as e:
            res = {"ts": now, "ok": False, "error": f"The nightly copy to the share failed: {e}"[:300], "file": ""}
        self.store.put(LAST_KEY, res)
        return res

    async def tick(self, now: float | None = None):
        now = now or time.time()
        spec = self.settings.get("update.window")
        if not (self.settings.get("library.share") and self.settings.get("backup.nightly")):
            return None
        if updates.inside(spec, now) and (self.last.get("ts") or 0) < updates.window_start(spec, now):
            return await self.copy(now)
        return None

    async def run(self):
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("nightly backup")
            await asyncio.sleep(TICK_S)

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self.run())
