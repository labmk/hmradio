"""/api/v1: the page's player routes behind an API token, the tokens themselves and the spec."""
from .test_daemon import env, login  # noqa: F401 - the fixture


def token(c, name="Home Assistant"):
    r = c.post("/api/tokens", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()


def test_v1_needs_a_token(env):
    c, *_ = env
    assert c.get("/api/stations").status_code == 200  # the page's route stays open on the LAN
    c.cookies.clear()
    r = c.get("/api/v1/stations")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    assert c.get("/api/v1/state", headers={"Authorization": "Bearer hmr_nope"}).status_code == 401
    assert c.get("/api/v1/state", headers={"Authorization": "Bearer "}).status_code == 401


def test_token_lifecycle(env):
    c, *_ = env
    assert c.post("/api/tokens", json={"name": "x"}).status_code == 401  # managing tokens needs the passphrase
    login(c)
    assert c.post("/api/tokens", json={"name": "  "}).status_code == 400
    t = token(c)
    assert t["token"].startswith("hmr_") and t["name"] == "Home Assistant"
    listed = c.get("/api/tokens").json()["items"]
    assert [i["name"] for i in listed] == ["Home Assistant"] and "token" not in listed[0]
    assert "token_hash" not in listed[0]

    c.cookies.clear()
    hdr = {"Authorization": f"Bearer {t['token']}"}
    assert c.get("/api/v1/state", headers=hdr).status_code == 200
    assert c.get("/api/v1/health", headers=hdr).json()["ok"]

    login_again = c.post("/api/auth/login", json={"passphrase": "secret1"})
    assert login_again.status_code == 200
    assert c.get("/api/tokens").json()["items"][0]["last_used"]
    assert c.delete(f"/api/tokens/{t['id']}").status_code == 200
    assert c.delete(f"/api/tokens/{t['id']}").status_code == 404
    c.cookies.clear()
    assert c.get("/api/v1/state", headers=hdr).status_code == 401


def test_v1_drives_the_player_with_cause_api(env):
    c, fake, *_ = env
    login(c)
    hdr = {"Authorization": f"Bearer {token(c)['token']}"}
    c.cookies.clear()
    st = c.post("/api/v1/stations", json={"name": "Test FM", "url": "http://example.invalid/s"}, headers=hdr).json()
    assert c.post(f"/api/v1/stations/{st['id']}/play", headers=hdr).status_code == 200
    assert c.post("/api/v1/volume", json={"level": 30}, headers=hdr).json() == {"volume": 30}
    assert c.post("/api/v1/player/pause", headers=hdr).status_code == 200
    assert c.get("/api/v1/alarm", headers=hdr).status_code == 200
    causes = {i["cause"] for i in c.get("/api/v1/history", headers=hdr).json()["items"]}
    assert "api" in causes and "web" not in causes
    # settings are never reachable with a token
    assert c.get("/api/v1/settings", headers=hdr).status_code in (401, 404)
    assert c.get("/api/settings", headers=hdr).status_code == 401


def test_v1_events_need_a_token(env):
    c, *_ = env
    login(c)
    t = token(c)["token"]
    c.cookies.clear()
    import pytest
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/api/v1/events") as ws:
            ws.receive_text()
    with c.websocket_connect("/api/v1/events", headers={"Authorization": f"Bearer {t}"}) as ws:
        assert "volume" in ws.receive_json()


def test_spec_lists_v1_only(env):
    c, *_ = env
    spec = c.get("/api/v1/openapi.json").json()
    paths = set(spec["paths"])
    assert "/api/v1/state" in paths and "/api/v1/stations/{sid}/play" in paths
    assert all(p.startswith("/api/v1/") for p in paths)
    assert not any("settings" in p or "tokens" in p or "backup" in p for p in paths)
    assert spec["components"]["securitySchemes"]["token"]["scheme"] == "bearer"
    assert c.get("/openapi.json").status_code in (200, 404) and "paths" not in c.get("/openapi.json").text


def test_telegram_chats_wait_approve_revoke(env):
    c, _, _, app = env
    assert c.get("/api/telegram/chats").status_code == 401  # the waiting list needs the passphrase
    login(c)
    app.state.bot.chats.note(42, "Anna")
    assert [(i["id"], i["state"]) for i in c.get("/api/telegram/chats").json()["items"]] == [(42, "waiting")]
    item = next(i for i in c.get("/api/attention").json()["items"] if i["key"] == "telegram-chats")
    assert "Anna" in item["text"] and item["action"] == "settings"
    assert c.post("/api/telegram/chats/42/approve").status_code == 200
    assert c.get("/api/telegram/chats").json()["items"][0]["state"] == "approved"
    assert not any(i["key"] == "telegram-chats" for i in c.get("/api/attention").json()["items"])
    assert c.delete("/api/telegram/chats/42").status_code == 200
    assert c.delete("/api/telegram/chats/42").status_code == 404
    assert c.post("/api/telegram/chats/42/approve").status_code == 404
    assert c.get("/api/telegram/chats").json()["items"] == []
