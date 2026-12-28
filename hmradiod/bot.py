"""The Telegram chat commands the radio: long polling, so no inbound port.

Every message is tried as a command, then by the alarm parser, then (if one is set) by the
model. The Reports chat is obeyed, and private chats the admin approved (chats.py); any other
private chat is put on the waiting list and told so, a group or channel is ignored.
"""
import asyncio
import logging

import httpx

from . import alarm as alarm_mod, metrics
from .chats import Chats
from .actions import Refused
from .llm import Model, Unreachable
from .notify import API

log = logging.getLogger("hmradio.bot")

HELP = """Commands:
/now: what is playing
/play, /play <station or search>: play
/music <artist, album or title>: play from the library
/podcast <name>: the newest episode of a podcast you follow
/pause, /next, /stop
/vol <0-100>: volume
/alarm: the alarm, with buttons
/alarm 6:55, /alarm 0655 mon-fri, /alarm 6 55 once, /alarm on, /alarm off
Days: mon tue wed thu fri sat sun, mon-fri, weekdays, weekend, daily, once. 24-hour time only.
Anything else goes to the assistant, if one is set in Settings."""

WAIT = ("This chat waits until the radio's admin approves it: in the radio's web page, "
        "Settings › Telegram chats. Write again once it is approved.")


def sender(msg: dict) -> str:
    """How Telegram names who wrote: first and last name, then @username."""
    f = msg.get("from") or msg.get("chat") or {}
    name = " ".join(x for x in (f.get("first_name"), f.get("last_name")) if x)
    user = f.get("username")
    return f"{name} (@{user})" if name and user else name or (f"@{user}" if user else str(f.get("id", "")))


def keyboard(a: dict) -> dict:
    on = "🔔 On" if a["enabled"] else "🔕 Off"
    days = [{"text": ("● " if d in a["days"] else "") + alarm_mod.LABELS[d][:2], "callback_data": f"alarm:day:{d}"}
            for d in range(7)]
    return {"inline_keyboard": [
        [{"text": on, "callback_data": "alarm:toggle"},
         {"text": ("● " if not a["days"] else "") + "Once", "callback_data": "alarm:once"}],
        [{"text": ("● " if a.get("skip_holidays") else "") + "Not on holidays", "callback_data": "alarm:holidays"}],
        days[:4], days[4:],
        [{"text": "✓ Done", "callback_data": "alarm:done"}]]}


def done_text(view: dict) -> str:
    """The alarm as it stays once Done is pressed, with when it rings next."""
    nxt = ""
    if view.get("next"):
        import datetime as dt
        at = dt.datetime.fromisoformat(view["next"])
        nxt = f"\nNext: {alarm_mod.when(at, dt.datetime.now())}"
    return f"✅ {view['text']}{nxt}"


