import json

import httpx

from hmradiod import catalogues as C

from .test_daemon import env, login  # noqa: F401 - the fixture

IA_SEARCH = {"response": {"docs": [{"identifier": "AEM004_RAUL-7080", "title": "AEM004 RAUL", "creator": ["RAUL"]}]}}
IA_META = {"metadata": {"title": "AEM004 RAUL", "creator": "RAUL"}, "files": [
    {"name": "RAUL_-_02_-_Latin_America.mp3", "format": "VBR MP3", "title": "Latin America", "track": "2", "length": "202.22", "source": "original"},
    {"name": "RAUL_-_01_-_Campaign_Trail_Mix.ogg", "format": "Ogg Vorbis", "length": "287.51", "source": "derivative"},
    {"name": "RAUL_-_01_-_Campaign_Trail_Mix.mp3", "format": "VBR MP3", "title": "Campaign Trail Mix", "track": "1/2", "length": "4:53", "source": "original"},
    {"name": "AEM004_RAUL-7080_meta.xml", "format": "Metadata"}]}
JAMENDO = {"headers": {"status": "success"}, "results": [
    {"name": "Calm", "artist_name": "Ana", "album_name": "Sea", "duration": 180, "audio": "https://prod.jamendo.example/a.mp3", "image": "https://j.example/i.jpg"},
    {"name": "No audio", "artist_name": "x", "audio": ""}]}
SC_TRACKS = {"collection": [
    {"id": 42, "title": "Night drive", "user": {"username": "dj"}, "duration": 200000, "access": "playable", "artwork_url": "https://i1.sndcdn.example/a-large.jpg"},
    {"id": 43, "title": "Go+ only", "user": {"username": "dj"}, "duration": 30000, "access": "preview"},
    {"id": 44, "title": "Blocked", "user": {"username": "dj"}, "access": "blocked"}]}


def transport(log):
    def handler(req: httpx.Request):
        log.append(req)
        u = str(req.url)
        if u.startswith(C.IA_SEARCH):
            return httpx.Response(200, json=IA_SEARCH)
        if u.startswith(C.IA_META):
            return httpx.Response(200, json=IA_META)
        if u.startswith(C.JAMENDO):
            if req.url.params.get("client_id") == "bad":
                return httpx.Response(200, json={"headers": {"status": "failed", "error_message": "Your credential is not valid"}})
            return httpx.Response(200, json=JAMENDO)
        if u.startswith(C.SC_TOKEN):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if u.startswith(C.SC_API + "/tracks/42/streams"):
            assert req.headers["authorization"] == "OAuth tok"
            return httpx.Response(200, json={"http_mp3_128_url": "https://cf-media.sndcdn.example/42.mp3?sig=1"})
        if u.startswith(C.SC_API + "/tracks"):
            return httpx.Response(200, json=SC_TRACKS)
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def setup(app):
    log = []
    app.state.cats.client = lambda: httpx.AsyncClient(transport=transport(log))
    return log


def test_catalogue_archive_and_fma_search_open_and_play(env):  # noqa: F811
    c, mpd, _, app = env
    log = setup(app)
    cats = {x["id"]: x for x in c.get("/api/catalogues").json()["items"]}
    assert cats["archive"]["ready"] and cats["fma"]["ready"] and not cats["jamendo"]["ready"] and "key" in cats["jamendo"]["why"]
    r = c.get("/api/catalogues/fma/search?q=raul").json()
    assert r["albums"][0] == {"id": "AEM004_RAUL-7080", "title": "AEM004 RAUL", "artist": "RAUL",
                              "art": "https://archive.org/services/img/AEM004_RAUL-7080"}
    assert "collection:(freemusicarchive)" in log[-1].url.params["q"]
    c.get("/api/catalogues/archive/search?q=raul")
    assert "mediatype:(audio)" in log[-1].url.params["q"]
    al = c.get("/api/catalogues/fma/album/AEM004_RAUL-7080").json()
    assert [t["title"] for t in al["tracks"]] == ["Campaign Trail Mix", "Latin America"]  # MP3s only, in track order
    assert al["tracks"][0]["duration"] == 293 and al["tracks"][0]["url"].endswith("/AEM004_RAUL-7080/RAUL_-_01_-_Campaign_Trail_Mix.mp3")
    assert c.get("/api/catalogues/fma/album/..%2Fetc").status_code in (400, 404)
    assert c.post("/api/catalogues/play", json={"catalogue": "fma", "tracks": al["tracks"], "pos": 1}).json()["tracks"] == 2
    st = c.get("/api/state").json()
    assert st["source"] == "catalogue" and st["title"] == "Latin America" and st["artist"] == "RAUL" and st["album"] == "AEM004 RAUL"
    assert mpd.queue == [t["url"] for t in al["tracks"]]
    assert c.post("/api/catalogues/play", json={"tracks": [{"url": "file:///etc/passwd"}], "pos": 0}).status_code == 400
    assert c.post("/api/catalogues/play", json={"tracks": al["tracks"], "pos": 5}).status_code == 400


def test_catalogue_jamendo_needs_its_key_and_lists_tracks(env):  # noqa: F811
    c, mpd, _, app = env
    setup(app)
    assert c.get("/api/catalogues/jamendo/search?q=calm").status_code == 400
    app.state.settings.update({"catalogues.jamendo_id": "bad"})
    r = c.get("/api/catalogues/jamendo/search?q=calm")
    assert r.status_code == 400 and "credential" in r.json()["detail"]
    app.state.settings.update({"catalogues.jamendo_id": "abc123"})
    tracks = c.get("/api/catalogues/jamendo/search?q=calm").json()["tracks"]
    assert tracks == [{"title": "Calm", "artist": "Ana", "album": "Sea", "duration": 180.0,
                       "url": "https://prod.jamendo.example/a.mp3", "art": "https://j.example/i.jpg"}]
    c.post("/api/catalogues/play", json={"catalogue": "jamendo", "tracks": tracks, "pos": 0})
    assert c.get("/api/state").json()["art"] == "https://j.example/i.jpg"


def test_catalogue_soundcloud_streams_only_playable_tracks_one_at_a_time(env):  # noqa: F811
    c, mpd, _, app = env
    log = setup(app)
    app.state.settings.update({"catalogues.soundcloud_id": "cid", "catalogues.soundcloud_secret": "sec"})
    tracks = c.get("/api/catalogues/soundcloud/search?q=night").json()["tracks"]
    assert [t["title"] for t in tracks] == ["Night drive", "Go+ only"] and tracks[1]["preview"]
    assert tracks[0]["art"].endswith("-t500x500.jpg") and tracks[0]["url"] == "" and tracks[0]["duration"] == 200
    r = c.post("/api/catalogues/play", json={"catalogue": "soundcloud", "tracks": tracks, "pos": 0}).json()
    assert r["tracks"] == 1 and mpd.queue == ["https://cf-media.sndcdn.example/42.mp3?sig=1"]
    assert sum(str(x.url).startswith(C.SC_TOKEN) for x in log) == 1  # the token is kept


def test_catalogue_search_says_when_a_service_is_down(env):  # noqa: F811
    c, _, _, app = env
    app.state.cats.client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    r = c.get("/api/catalogues/archive/search?q=jazz")
    assert r.status_code == 502 and "not reachable" in r.json()["detail"]
    assert c.get("/api/catalogues/archive/search?q=j").status_code == 400
    assert json.dumps(C.listing(app.state.settings))
