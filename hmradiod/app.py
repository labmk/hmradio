"""HTTP API and the PWA."""
import asyncio
import json
import logging
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse

from . import alarm as alarm_mod, backup, mcp as mcp_mod, catalogues as cat_mod, hass as hass_mod, health, holidays as holidays_mod, metrics as metrics_mod, podcasts as podcasts_mod, notify, rootfs, system, updates, version
from .actions import Actions
from .bot import Bot
from .chats import Chats
from .recommend import DIRECTORY, Recommend, station_row
from .auth import COOKIE, Auth, Tokens
from .config import Paths
from .core import Radio
from .inputs import Inputs
from .keypad import Keypad
from .mpdclient import MPD, MPDError
from .llm import Model, Unreachable
from .settings import SCHEMA, Invalid, Settings
from .settings import Invalid as SettingsInvalid, validate as validate_setting
from .sources import AirPlay, Spotify
from .store import Store

log = logging.getLogger("hmradio")
ATTENTION_UPDATE_TTL = 600  # s: apt is asked about updates at most this often


def rootfs_status() -> dict | None:
    """None where the radio's partitions are not set up (development, tests)."""
    if not Path("/usr/sbin/hmradio-rootfs").exists():
        return None
    try:
        return rootfs.status()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def track(item: dict) -> dict:
    return {"uri": item.get("file", ""), "title": item.get("Title") or item.get("file", "").rsplit("/", 1)[-1],
            "artist": item.get("Artist", ""), "album": item.get("Album", ""),
            "duration": float(item.get("duration", 0) or 0), "track": item.get("Track", "")}


