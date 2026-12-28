"""The radio's outgoing channel: Telegram today. Issues come from health checks; notices are anything else.

A failure never carries the request URL (it holds the bot token): callers get a short, clean reason.
"""
import httpx

from . import metrics

API = "https://api.telegram.org"


class NotConfigured(RuntimeError):
    pass


class SendFailed(RuntimeError):
    pass


class Telegram:
    def __init__(self, token: str, chat: str, api: str = API):
        self.token, self.chat, self.api = token, chat, api

    @classmethod
    def from_settings(cls, settings) -> "Telegram | None":
        v = settings.values(reveal=True)
        return cls(v["telegram.token"], v["telegram.chat"]) if v["telegram.token"] and v["telegram.chat"] else None

    def send(self, text: str, silent: bool = False):
        metrics.count("telegram")
        try:
            r = httpx.post(f"{self.api}/bot{self.token}/sendMessage", timeout=15,
                           json={"chat_id": self.chat, "text": text[:4000], "disable_notification": silent})
        except httpx.HTTPError as e:
            raise SendFailed(f"Telegram not reachable ({type(e).__name__})") from None
        if r.status_code != 200:
            try:
                why = r.json().get("description", "")
            except ValueError:
                why = ""
            raise SendFailed(f"Telegram refused: {r.status_code} {why}".strip()[:200]) from None
