import httpx

from hmradiod import recommend as R

from .test_daemon import env, login  # noqa: F401 - the fixture


def test_only_music_tags_count():
    assert R.genres_first(["jazz", "public radio", "srg ssr", "smooth jazz", "80s"]) == ["jazz", "smooth jazz", "80s"]
    assert R.genres_first(["news", "talk"]) == ["news", "talk"]


def st(name, tags, votes=0, url=None):
    return {"name": name, "url": url or f"http://s/{name}", "url_resolved": "", "tags": tags, "votes": votes, "countrycode": "CH"}


def directory(app, stations, own=(), down=False):
    log = []

    def handler(req):
        log.append(req)
        if down:
            return httpx.Response(503)
        if req.url.path.endswith("/byurl"):
            return httpx.Response(200, json=list(own))
        tag = req.url.params.get("tag")
        return httpx.Response(200, json=[s for s in stations if tag and tag in s["tags"].split(",")])
    app.state.recommend.client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return log


def library(fake):
    fake.db["B/x.flac"] = {"Title": "Other", "Artist": "B", "Album": "X", "Genre": "Jazz"}
    fake.db["C/y.flac"] = {"Title": "Loud", "Artist": "C", "Album": "Y", "Genre": "Metal"}


def test_tags():
    assert R.tags_of(["Acid Jazz; Funk", "radio,MUSIC,funk", None]) == ["acid jazz", "funk"]


def test_recommend_from_a_library_track(env):  # noqa: F811
    c, fake, _, app = env
    library(fake)
    directory(app, [st("Jazz CH", "jazz"), st("Metal CH", "metal"), st("All", "jazz,rock,pop,metal", 999)])
    c.post("/api/library/play", json={"uris": ["Artist A/Album 1/01.flac"]})
    r = c.get("/api/recommendations").json()
    # the artist first, then the genre; never the playing track
    assert [t["title"] for t in r["tracks"]] == ["Two", "Other"]
    assert r["artist"] == "Artist A" and r["tags"] == ["jazz"] and [s["name"] for s in r["stations"]] == ["Jazz CH", "All"]


def test_recommend_from_a_station(env):  # noqa: F811
    c, fake, _, app = env
    library(fake)
    s = c.post("/api/stations", json={"name": "Mine", "url": "http://s/mine"}).json()
    log = directory(app, [st("One tag", "jazz", 900), st("Both", "jazz,funk", 1), st("Mine", "jazz,funk"),
                          st("Same", "jazz", url="http://s/mine")], own=[st("Mine", "Jazz,funk,radio")])
    c.post(f"/api/stations/{s['id']}/play")
    r = c.get("/api/recommendations").json()
    assert r["tags"] == ["jazz", "funk"]
    assert [x["name"] for x in r["stations"]] == ["Both", "One tag"]  # shared tags before votes, saved ones left out
    assert "Loud" not in {t["title"] for t in r["tracks"]} and len(r["tracks"]) == 3  # the tag names the library's genre
    n = len(log)
    c.get("/api/recommendations")
    assert len(log) == n  # asked once an hour


def test_recommend_directory_down_keeps_the_tracks(env):  # noqa: F811
    c, fake, _, app = env
    directory(app, [], down=True)
    c.post("/api/library/play", json={"uris": ["Artist A/Album 1/01.flac"]})
    r = c.get("/api/recommendations").json()
    assert r["error"] and r["stations"] == [] and [t["title"] for t in r["tracks"]] == ["Two"]


def test_recommend_spotify_artist_and_podcast(env):  # noqa: F811
    c, _, _, app = env
    directory(app, [st("Jazz CH", "jazz")])
    radio = app.state.radio
    assert c.get("/api/recommendations").json()["tracks"] == []  # nothing plays
    radio.source = "spotify"
    radio.meta.update(title="New", artist="ARTIST A, Someone")
    r = c.get("/api/recommendations").json()
    assert {t["title"] for t in r["tracks"]} == {"One", "Two"} and r["stations"]
    radio.source = "podcast"
    assert c.get("/api/recommendations").json()["tracks"] == []


def test_play_a_station_without_saving_it(env):  # noqa: F811
    c, fake, *_ = env
    assert c.post("/api/stations/play", json={"name": "X", "url": "file:///etc/passwd"}).status_code == 400
    r = c.post("/api/stations/play", json={"name": "New", "url": "http://s/new"}).json()
    assert r["station"] == "New" and fake.queue == ["http://s/new"] and c.get("/api/stations").json() == []
    s = c.post("/api/stations", json={"name": "Saved", "url": "http://s/saved"}).json()
    assert c.post("/api/player/next").json()["station"] == "Saved"
    assert c.post("/api/stations/play", json={"name": "Other name", "url": s["url"]}).json()["station"] == "Saved"


def test_recommend_needs_a_token_on_v1(env):  # noqa: F811
    c, *_ = env
    assert c.get("/api/v1/recommendations").status_code == 401