def create_app(paths: Paths | None = None, radio_factory=None, start_tasks=True) -> FastAPI:
    paths = paths or Paths.from_env()
    store = Store(paths.state / "hmradio.db")
    settings = Settings(store)
    auth = Auth(store)
    tokens = Tokens(store)
    helper = system.Helper(paths.helper)
    mpd = MPD(paths.mpd)

    def make_radio():
        r = Radio(store, settings, system.Volume(settings), helper, mpd)
        r.spotify = Spotify(paths.spotify_api, r.spotify_event)
        r.airplay = AirPlay(paths.airplay_pipe, r.airplay_event)
        return r

    radio: Radio = (radio_factory or (lambda: make_radio()))()
    holidays = holidays_mod.Holidays(settings, store)
    alarm = alarm_mod.Alarm(store, lambda a: actions.ring(a), holidays=holidays)
    holidays.on_change.append(alarm.holidays_changed)
    radio.alarm = alarm.view

    def alarm_changed(_):
        """The alarm is part of the state: tell the open pages and Home Assistant."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # a restore works in a thread; its route tells them
        radio.emit()
    alarm.on_change.append(alarm_changed)
    actions = Actions(radio, store, alarm, mpd, tone_path=paths.state / "alarm-tone.wav")
    chats = Chats(store)
    bot = Bot(settings, actions, chats=chats)
    nightly = backup.Nightly(store, settings, helper, version())
    pods = podcasts_mod.Podcasts(store, radio, mpd)
    hass = hass_mod.Hass(settings, store, radio, actions, alarm, version())
    cats = cat_mod.Catalogues(settings)

    def alert(text):
        ch = notify.Telegram.from_settings(settings)
        if ch:  # an alert is an issue, not a notice: it goes whatever the notices switch says
            ch.send(text)
    mets = metrics_mod.Metrics(store, settings, radio, metrics_mod.System(paths.state), notify=alert)
    actions.podcasts = pods
    update_state = paths.state / "update.json"
    window = updates.Window(settings, update_state, start=lambda: helper("update"), reboot=lambda: helper("reboot"),
                            playing=lambda: bool(radio.state().get("playing")))

    @asynccontextmanager
    async def lifespan(app):
        if start_tasks:
            radio.start(paths.mpd)
            alarm.start()
            holidays.start()
            bot.start()
            window.start()
            nightly.start()
            pods.start()
            hass.start()
            mets.start()
            loop = asyncio.get_running_loop()
            loop.create_task(apply_leds())

            def dispatch(action):
                loop.call_soon_threadsafe(lambda: loop.create_task(radio.control(action, by="button")))
            app.state.inputs = Inputs(settings, dispatch)
            app.state.inputs.start()
            app.state.keypad = Keypad(settings, dispatch)
            app.state.keypad.start()
        yield
        if start_tasks:
            app.state.keypad.stop()
            app.state.inputs.stop()
            await radio.stop()

    app = FastAPI(title="HMRadio", version=version(), lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
    @app.middleware("http")
    async def no_store_api(request: Request, call_next):
        r = await call_next(request)
        if request.url.path.startswith("/api/") and "cache-control" not in r.headers:
            r.headers["Cache-Control"] = "no-store"
        return r

    recommend = app.state.recommend = Recommend(store, mpd, radio, f"HMRadio/{version()}")
    app.state.radio, app.state.store, app.state.settings = radio, store, settings
    app.state.holidays = holidays
    app.state.alarm, app.state.bot, app.state.pods, app.state.hass, app.state.cats, app.state.metrics = alarm, bot, pods, hass, cats, mets

    def signed_in(request: Request):
        if not auth.valid(request.cookies.get(COOKIE)):
            raise HTTPException(401, "sign in first")

    def bearer(conn) -> str:
        a = conn.headers.get("authorization", "")
        return a[7:].strip() if a[:7].lower() == "bearer " else ""

    def api_client(request: Request):
        """/api/v1: an API token from Settings › API, or the page's own session."""
        if not (tokens.check(bearer(request)) or auth.valid(request.cookies.get(COOKIE))):
            raise HTTPException(401, "an API token is needed (Settings › API)", headers={"WWW-Authenticate": "Bearer"})

    def via(request: Request) -> str:
        """The cause in the play history: the page, or another program through /api/v1."""
        return "api" if request.url.path.startswith("/api/v1/") else "web"

    # Playback, stations, library, queue, history and alarm: served twice, open at /api for the page
    # (playback is open on the LAN) and at /api/v1 behind a token for other programs.
    pub = APIRouter()

    async def body(request: Request) -> dict:
        try:
            b = await request.json()
        except ValueError:
            raise HTTPException(400, "JSON body expected")
        if not isinstance(b, dict):
            raise HTTPException(400, "JSON object expected")
        return b

    @app.exception_handler(MPDError)
    async def mpd_error(request, exc):
        return JSONResponse({"detail": f"player: {exc}"}, status_code=502)

    @app.exception_handler(OSError)
    async def os_error(request, exc):
        return JSONResponse({"detail": f"player unreachable: {exc}"}, status_code=503)

    # ---------- health and state ----------
    @pub.get("/health")
    def get_health():
        return {"ok": True, "version": version(), "db": store.ping(), "bot_error": bot.last_error}

    @pub.get("/state")
    def state():
        return radio.state()

    @app.websocket("/api/events")
    async def events(ws: WebSocket):
        await ws.accept()
        q: asyncio.Queue = asyncio.Queue()
        radio.listeners.add(q)
        try:
            await ws.send_text(json.dumps(radio.state()))
            while True:
                await ws.send_text(json.dumps(await q.get()))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            radio.listeners.discard(q)

    # ---------- player ----------
    @pub.post("/player/{action}")
    async def player(action: str, request: Request):
        if action not in ("play", "pause", "toggle", "next", "prev", "stop"):
            raise HTTPException(404, "no such action")
        await radio.control(action, by=via(request))
        return radio.state()

    @pub.post("/volume")
    async def set_volume(request: Request):
        b = await body(request)
        if not isinstance(b.get("level"), (int, float)):
            raise HTTPException(400, "level 0..100")
        radio.cause(via(request))
        await radio.set_volume(int(b["level"]))
        return {"volume": radio.vol}

    @pub.get("/art")
    async def art(v: str = ""):
        if v.startswith("airplay-"):
            data, mime = radio.airplay_art, "image/jpeg"
        else:
            song = await mpd.one("currentsong")
            data, mime = b"", ""
            if song.get("file"):
                for cmd in ("readpicture", "albumart"):
                    try:
                        data, mime = await mpd.binary(cmd, song["file"])
                    except MPDError:
                        data = b""
                    if data:
                        break
        if not data:
            raise HTTPException(404, "no picture")
        return Response(data, media_type=mime or "image/jpeg", headers={"Cache-Control": "max-age=86400"})

    # ---------- stations ----------
    @pub.get("/stations")
    def stations():
        return store.stations()

    async def station_body(request: Request) -> dict:
        b = await body(request)
        name, url = str(b.get("name", "")).strip(), str(b.get("url", "")).strip()
        if not name or not url.startswith(("http://", "https://")):
            raise HTTPException(400, "a name and an http(s) stream address")
        return {"name": name[:100], "url": url[:1000], "favicon": str(b.get("favicon") or "")[:1000]}

    @pub.post("/stations")
    async def add_station(request: Request):
        sid = store.add_station(**await station_body(request))
        hass.stations_changed()
        return store.station(sid)

    @pub.delete("/stations/{sid}")
    def delete_station(sid: int):
        store.delete_station(sid)
        hass.stations_changed()
        return {"ok": True}

    @pub.post("/stations/order")
    async def order(request: Request):
        ids = (await body(request)).get("ids")
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            raise HTTPException(400, "ids: a list of station ids")
        store.order_stations(ids)
        hass.stations_changed()
        return store.stations()

    @pub.post("/stations/play")
    async def play_unsaved(request: Request):
        """Listen to a station without saving it."""
        st = await station_body(request)
        saved = next((s for s in store.stations() if s["url"] == st["url"]), None)
        await radio.play_station(saved or {"id": None, **st}, by=via(request))
        return radio.state()

    @pub.post("/stations/{sid}/play")
    async def play_station(sid: int, request: Request):
        st = store.station(sid)
        if not st:
            raise HTTPException(404, "no such station")
        await radio.play_station(st, by=via(request))
        return radio.state()

    @pub.get("/stations/search")
    async def search_stations(q: str):
        if len(q.strip()) < 2:
            return []
        try:
            async with httpx.AsyncClient(timeout=8, headers={"User-Agent": f"HMRadio/{version()}"}) as c:
                r = await c.get(f"{DIRECTORY}/search", params={"name": q.strip(), "limit": 30, "hidebroken": "true",
                                                       "order": "clickcount", "reverse": "true"})
                r.raise_for_status()
                rows = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise HTTPException(502, f"station directory unreachable: {e}")
        return [station_row(s) for s in rows if s.get("url")]

    @pub.get("/recommendations")
    async def recommendations():
        r = await recommend.now()
        return {**r, "tracks": [track(i) for i in r["tracks"]]}

    # ---------- library ----------
    @pub.get("/library/browse")
    async def browse(path: str = ""):
        items = await mpd.items("lsinfo", path) if path else await mpd.items("lsinfo")
        dirs = [{"path": i["directory"], "name": i["directory"].rsplit("/", 1)[-1]} for i in items if i["_kind"] == "directory"]
        return {"dirs": dirs, "tracks": [track(i) for i in items if i["_kind"] == "file"]}

    @pub.get("/library/artists")
    async def artists():
        return sorted({v for k, v in await mpd.raw("list", "albumartist") if v}, key=str.casefold)

    @pub.get("/library/albums")
    async def albums(artist: str):
        return sorted({v for k, v in await mpd.raw("list", "album", "albumartist", artist) if v}, key=str.casefold)

    @pub.get("/library/album")
    async def album(artist: str, album: str):
        items = await mpd.items("find", "albumartist", artist, "album", album, start=("file",))
        return {"tracks": [track(i) for i in items]}

    @pub.get("/library/search")
    async def search(q: str):
        if len(q.strip()) < 2:
            return {"tracks": []}
        items = await mpd.items("search", "any", q.strip(), "window", "0:200", start=("file",))
        return {"tracks": [track(i) for i in items]}

    @pub.post("/library/play")
    async def library_play(request: Request):
        b = await body(request)
        uris, pos = b.get("uris"), b.get("pos", 0)
        if not isinstance(uris, list) or not uris or not all(isinstance(u, str) for u in uris) or not isinstance(pos, int):
            raise HTTPException(400, "uris: a list of tracks, pos: a number")
        await radio.play_uris(uris[:2000], pos, by=via(request))
        return radio.state()

    @pub.get("/queue")
    async def queue():
        items = await mpd.items("playlistinfo", start=("file",))
        st = await mpd.one("status")
        return {"tracks": [track(i) for i in items], "pos": int(st.get("song", -1))}

    @app.post("/api/library/update", dependencies=[Depends(signed_in)])
    async def library_update():
        await mpd.raw("update")
        return {"ok": True}

    # ---------- alarm ----------
    async def typed_model(request: Request) -> Model:
        """The assistant settings as typed (unsaved values win, an empty key keeps the stored one)."""
        b = await body(request)
        over = {k: v for k, v in b.items() if k in ("assistant.provider", "assistant.model", "assistant.base_url", "assistant.key")
                and isinstance(v, str)}
        try:
            for k, v in over.items():
                if v:
                    validate_setting(k, v)
        except SettingsInvalid as e:
            raise HTTPException(400, str(e))
        model = Model.from_settings(settings, over)
        if not model:
            raise HTTPException(400, "Choose a provider and enter its API key first.")
        return model

    @app.post("/api/assistant/test", dependencies=[Depends(signed_in)])
    async def assistant_test(request: Request):
        model = await typed_model(request)
        try:
            return await model.test()
        except Unreachable as e:
            raise HTTPException(502, str(e))

    @app.post("/api/assistant/models", dependencies=[Depends(signed_in)])
    async def assistant_models(request: Request):
        """The Model drop-down: what the typed key may use, without asking the model anything."""
        model = await typed_model(request)
        try:
            return await model.listing()
        except Unreachable as e:
            raise HTTPException(502, str(e))

    @pub.get("/history")
    def history(limit: int = 100):
        """What played and what made it play or stop, newest first."""
        return {"items": store.history(limit)}

    @pub.get("/alarm")
    def get_alarm():
        return alarm.view()

    @pub.put("/alarm")
    async def put_alarm(request: Request):
        b = await body(request)
        if b.get("station") is not None and not store.station(b["station"]):
            raise HTTPException(400, "station: not a saved station")
        try:
            alarm.update(b)
        except alarm_mod.Invalid as e:
            raise HTTPException(400, str(e))
        return alarm.view()

    # ---------- auth ----------
    @app.get("/api/auth/status")
    def auth_status(request: Request):
        return {"configured": auth.configured(), "signed_in": auth.valid(request.cookies.get(COOKIE))}

    def session_response(token):
        r = JSONResponse({"ok": True})
        r.set_cookie(COOKIE, token, max_age=30 * 86400, httponly=True, samesite="strict")
        return r

    @app.post("/api/auth/setup")
    async def auth_setup(request: Request):
        p = str((await body(request)).get("passphrase", ""))
        try:
            auth.setup(p)
        except PermissionError:
            raise HTTPException(409, "the passphrase is already set")
        except ValueError as e:
            raise HTTPException(400, str(e))
        return session_response(auth.login(p))

    @app.post("/api/auth/login")
    async def auth_login(request: Request):
        token = auth.login(str((await body(request)).get("passphrase", "")))
        if not token:
            await asyncio.sleep(1)
            raise HTTPException(401, "wrong passphrase")
        return session_response(token)

    @app.post("/api/auth/logout")
    def auth_logout(request: Request):
        auth.logout(request.cookies.get(COOKIE))
        r = JSONResponse({"ok": True})
        r.delete_cookie(COOKIE)
        return r

    # ---------- settings ----------
    @app.get("/api/settings", dependencies=[Depends(signed_in)])
    def get_settings():
        return {"schema": SCHEMA, "values": settings.values()}

    @app.put("/api/settings", dependencies=[Depends(signed_in)])
    async def put_settings(request: Request):
        b = await body(request)
        try:
            changed = settings.update(b)
        except Invalid as e:
            raise HTTPException(400, str(e))
        warnings, reboot = await apply_changed(changed)
        return {"values": settings.values(), "changed": changed, "warnings": warnings, "reboot": reboot}

    async def apply_leds() -> str:
        """The board lights follow `system.leds`; the kernel lights them again at every boot."""
        try:
            await helper("apply-leds", "on" if settings.get("system.leds") else "off")
            return ""
        except (RuntimeError, OSError) as e:
            log.warning("board lights: %s", e)
            return str(e)

    async def apply_changed(changed: list) -> tuple[list, bool]:
        """What a saved setting changes outside the store: speakers, name, share, buttons."""
        warnings, reboot = [], False

        async def apply(verb, arg=None, stdin=None):
            try:
                return await helper(verb, arg, stdin) or ""
            except (RuntimeError, OSError) as e:
                warnings.append(str(e))
                return ""
        if "audio.output" in changed:
            if "reboot" in await apply("apply-output", settings.get("audio.output")):
                reboot = True
                warnings.append("Reboot the radio to switch the speakers.")
        if "name" in changed:
            await apply("apply-name", settings.get("name"))
        if "system.leds" in changed and (err := await apply_leds()):
            warnings.append(err)
        if {"library.share", "library.share_user", "library.share_password"} & set(changed):
            v = settings.values(reveal=True)
            await apply("mount-share", stdin=json.dumps({"source": v["library.share"], "user": v["library.share_user"],
                                                          "password": v["library.share_password"]}).encode())
        if {"inputs.enabled", "inputs.chip", "inputs.buttons", "inputs.rotary"} & set(changed) and start_tasks:
            app.state.inputs.stop()
            app.state.inputs = Inputs(settings, app.state.inputs.dispatch)
            app.state.inputs.start()
        if "alarm.holidays" in changed:
            holidays.poke()
        if any(k.startswith("hass.") for k in changed) or "name" in changed:
            hass.restart()
        radio.emit()
        return warnings, reboot

    # ---------- status ----------
    @app.get("/api/metrics", dependencies=[Depends(signed_in)])
    def get_metrics():
        return mets.status()

    @app.get("/api/metrics/series", dependencies=[Depends(signed_in)])
    def get_series(name: str, range: str = "24h"):
        if name not in metrics_mod.METRICS or range not in metrics_mod.RANGES:
            raise HTTPException(400, f"name: one of {', '.join(metrics_mod.METRICS)}; range: 24h, 7d or 1y")
        return {"name": name, "range": range, "points": mets.series(name, range)}

    # ---------- free catalogues ----------
    @app.get("/api/catalogues")
    def list_catalogues():
        return {"items": cat_mod.listing(settings)}

    @app.get("/api/catalogues/{cat}/search")
    async def catalogue_search(cat: str, q: str = ""):
        try:
            return await cats.search(cat, q)
        except cat_mod.Invalid as e:
            raise HTTPException(502 if "reachable" in str(e) else 400, str(e))

    @app.get("/api/catalogues/{cat}/album/{ident}")
    async def catalogue_album(cat: str, ident: str):
        try:
            return await cats.album(cat, ident)
        except cat_mod.Invalid as e:
            raise HTTPException(502 if "reachable" in str(e) else 400, str(e))

    @app.post("/api/catalogues/play")
    async def catalogue_play(request: Request):
        b = await body(request)
        tracks, pos = b.get("tracks"), b.get("pos", 0)
        if not isinstance(tracks, list) or not tracks or len(tracks) > 200 or not isinstance(pos, int) \
                or not all(isinstance(t, dict) for t in tracks) or not 0 <= pos < len(tracks):
            raise HTTPException(400, "tracks: 1 to 200 tracks, pos: one of them")
        if any(str(t.get("ref") or "").startswith("soundcloud:") for t in tracks):
            tracks, pos = [tracks[pos]], 0  # signed, short-lived addresses: one at a time
        try:
            items = [{**{k: t.get(k) for k in ("title", "artist", "album", "art", "duration")},
                      "catalogue": str(b.get("catalogue") or ""), "url": await cats.resolve(t)} for t in tracks]
        except cat_mod.Invalid as e:
            raise HTTPException(400, str(e))
        for it in items:
            it["title"], it["artist"], it["album"] = (str(it.get(k) or "")[:300] for k in ("title", "artist", "album"))
            it["art"] = str(it.get("art") or "") if str(it.get("art") or "").startswith(("http://", "https://")) else ""
            it["duration"] = float(it["duration"]) if isinstance(it.get("duration"), (int, float)) else 0.0
        await radio.play_items(items, pos)
        return {"ok": True, "tracks": len(items)}

    # ---------- podcasts ----------
    def pod_error(e):
        return HTTPException(400, str(e))

    @pub.get("/podcasts")
    def list_podcasts():
        return {"items": pods.shows()}

    @app.post("/api/podcasts")
    async def add_podcast(request: Request):
        try:
            return await pods.subscribe(str((await body(request)).get("feed", "")))
        except podcasts_mod.Invalid as e:
            raise pod_error(e)

    @app.get("/api/podcasts/search")
    async def search_podcasts(q: str = ""):
        try:
            return {"results": await podcasts_mod.search(q)}
        except podcasts_mod.Invalid as e:
            raise HTTPException(502 if "reachable" in str(e) else 400, str(e))

    @pub.get("/podcasts/{pid}")
    def get_podcast(pid: int):
        s = pods.show(pid)
        if not s:
            raise HTTPException(404, "no such podcast")
        return {"show": s, "episodes": pods.episodes(pid)}

    @app.delete("/api/podcasts/{pid}")
    def delete_podcast(pid: int):
        pods.unsubscribe(pid)
        return {"ok": True}

    @app.post("/api/podcasts/{pid}/seen")
    def podcast_seen(pid: int):
        pods.seen(pid)
        return {"ok": True}

    @app.post("/api/podcasts/{pid}/refresh")
    async def podcast_refresh(pid: int):
        if not pods.show(pid):
            raise HTTPException(404, "no such podcast")
        return {"new": await pods.refresh(pid), "show": pods.show(pid)}

    @pub.post("/episodes/{eid}/play")
    async def play_episode(eid: int, request: Request):
        try:
            return await pods.play(eid, by=via(request))
        except podcasts_mod.Invalid as e:
            raise HTTPException(404, str(e))

    # ---------- backup ----------
    @app.get("/api/backup", dependencies=[Depends(signed_in)])
    def get_backup(secrets: bool = False, history: bool = False):
        data = backup.export(store, settings, version(), secrets=secrets, history=history)
        return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="{backup.filename(settings.get("name"))}"'})

    @app.post("/api/backup/restore", dependencies=[Depends(signed_in)])
    async def post_restore(request: Request):
        b = await body(request)
        try:
            res = await asyncio.to_thread(backup.restore, store, settings, alarm, b)
        except (Invalid, alarm_mod.Invalid) as e:
            raise HTTPException(400, str(e))
        warnings, reboot = await apply_changed(res["changed"])
        hass.stations_changed()
        return {**res, "warnings": warnings, "reboot": reboot}

    @app.get("/api/backup/nightly", dependencies=[Depends(signed_in)])
    def get_nightly():
        return {**nightly.last, "share": bool(settings.get("library.share")), "on": settings.get("backup.nightly")}

    @app.post("/api/backup/nightly", dependencies=[Depends(signed_in)])
    async def post_nightly():
        if not settings.get("library.share"):
            raise HTTPException(409, "no music share is set")
        return await nightly.copy()

    # ---------- system ----------
    @app.get("/api/system/update", dependencies=[Depends(signed_in)])
    async def update_status():
        return await upd_status()

    # ---------- attention: what needs a person, worst first (the light in the top right) ----------
    upd_cache = {"at": 0.0, "v": None}

    async def upd_status() -> dict:
        return await system.update_status(settings.get("update.auto"), settings.get("update.window"), update_state)

    async def cached_update() -> dict | None:
        if time.monotonic() - upd_cache["at"] > ATTENTION_UPDATE_TTL or upd_cache["v"] is None:
            try:
                upd_cache["v"] = await upd_status()
            except Exception:  # apt unreadable: no update item, never a crash of the light
                upd_cache["v"] = None
            upd_cache["at"] = time.monotonic()
        return upd_cache["v"]

    @app.get("/api/attention", dependencies=[Depends(signed_in)])
    async def get_attention():
        st = await asyncio.to_thread(health.load, paths.state)
        items = [{"key": k, "level": "red", "title": health.title(k), "text": v["text"], "since": v.get("since")}
                 for k, v in sorted(st.get("issues", {}).items(), key=lambda kv: kv[1].get("since") or 0)]
        have = {i["key"] for i in items}
        for key, err, title in (("bot", bot.last_error, "Telegram"), ("backup", nightly.last_error, "Backup"),
                                 ("hass", hass.last_error, "Home Assistant"),
                                 ("holidays", holidays.last_error, "Alarm")):
            if err and key not in have:
                items.append({"key": key, "level": "yellow", "title": title, "text": str(err)[:300], "since": None})
        waiting = chats.waiting()
        if waiting:
            names = ", ".join(c["name"] for c in waiting[:3]) + (f" and {len(waiting) - 3} more" if len(waiting) > 3 else "")
            items.append({"key": "telegram-chats", "level": "yellow", "title": "Telegram chats",
                          "text": f"{names} wrote to the bot and wait for approval in Settings › Telegram chats."[:300],
                          "since": max(c["seen"] for c in waiting), "action": "settings"})
        items.extend(mets.items())
        if st.get("send_error"):
            items.append({"key": "notify", "level": "yellow", "title": "Telegram",
                          "text": f"Health messages are not delivered: {st['send_error']}"[:300], "since": None})
        u = await cached_update()
        run_now = updates.load(update_state)
        if run_now.get("running"):
            items.append({"key": "update", "level": "yellow", "title": "Updating",
                          "text": "An update is running. Playback may pause for a moment.", "since": run_now.get("started")})
        elif u and u.get("candidate") and u.get("installed") and u["candidate"] != u["installed"]:
            items.append({"key": "update", "level": "yellow", "title": "Update available",
                          "text": f"Version {u['candidate']} is ready; {u['installed']} is installed. "
                                  f"It installs on its own between {settings.get('update.window').replace('-', ' and ')}."
                                  if settings.get("update.auto") else
                                  f"Version {u['candidate']} is ready; {u['installed']} is installed.",
                          "since": None, "action": "update"})
        red = sum(i["level"] == "red" for i in items)
        yellow = len(items) - red
        return {"level": "red" if red else "yellow" if yellow else "green", "red": red, "yellow": yellow,
                "items": items, "checked_at": st.get("checked_at"), "version": version()}

    @app.post("/api/system/update", dependencies=[Depends(signed_in)])
    async def update_now():
        try:
            await helper("update")  # starts hmradio-update.service and returns at once
        except Exception as e:
            raise HTTPException(502, f"The update did not start: {e}"[:300])
        upd_cache["at"] = 0.0
        return {"ok": True, "started": True}

    sound_lock = asyncio.Lock()

    @app.post("/api/system/sound-test", dependencies=[Depends(signed_in)])
    async def sound_test(request: Request):
        channel = (await body(request)).get("channel", "both")
        if channel not in system.SPEAKERS:
            raise HTTPException(400, "channel: left, right or both")
        if sound_lock.locked():
            raise HTTPException(409, "A test is already playing.")
        async with sound_lock:
            rc, out = await system.sound_test(channel)
        if rc != 0:
            raise HTTPException(502, "The test sound did not play: " + (out.strip().splitlines() or ["no output"])[-1][:200])
        return {"ok": True, "channel": channel}

    @app.post("/api/system/reboot", dependencies=[Depends(signed_in)])
    async def reboot():
        asyncio.get_running_loop().call_later(1, lambda: asyncio.ensure_future(helper("reboot")))
        return {"ok": True}

    @app.get("/api/system/health", dependencies=[Depends(signed_in)])
    async def system_health():
        st = await asyncio.to_thread(health.load, paths.state)
        return {**health.report(st), "rootfs": await asyncio.to_thread(rootfs_status),
                "channel": bool(notify.Telegram.from_settings(settings))}

    @app.post("/api/system/health/check", dependencies=[Depends(signed_in)])
    async def system_check():
        st = await asyncio.to_thread(health.run, paths.state, settings, None, None, True)
        return {**health.report(st), "rootfs": await asyncio.to_thread(rootfs_status),
                "channel": bool(notify.Telegram.from_settings(settings))}

    @app.post("/api/system/notify/test", dependencies=[Depends(signed_in)])
    async def notify_test():
        ch = notify.Telegram.from_settings(settings)
        if not ch:
            raise HTTPException(400, "Set the Telegram bot token and chat first.")
        try:
            await asyncio.to_thread(ch.send, f"ℹ️ {settings.get('name')}: test message, version {version()}")
        except notify.SendFailed as e:
            raise HTTPException(502, str(e))
        return {"ok": True}

    @app.post("/api/system/protect", dependencies=[Depends(signed_in)])
    async def protect(request: Request):
        b = await body(request)
        if not isinstance(b.get("on"), bool):
            raise HTTPException(400, "on: true or false")
        try:
            out = await helper("protect", "on" if b["on"] else "off")
        except (RuntimeError, OSError) as e:
            raise HTTPException(500, str(e))
        return {"ok": True, "result": out.strip(), "rootfs": await asyncio.to_thread(rootfs_status)}

    # ---------- Telegram chats (Settings › Telegram chats): the waiting list ----------
    @app.get("/api/telegram/chats", dependencies=[Depends(signed_in)])
    def list_chats():
        return {"items": chats.rows()}

    @app.post("/api/telegram/chats/{cid}/approve", dependencies=[Depends(signed_in)])
    def approve_chat(cid: int):
        if not chats.approve(cid):
            raise HTTPException(404, "no such chat")
        return {"ok": True}

    @app.delete("/api/telegram/chats/{cid}", dependencies=[Depends(signed_in)])
    def revoke_chat(cid: int):
        if not chats.revoke(cid):
            raise HTTPException(404, "no such chat")
        return {"ok": True}

    # ---------- API tokens (Settings › API) ----------
    @app.get("/api/tokens", dependencies=[Depends(signed_in)])
    def list_tokens():
        return {"items": tokens.list()}

    @app.post("/api/tokens", dependencies=[Depends(signed_in)])
    async def add_token(request: Request):
        try:
            return tokens.create(str((await body(request)).get("name", "")))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/tokens/{tid}", dependencies=[Depends(signed_in)])
    def delete_token(tid: int):
        if not tokens.revoke(tid):
            raise HTTPException(404, "no such token")
        return {"ok": True}

    # ---------- /api/v1 ----------
    app.include_router(pub, prefix="/api")
    app.include_router(pub, prefix="/api/v1", dependencies=[Depends(api_client)])

    @app.websocket("/api/v1/events")
    async def events_v1(ws: WebSocket):
        if not (tokens.check(bearer(ws)) or tokens.check(ws.query_params.get("token", ""))
                or auth.valid(ws.cookies.get(COOKIE))):
            await ws.close(code=4401)
            return
        await events(ws)

    spec: dict = {}

    @app.get("/api/v1/openapi.json", include_in_schema=False)
    def openapi_v1():
        if not spec:
            # the router on its own app: included routers are not flat routes in every FastAPI
            doc = FastAPI(openapi_url=None)
            doc.include_router(pub, prefix="/api/v1")
            spec.update(get_openapi(title="HMRadio API", version=version(), routes=doc.routes,
                                    description="Playback, stations, library, queue, history and alarm. "
                                    "Every call needs `Authorization: Bearer <token>`; tokens are made in "
                                    "Settings › API. `WS /api/v1/events` pushes the state on every change."))
            spec.setdefault("components", {})["securitySchemes"] = {"token": {"type": "http", "scheme": "bearer"}}
            spec["security"] = [{"token": []}]
        return spec

    # ---------- MCP (streamable HTTP, JSON answers) ----------
    mcp_server = mcp_mod.Server(actions, store)

    @app.post("/mcp", dependencies=[Depends(api_client)], include_in_schema=False)
    async def mcp_post(request: Request):
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != request.headers.get("host", ""):
            raise HTTPException(403, "another site may not call the radio")  # DNS rebinding
        try:
            msg = await request.json()
        except ValueError:
            return JSONResponse(mcp_mod._err(None, -32700, "not JSON"), status_code=400)
        if isinstance(msg, list):  # a batch (2025-03-26)
            out = [r for r in [await mcp_server.handle(m) for m in msg] if r is not None]
        else:
            out = await mcp_server.handle(msg)
        if not out:
            return Response(status_code=202)
        return JSONResponse(out)

    @app.api_route("/mcp", methods=["GET", "DELETE"], include_in_schema=False)
    def mcp_other():
        return Response(status_code=405, headers={"Allow": "POST"})

    # ---------- the PWA ----------
    @app.get("/{path:path}", include_in_schema=False)
    def static(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        root = paths.static.resolve()
        f = (root / (path or "index.html")).resolve()
        if not f.is_relative_to(root) or not f.is_file():
            f = root / "index.html"
        if not f.is_file():
            raise HTTPException(404, "UI not installed")
        # Everything revalidates (ETag), so an update reaches the browser on the next load; without
        # a header the browser guesses a freshness and keeps old scripts. Hashed icons never change.
        hashed = f.parent.name == "icons" and f.name.count(".") >= 2
        headers = {"Cache-Control": "max-age=31536000, immutable" if hashed else "no-cache"}
        if f.name == "index.html" and f.parent == root:
            # The page carries the version it was served with; app.js compares it with the
            # running daemon and offers a reload when a cached page is older (webapp.md §5b).
            return Response(f.read_text().replace("__VERSION__", version()), media_type="text/html",
                            headers=headers)
        if f.name == "sw.js" and f.parent == root:
            # the cache name carries the version, so an update replaces the cached shell
            return Response(f.read_text().replace("__VERSION__", version()), media_type="text/javascript",
                            headers=headers)
        return FileResponse(f, headers=headers)

    return app
