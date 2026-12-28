"""MCP server: the assistant's tools for any MCP client, over streamable HTTP at /mcp.

JSON-RPC 2.0, one message per POST, answered as application/json (the transport allows it
instead of an event stream); the radio sends nothing unasked, so GET has no stream to offer.
The tools are `llm.TOOLS`, the same layer the Telegram bot and the assistant use, plus two
reads an outside client needs because it has no system prompt: the stations and the history.
"""
import json
import logging

from . import llm, version

log = logging.getLogger("hmradio.mcp")

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # newest first
CAUSE = "mcp"

EXTRA = [
    {"name": "list_stations", "description": "The saved radio stations, in their order.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "recent_history", "description": "What played lately and what started or stopped it, newest first.",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100}},
                     "additionalProperties": False}},
]
READ_ONLY = {"now_playing", "get_alarm", "list_stations", "recent_history"}


def tools() -> list[dict]:
    out = [{"name": t["function"]["name"], "description": t["function"]["description"],
            "inputSchema": t["function"]["parameters"]} for t in llm.TOOLS] + EXTRA
    for t in out:
        t["annotations"] = {"readOnlyHint": t["name"] in READ_ONLY}
    return out


def _ok(mid, result):
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


class Server:
    def __init__(self, actions, store):
        self.actions, self.store = actions, store
        self.names = {t["name"] for t in tools()}

    async def handle(self, msg) -> dict | None:
        """One JSON-RPC message in, its response out; None for a notification or a response."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _err(None, -32600, "a JSON-RPC 2.0 object expected")
        if "method" not in msg:
            return None  # a response to something we never ask
        mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
        if mid is None:
            return None  # notifications/initialized, cancelled: nothing to answer
        if not isinstance(params, dict):
            return _err(mid, -32602, "params: an object")
        if method == "initialize":
            asked = params.get("protocolVersion")
            return _ok(mid, {
                "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "hmradio", "title": "HMRadio", "version": version()},
                "instructions": "Controls one HMRadio: what plays, stations, the library, podcasts, "
                                "volume and the alarm. Replies are short plain text from what the radio did."})
        if method == "ping":
            return _ok(mid, {})
        if method == "tools/list":
            return _ok(mid, {"tools": tools()})
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            if name not in self.names:
                return _err(mid, -32602, f"no tool {name}")
            if not isinstance(args, dict):
                return _err(mid, -32602, "arguments: an object")
            text, error = await self.call(name, args)
            return _ok(mid, {"content": [{"type": "text", "text": text}], "isError": error})
        return _err(mid, -32601, f"no method {method}")

    async def call(self, name: str, args: dict) -> tuple[str, bool]:
        try:
            if name == "list_stations":
                rows = self.store.stations()
                return ("\n".join(s["name"] for s in rows) if rows else "No saved stations."), False
            if name == "recent_history":
                limit = args.get("limit", 20)
                if not isinstance(limit, int) or not 1 <= limit <= 100:
                    return "Refused: limit 1 to 100", True
                return json.dumps(self.store.history(limit), ensure_ascii=False), False
            text = await llm.call_tool(self.actions, name, args, by=CAUSE)
        except Exception as e:  # noqa: BLE001 - a tool error is a result the client reads, not a 500
            log.warning("mcp %s: %s", name, e)
            return f"Failed: {e}", True
        return text, text.startswith("Refused")