class Bot:
    POLL = 50  # seconds a getUpdates call waits for news

    def __init__(self, settings, actions, transport=None, api=API, chats=None):
        self.settings, self.actions, self.transport, self.api = settings, actions, transport, api
        self.chats = chats or Chats(actions.store)
        self.offset = None
        self.task = None
        self.last_error = ""

    # ---------- Telegram ----------
    def _cfg(self):
        v = self.settings.values(reveal=True)
        if not (v["telegram.token"] and v["telegram.commands"]):
            return None
        return v["telegram.token"], v["telegram.chat"] or ""

    async def call(self, client, token, method, body, timeout=15):
        try:
            r = await client.post(f"{self.api}/bot{token}/{method}", json=body, timeout=timeout)
        except httpx.HTTPError as e:
            raise ConnectionError(f"Telegram not reachable ({type(e).__name__})") from None
        if r.status_code != 200:
            raise ConnectionError(f"Telegram refused {method}: {r.status_code}")
        return r.json().get("result")

    def ours(self, chat: dict, conf_chat: str) -> bool:
        """The Reports chat, or a private chat the admin approved."""
        if chat.get("type") == "private" and self.chats.state(chat.get("id")) == "approved":
            return True
        if not conf_chat:
            return False
        if conf_chat.startswith("@"):
            return (chat.get("username") or "").lower() == conf_chat[1:].lower()
        return str(chat.get("id")) == conf_chat

    # ---------- what a message does ----------
    async def answer(self, text: str) -> tuple[str, dict | None]:
        """A reply and, for the alarm, its buttons."""
        t = text.strip()
        cmd, _, arg = t.partition(" ")
        cmd = cmd.split("@")[0].lower() if cmd.startswith("/") else ""
        arg = arg.strip()
        a = self.actions
        try:
            if cmd in ("/start", "/help"):
                return HELP, None
            if cmd == "/now":
                return a.now_playing(), None
            if cmd == "/play":
                return (await a.play_station(arg) if arg else await a.control("play")), None
            if cmd == "/music":
                return await a.play_library(arg), None
            if cmd == "/podcast":
                return await a.play_podcast(arg), None
            if cmd in ("/pause", "/next", "/prev", "/stop"):
                return await a.control(cmd[1:]), None
            if cmd in ("/vol", "/volume"):
                if not arg.isdigit():
                    return "Volume 0 to 100, for example /vol 30", None
                return await a.set_volume(int(arg)), None
            if cmd and cmd != "/alarm" and cmd != "/wake":
                return "Unknown command. /help lists them.", None
            try:
                changes = alarm_mod.parse(t)
            except alarm_mod.Invalid as e:
                if cmd or not (model := Model.from_settings(self.settings)):
                    return f"{e}\n/help shows the alarm forms.", None
                return await self._ask(model, t), None
            if changes is not None:
                al = self.actions.alarm.update(changes) if changes else self.actions.alarm.get()
                return alarm_mod.describe(al), keyboard(al)
            model = Model.from_settings(self.settings)
            if not model:
                return "Without an assistant set in Settings only commands work. /help lists them.", None
            return await self._ask(model, t), None
        except Refused as e:
            return f"Refused: {e}", None

    async def _ask(self, model, text):
        try:
            return await model.ask(text, self.actions, self.settings.get("name"))
        except Unreachable as e:
            return f"The assistant is not available: {e}"

    def press(self, data: str) -> dict:
        """An alarm button: the alarm after the change."""
        al = self.actions.alarm.get()
        if data == "alarm:toggle":
            return self.actions.alarm.update({"enabled": not al["enabled"]})
        if data == "alarm:once":
            return self.actions.alarm.update({"days": [] if al["days"] else alarm_mod.GROUPS["weekdays"]})
        if data == "alarm:holidays":
            return self.actions.alarm.update({"skip_holidays": not al["skip_holidays"]})
        if data.startswith("alarm:day:"):
            d = int(data.rsplit(":", 1)[1])
            days = set(al["days"]) ^ {d}
            return self.actions.alarm.update({"days": sorted(days)})
        return al

    # ---------- the loop ----------
    async def handle(self, client, token, conf_chat, upd: dict):
        msg = upd.get("message") or upd.get("channel_post")
        cq = upd.get("callback_query")
        if msg and msg.get("text"):
            chat = msg.get("chat", {})
            if not self.ours(chat, conf_chat):
                if chat.get("type") == "private" and "id" in chat:
                    await self.wait(client, token, conf_chat, chat["id"], sender(msg))
                else:
                    log.info("ignored a message from chat %s", chat.get("id"))
                return
            metrics.count("telegram")
            reply, kb = await self.answer(msg["text"])
            body = {"chat_id": msg["chat"]["id"], "text": reply[:4000]}
            if kb:
                body["reply_markup"] = kb
            await self.call(client, token, "sendMessage", body)
            metrics.count("telegram")
        elif cq:
            m = cq.get("message") or {}
            if not self.ours(m.get("chat", {}), conf_chat) or not str(cq.get("data", "")).startswith("alarm:"):
                return
            if cq["data"] == "alarm:done":
                await self.call(client, token, "answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Saved"})
                await self.call(client, token, "editMessageText", {
                    "chat_id": m["chat"]["id"], "message_id": m["message_id"],
                    "text": done_text(self.actions.alarm.view())})
                return
            al = self.press(cq["data"])
            await self.call(client, token, "answerCallbackQuery", {"callback_query_id": cq["id"]})
            await self.call(client, token, "editMessageText", {
                "chat_id": m["chat"]["id"], "message_id": m["message_id"],
                "text": alarm_mod.describe(al), "reply_markup": keyboard(al)})

    async def wait(self, client, token, conf_chat, chat_id, name):
        """An unknown private chat: listed waiting, told once, the Reports chat told once."""
        if not self.chats.note(chat_id, name):
            return
        log.info("chat %s waits for approval", chat_id)
        await self.call(client, token, "sendMessage", {"chat_id": chat_id, "text": WAIT})
        if conf_chat:
            await self.call(client, token, "sendMessage", {
                "chat_id": conf_chat,
                "text": f"{name} wrote to the bot and waits for approval: Settings › Telegram chats."[:4000]})

    async def poll_once(self, client) -> bool:
        cfg = self._cfg()
        if not cfg:
            return False
        token, conf_chat = cfg
        body = {"timeout": self.POLL, "allowed_updates": ["message", "channel_post", "callback_query"]}
        if self.offset is not None:
            body["offset"] = self.offset
        updates = await self.call(client, token, "getUpdates", body, timeout=self.POLL + 15) or []
        for upd in updates:
            self.offset = upd["update_id"] + 1
            try:
                await self.handle(client, token, conf_chat, upd)
            except Exception as e:  # noqa: BLE001 - one bad update must not stop the bot
                log.warning("bot: update %s: %s", upd.get("update_id"), e)
        return True

    async def run(self):
        async with httpx.AsyncClient(transport=self.transport) as client:
            while True:
                try:
                    if not await self.poll_once(client):
                        await asyncio.sleep(30)
                    self.last_error = ""
                except ConnectionError as e:
                    self.last_error = str(e)
                    log.info("bot: %s", e)
                    await asyncio.sleep(30)

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self.run())
