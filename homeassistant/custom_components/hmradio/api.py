"""The radio's /api/v1, with an API token from the radio's Settings › API."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable

import aiohttp

_LOGGER = logging.getLogger(__name__)
TIMEOUT = aiohttp.ClientTimeout(total=10)


class AuthFailed(Exception):
    """The token was refused (revoked, or never valid)."""


class CannotConnect(Exception):
    """The radio did not answer."""


def base_url(host: str) -> str:
    host = host.strip().rstrip("/")
    return host if host.startswith(("http://", "https://")) else f"http://{host}"


class HMRadioClient:
    def __init__(self, session: aiohttp.ClientSession, host: str, token: str) -> None:
        self.session, self.base, self.token = session, base_url(host), token

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}

    async def request(self, method: str, path: str, body: dict | None = None):
        try:
            async with self.session.request(method, f"{self.base}/api/v1{path}", json=body,
                                            headers=self.headers, timeout=TIMEOUT) as r:
                if r.status == 401:
                    raise AuthFailed
                if r.status >= 400:
                    raise CannotConnect(f"{method} {path}: HTTP {r.status} {await r.text()}")
                return await r.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise CannotConnect(str(e)) from e

    async def bytes(self, path: str) -> tuple[bytes | None, str | None]:
        """A picture from the radio (path as the state gives it, /api/art?...)."""
        if path.startswith("/api/") and not path.startswith("/api/v1/"):
            path = "/api/v1/" + path[len("/api/"):]
        try:
            async with self.session.get(f"{self.base}{path}", headers=self.headers, timeout=TIMEOUT) as r:
                if r.status != 200:
                    return None, None
                return await r.read(), r.content_type
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None, None

    async def state(self) -> dict:
        return await self.request("GET", "/state")

    async def health(self) -> dict:
        return await self.request("GET", "/health")

    async def stations(self) -> list[dict]:
        return await self.request("GET", "/stations")

    async def player(self, action: str) -> dict:
        return await self.request("POST", f"/player/{action}")

    async def volume(self, level: int) -> dict:
        return await self.request("POST", "/volume", {"level": max(0, min(100, level))})

    async def play_station(self, sid: int) -> dict:
        return await self.request("POST", f"/stations/{sid}/play")

    async def set_alarm(self, changes: dict) -> dict:
        return await self.request("PUT", "/alarm", changes)

    async def listen(self, on_state: Callable[[dict], None], on_up: Callable[[bool], Awaitable[None] | None]) -> None:
        """Follow WS /api/v1/events until cancelled; reconnects after a drop."""
        from .const import RECONNECT_SECONDS
        url = self.base.replace("http", "ws", 1) + "/api/v1/events"
        while True:
            try:
                async with self.session.ws_connect(url, headers=self.headers, heartbeat=30) as ws:
                    on_up(True)
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                on_state(json.loads(msg.data))
                            except ValueError:
                                pass
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
                _LOGGER.debug("events: %s", e)
            on_up(False)
            await asyncio.sleep(RECONNECT_SECONDS)
