import pytest

from hmradiod import podcasts
from hmradiod.bot import Bot

from .test_daemon import env, login  # noqa: F401 - the fixture

FEED = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<title>Night Talk</title><itunes:author>A. Host</itunes:author><itunes:image href="https://ex.example/c.jpg"/>
<item><title>Two</title><guid>ep2</guid><pubDate>Tue, 02 Dec 2026 06:00:00 +0000</pubDate>
<enclosure url="https://ex.example/2.mp3" type="audio/mpeg"/><itunes:duration>1:00:00</itunes:duration></item>
<item><title>One</title><guid>ep1</guid><pubDate>Mon, 01 Dec 2026 06:00:00 +0000</pubDate>
<enclosure url="https://ex.example/1.mp3" type="audio/mpeg"/><itunes:duration>1800</itunes:duration></item>
<item><title>No audio</title><guid>x</guid></item>
</channel></rss>"""
NEWER = FEED.replace(b"<item><title>Two</title>", b"<item><title>Three</title><guid>ep3</guid>"
                     b"<pubDate>Wed, 03 Dec 2026 06:00:00 +0000</pubDate><enclosure url=\"https://ex.example/3.mp3\"/></item>"
                     b"<item><title>Two</title>", 1)


def test_podcast_feed_parses_show_and_audio_episodes():
    show, eps = podcasts.parse_feed(FEED)
    assert show == {"title": "Night Talk", "author": "A. Host", "image": "https://ex.example/c.jpg"}
    assert [e["title"] for e in eps] == ["Two", "One"] and eps[0]["duration"] == 3600 and eps[1]["duration"] == 1800
    assert eps[0]["published"] > eps[1]["published"]
    with pytest.raises(podcasts.Invalid):
        podcasts.parse_feed(b'<!DOCTYPE r [<!ENTITY a "aaaa">]><rss><channel><title>&a;</title></channel></rss>')
    with pytest.raises(podcasts.Invalid):
        podcasts.parse_feed(b"<html>not a feed</html>")


def test_podcast_subscribe_play_resume_and_new_badge(env):  # noqa: F811
    c, mpd, _, app = env
    feeds = {"https://ex.example/feed": FEED}

    async def fetch(url):
        if url not in feeds:
            raise podcasts.Invalid("the feed did not load: 404")
        return feeds[url]
    app.state.pods.fetch = fetch
    assert c.post("/api/podcasts", json={"feed": "https://ex.example/nope"}).status_code == 400
    show = c.post("/api/podcasts", json={"feed": "https://ex.example/feed"}).json()
    assert show["title"] == "Night Talk" and show["new"] == 0
    assert c.post("/api/podcasts", json={"feed": "https://ex.example/feed"}).json()["id"] == show["id"]  # once
    eps = c.get(f"/api/podcasts/{show['id']}").json()["episodes"]
    two = eps[0]
    assert [e["title"] for e in eps] == ["Two", "One"]

    # play from the top, then the position is kept while it plays
    r = c.post(f"/api/episodes/{two['id']}/play").json()
    assert r["start"] == 0
    st = c.get("/api/state").json()
    assert st["source"] == "podcast" and st["title"] == "Two" and st["artist"] == "Night Talk" and st["episode"] == two["id"]
    mpd.elapsed = 754.0
    c.portal.call(app.state.pods.keep_position)
    assert c.get(f"/api/podcasts/{show['id']}").json()["episodes"][0]["position"] == 754.0
    # played elsewhere, then back: it resumes where it was, through MPD's seek
    r = c.post(f"/api/episodes/{two['id']}/play").json()
    assert r["start"] == 754.0 and mpd.seeked == 754.0
    # next and prev skip inside the episode
    c.post("/api/player/next")
    assert mpd.seeked == "+30"
    # heard to the end: played, and the next play starts from the top
    mpd.elapsed = 3590.0
    c.portal.call(app.state.pods.keep_position)
    e = c.get(f"/api/podcasts/{show['id']}").json()["episodes"][0]
    assert e["played"] == 1 and e["position"] == 0
    assert c.post(f"/api/episodes/{two['id']}/play").json()["start"] == 0

    # a new episode in the feed is new until the show is opened
    feeds["https://ex.example/feed"] = NEWER
    assert c.post(f"/api/podcasts/{show['id']}/refresh").json()["new"] == 1
    assert c.get("/api/podcasts").json()["items"][0]["new"] == 1
    c.post(f"/api/podcasts/{show['id']}/seen")
    assert c.get("/api/podcasts").json()["items"][0]["new"] == 0
    # the history records the episode
    login(c)
    h = c.get("/api/history").json()["items"]
    assert any(i["source"] == "podcast" and i["title"] == "Two" and i["artist"] == "Night Talk" for i in h)
    # unfollow drops the episodes too
    c.delete(f"/api/podcasts/{show['id']}")
    assert c.get("/api/podcasts").json()["items"] == [] and c.get(f"/api/podcasts/{show['id']}").status_code == 404
    assert app.state.store.q("SELECT COUNT(*) AS n FROM episodes")[0]["n"] == 0


def test_podcast_latest_episode_from_telegram_and_the_assistant(env):  # noqa: F811
    c, mpd, _, app = env

    async def fetch(url):
        return NEWER
    app.state.pods.fetch = fetch
    c.post("/api/podcasts", json={"feed": "https://ex.example/feed"})
    bot = Bot(app.state.settings, app.state.bot.actions)
    reply, _ = c.portal.call(bot.answer, "/podcast night")
    assert reply == "Playing Night Talk: Three."
    assert c.get("/api/state").json()["title"] == "Three"
    reply, _ = c.portal.call(bot.answer, "/podcast nothing")
    assert "No subscribed podcast" in reply and "Night Talk" in reply
    from hmradiod.llm import TOOLS, call_tool
    assert any(t["function"]["name"] == "play_podcast" for t in TOOLS)
    assert c.portal.call(call_tool, app.state.bot.actions, "play_podcast", {"name": "Night Talk"}) == "Playing Night Talk: Three."


def test_podcast_follows_come_back_with_a_backup_without_new_badges(env):  # noqa: F811
    c, _, _, app = env

    async def fetch(url):
        return FEED
    app.state.pods.fetch = fetch
    show = c.post("/api/podcasts", json={"feed": "https://ex.example/feed"}).json()
    login(c)
    data = c.get("/api/backup").json()
    assert data["podcasts"] == [{"feed": "https://ex.example/feed", "title": "Night Talk", "author": "A. Host",
                                 "image": "https://ex.example/c.jpg"}]
    c.delete(f"/api/podcasts/{show['id']}")
    assert c.post("/api/backup/restore", json=data).json()["podcasts"] == 1
    pid = c.get("/api/podcasts").json()["items"][0]["id"]
    assert c.post(f"/api/podcasts/{pid}/refresh").json()["new"] == 2
    assert c.get("/api/podcasts").json()["items"][0]["new"] == 0
