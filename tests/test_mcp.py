"""/mcp: the assistant's tools over MCP, behind an API token."""
from .test_api_v1 import token
from .test_daemon import env, login  # noqa: F401 - the fixture


def rpc(c, hdr, method, params=None, mid=1):
    msg = {"jsonrpc": "2.0", "method": method, **({"id": mid} if mid is not None else {}), **({"params": params} if params else {})}
    return c.post("/mcp", json=msg, headers={**hdr, "Accept": "application/json, text/event-stream"})


def setup(c):
    login(c)
    hdr = {"Authorization": f"Bearer {token(c, 'Claude')['token']}"}
    c.cookies.clear()
    return hdr


def test_mcp_needs_a_token(env):
    c, *_ = env
    assert rpc(c, {}, "tools/list").status_code == 401
    assert rpc(c, {"Authorization": "Bearer hmr_x"}, "tools/list").status_code == 401


def test_handshake_and_tools(env):
    c, *_ = env
    hdr = setup(c)
    r = rpc(c, hdr, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    res = r.json()["result"]
    assert res["protocolVersion"] == "2025-06-18" and res["serverInfo"]["name"] == "hmradio" and "tools" in res["capabilities"]
    old = rpc(c, hdr, "initialize", {"protocolVersion": "1999-01-01"}).json()["result"]
    assert old["protocolVersion"] == "2025-11-25"
    assert rpc(c, hdr, "notifications/initialized", mid=None).status_code == 202
    assert rpc(c, hdr, "ping").json()["result"] == {}
    names = {t["name"] for t in rpc(c, hdr, "tools/list").json()["result"]["tools"]}
    assert {"now_playing", "play_station", "control", "set_volume", "set_alarm", "list_stations", "recent_history"} <= names
    assert rpc(c, hdr, "nope").json()["error"]["code"] == -32601
    assert c.get("/mcp", headers=hdr).status_code == 405


def test_tools_act_with_cause_mcp(env):
    c, *_ = env
    hdr = setup(c)
    c.post("/api/v1/stations", json={"name": "Test FM", "url": "http://example.invalid/s"}, headers=hdr)
    call = lambda name, args=None: rpc(c, hdr, "tools/call", {"name": name, "arguments": args or {}}).json()["result"]
    assert call("list_stations")["content"][0]["text"] == "Test FM"
    r = call("play_station", {"name": "test fm"})
    assert not r["isError"], r
    r = call("set_volume", {"level": 25})
    assert not r["isError"] and c.get("/api/v1/state", headers=hdr).json()["volume"] == 25
    r = call("set_alarm", {"hour": 7})
    assert r["isError"] and r["content"][0]["text"].startswith("Refused")
    r = call("set_alarm", {"hour": 7, "minute": 5, "days": ["mon", "tue"]})
    assert not r["isError"] and c.get("/api/v1/alarm", headers=hdr).json()["hour"] == 7
    assert "mcp" in {i["cause"] for i in c.get("/api/v1/history", headers=hdr).json()["items"]}
    assert call("recent_history", {"limit": 0})["isError"]
    bad = rpc(c, hdr, "tools/call", {"name": "rm_rf"}).json()
    assert bad["error"]["code"] == -32602


def test_foreign_origin_refused(env):
    c, *_ = env
    hdr = setup(c)
    assert rpc(c, {**hdr, "Origin": "http://evil.example"}, "tools/list").status_code == 403
    assert rpc(c, {**hdr, "Origin": "http://testserver"}, "tools/list").status_code == 200
