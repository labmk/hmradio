"""Spotify (go-librespot) and AirPlay (shairport-sync metadata pipe) watchers."""
import asyncio
import base64
import json
import logging
import os
import re

import httpx

log = logging.getLogger("hmradio.sources")


class Spotify:
    """go-librespot's local API: control over HTTP, state over its /events WebSocket."""

    def __init__(self, base: str, on_event):
        self.base = base.rstrip("/")
        self.on_event = on_event  # async (type, data)
        self.available = False

    async def post(self, path: str, body: dict | None = None):
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                await c.post(self.base + path, json=body)
        except httpx.HTTPError as e:
            log.warning("spotify %s: %s", path, e)

    async def status(self) -> dict | None:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(self.base + "/status")
                return r.json() if r.status_code == 200 and r.content else None
        except (httpx.HTTPError, ValueError):
            return None

    async def watch(self):
        import websockets
        url = "ws" + self.base[4:] + "/events"
        while True:
            try:
                async with websockets.connect(url, open_timeout=5) as ws:
                    self.available = True
                    await self.on_event("connected", await self.status() or {})
                    async for msg in ws:
                        ev = json.loads(msg)
                        await self.on_event(ev.get("type"), ev.get("data") or {})
            except (OSError, asyncio.TimeoutError, ValueError, Exception) as e:  # noqa: BLE001 - keep watching
                if isinstance(e, asyncio.CancelledError):
                    raise
                if self.available:
                    log.info("spotify events lost: %s", e)
                self.available = False
                await self.on_event("disconnected", {})
            await asyncio.sleep(5)


ITEM = re.compile(rb"<item><type>([0-9a-f]{8})</type><code>([0-9a-f]{8})</code><length>(\d+)</length>"
                  rb"(?:\s*<data encoding=\"base64\">\s*([A-Za-z0-9+/=\s]*?)</data>)?\s*</item>", re.S)


def parse_items(buf: bytes) -> tuple[list[tuple[str, str, bytes]], bytes]:
    """shairport-sync metadata: returns (items, rest of buffer not yet complete)."""
    items, end = [], 0
    for m in ITEM.finditer(buf):
        t = bytes.fromhex(m.group(1).decode()).decode("latin-1")
        c = bytes.fromhex(m.group(2).decode()).decode("latin-1")
        data = base64.b64decode(re.sub(rb"\s", b"", m.group(4))) if m.group(4) else b""
        items.append((t, c, data))
        end = m.end()
    rest = buf[end:]
    if len(rest) > 4 << 20:  # a broken stream never grows without bound
        rest = b""
    return items, rest


class AirPlay:
    def __init__(self, pipe: str, on_event):
        self.pipe = pipe
        self.on_event = on_event  # async (code, data)
        self.available = False

    async def watch(self):
        """Read the pipe without a thread: a thread blocked in open() kept the daemon from
        stopping until systemd killed it. The radio holds a write end of its own, so the pipe
        never reads as closed between shairport-sync's sessions."""
        loop = asyncio.get_running_loop()
        while True:
            if not os.path.exists(self.pipe):
                self.available = False
                await asyncio.sleep(5)
                continue
            try:
                rfd = os.open(self.pipe, os.O_RDONLY | os.O_NONBLOCK)
                wfd = os.open(self.pipe, os.O_WRONLY | os.O_NONBLOCK)
            except OSError as e:
                log.warning("airplay pipe: %s", e)
                await asyncio.sleep(5)
                continue
            self.available = True
            q: asyncio.Queue = asyncio.Queue()

            def readable():
                try:
                    while True:
                        chunk = os.read(rfd, 65536)
                        if not chunk:  # closed: start over
                            loop.remove_reader(rfd)
                            q.put_nowait(b"")
                            return
                        q.put_nowait(chunk)
                except BlockingIOError:
                    pass
                except OSError:
                    loop.remove_reader(rfd)
                    q.put_nowait(b"")
            loop.add_reader(rfd, readable)
            buf = b""
            try:
                while chunk := await q.get():
                    items, buf = parse_items(buf + chunk)
                    for t, c, data in items:
                        await self.on_event(t + "/" + c, data)
            finally:
                loop.remove_reader(rfd)
                os.close(rfd)
                os.close(wfd)
            await asyncio.sleep(1)
