"""The Telegram bot and the model: commands, alarm buttons, foreign chats, tool calls."""
import asyncio
import json

import httpx
import pytest

from hmradiod import alarm as al
from hmradiod.actions import Actions
from hmradiod.bot import Bot, keyboard
from hmradiod.llm import Model, alarm_changes

from .test_alarm import MemStore

CHAT = "-100123"


class FakeRadio:
    def __init__(self):
        self.calls, self.vol = [], 20

    def state(self):
        return {"source": "radio", "station": "Jazz FM", "title": "So What", "artist": "Miles Davis",
                "playing": True, "volume": self.vol}

    async def control(self, a, by="web"):
        self.calls.append(("control", a))
        self.by = by

    async def set_volume(self, v, by=None):
        self.vol = v
        self.calls.append(("volume", v))

    async def play_station(self, st, by="web"):
        self.calls.append(("station", st["name"]))
        self.by = by

    async def play_uris(self, uris, pos=0, by="web"):
        self.calls.append(("uris", uris))
        self.by = by

    async def play_loop(self, uri, by="alarm"):
        self.calls.append(("loop", uri))
        self.by = by

    def ramp(self, start, target, step=10, every=60):
        self.calls.append(("ramp", start, target, step, every))


class Stations(MemStore):
    ROWS = [{"id": 1, "name": "Jazz FM", "url": "http://j", "favicon": ""},
            {"id": 2, "name": "Classic", "url": "http://c", "favicon": ""}]

    def stations(self):
        return self.ROWS

    def station(self, sid):
        return next((s for s in self.ROWS if s["id"] == sid), None)


class FakeSettings:
    def __init__(self, **kw):
        self.v = {"telegram.token": "1:x", "telegram.chat": CHAT, "telegram.commands": True, "name": "HMRadio",
                  "assistant.provider": "none", "assistant.model": "", "assistant.key": "", "assistant.base_url": "", **kw}

    def values(self, reveal=False):
        return self.v

    def get(self, k):
        return self.v[k]


def rig(**settings):
    store, radio = Stations(), FakeRadio()
    alarm = al.Alarm(store, lambda a: None)
    return Bot(FakeSettings(**settings), Actions(radio, store, alarm, None)), radio, alarm


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_commands_act_on_the_radio():
    bot, radio, _ = rig()
    assert "So What" in run(bot.answer("/now"))[0]
    assert run(bot.answer("/play classic"))[0] == "Playing Classic."
    assert run(bot.answer("/pause"))[0] == "Paused."
    assert run(bot.answer("/vol 35"))[0] == "Volume 35."
    assert "0 to 100" in run(bot.answer("/vol loud"))[0]
    assert ("station", "Classic") in radio.calls and ("control", "pause") in radio.calls
    assert "Unknown command" in run(bot.answer("/reboot"))[0]


def test_alarm_without_a_model():
    bot, _, alarm = rig()
    reply, kb = run(bot.answer("/alarm 0655 mon-fri"))
    assert reply == "Alarm on: 06:55, Mon–Fri" and kb
    assert run(bot.answer("wake me up at 7:00 sat sun"))[0] == "Alarm on: 07:00, Sat, Sun"
    assert "24-hour" in run(bot.answer("/alarm 7pm"))[0]
    assert alarm.get()["hour"] == 7  # the refused one changed nothing
    assert run(bot.answer("/alarm off"))[0] == "Alarm off: 07:00, Sat, Sun"
    assert "only commands" in run(bot.answer("play some jazz"))[0]


def test_alarm_buttons():
    bot, _, alarm = rig()
    alarm.update({"days": [0, 1, 2, 3, 4], "enabled": False})
    assert bot.press("alarm:toggle")["enabled"] is True
    assert bot.press("alarm:day:5")["days"] == [0, 1, 2, 3, 4, 5]
    assert bot.press("alarm:day:0")["days"] == [1, 2, 3, 4, 5]
    assert bot.press("alarm:once")["days"] == []
    rows = json.dumps(keyboard(bot.press("alarm:once")), ensure_ascii=False)
    assert "● Mo" in rows and "● Sa" not in rows


def telegram(updates, sent):
    def handler(req: httpx.Request):
        method = req.url.path.rsplit("/", 1)[1]
        body = json.loads(req.content or b"{}")
        if method == "getUpdates":
            out, updates[:] = list(updates), []
            return httpx.Response(200, json={"ok": True, "result": out})
        sent.append((method, body))
        return httpx.Response(200, json={"ok": True, "result": {}})
    return httpx.MockTransport(handler)


def test_only_the_configured_chat_is_obeyed():
    bot, radio, _ = rig()
    sent = []
    updates = [
        {"update_id": 1, "message": {"chat": {"id": 999}, "text": "/pause"}},
        {"update_id": 2, "message": {"chat": {"id": int(CHAT)}, "text": "/pause"}},
        {"update_id": 3, "channel_post": {"chat": {"id": int(CHAT)}, "text": "/alarm 6:30"}},
    ]

    async def go():
        async with httpx.AsyncClient(transport=telegram(updates, sent)) as c:
            await bot.poll_once(c)
    run(go())
    assert radio.calls == [("control", "pause")]
    assert [b["text"] for m, b in sent] == ["Paused.", "Alarm on: 06:30, Mon–Fri"]
    assert "reply_markup" in sent[1][1] and bot.offset == 4


def test_a_button_press_edits_the_alarm_message():
    bot, _, alarm = rig()
    sent = []
    updates = [{"update_id": 5, "callback_query": {"id": "q", "data": "alarm:toggle",
                                                   "message": {"message_id": 7, "chat": {"id": int(CHAT)}}}}]

    async def go():
        async with httpx.AsyncClient(transport=telegram(updates, sent)) as c:
            await bot.poll_once(c)
    run(go())
    assert [m for m, _ in sent] == ["answerCallbackQuery", "editMessageText"]
    assert sent[1][1]["text"] == "Alarm on: 07:00, Mon–Fri" and alarm.get()["enabled"]


def test_model_arguments_are_checked():
    assert alarm_changes({"hour": 6, "minute": 45, "days": ["mon", "fri"]}) == {
        "hour": 6, "minute": 45, "days": [0, 4], "enabled": True}
    assert alarm_changes({"once": True, "hour": 5, "minute": 0})["days"] == []
    for bad in ({"hour": 6}, {"days": ["monday"]}, {}):
        try:
            alarm_changes(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def openai(script, seen):
    """A recorded chat-completions shape: each request gets the next scripted message."""
    def handler(req: httpx.Request):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": script.pop(0)}]})
    return httpx.MockTransport(handler)


def test_free_text_alarm_through_the_model_is_echoed_from_the_store():
    bot, _, alarm = rig(**{"assistant.provider": "openai", "assistant.key": "k"})
    seen = []
    script = [
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "set_alarm", "arguments": json.dumps({"hour": 6, "minute": 45, "days": ["mon", "tue", "wed", "thu", "fri"]})}}]},
        {"role": "assistant", "content": "Done, I set it for 6:45."},
    ]
    model = Model("openai", "", "k", transport=openai(script, seen))
    reply = run(model.ask("wake me at quarter to seven on workdays", bot.actions))
    assert alarm.get()["hour"] == 6 and alarm.get()["minute"] == 45 and alarm.get()["days"] == [0, 1, 2, 3, 4]
    assert reply.endswith("Alarm on: 06:45, Mon–Fri")
    first = seen[0]
    assert first["model"] == "gpt-5-mini" and first["reasoning_effort"] == "minimal"
    assert {t["function"]["name"] for t in first["tools"]} >= {"set_alarm", "play_station", "now_playing"}
    assert seen[1]["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "content": "Alarm on: 06:45, Mon–Fri"}


def test_a_bad_model_time_is_refused_and_nothing_changes():
    bot, _, alarm = rig()
    script = [
        {"role": "assistant", "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "set_alarm", "arguments": json.dumps({"hour": 18, "minute": 75})}}]},
        {"role": "assistant", "content": "That time does not exist."},
    ]
    seen = []
    reply = run(Model("openai", "", "k", transport=openai(script, seen)).ask("x", bot.actions))
    assert reply == "That time does not exist." and alarm.get()["hour"] == 7
    assert seen[1]["messages"][-1]["content"].startswith("Refused")


def test_model_unreachable_gives_a_plain_reply():
    bot, _, _ = rig(**{"assistant.provider": "openai", "assistant.key": "k"})

    def down(req):
        raise httpx.ConnectError("no route")
    import hmradiod.bot as botmod
    orig = botmod.Model.from_settings
    botmod.Model.from_settings = classmethod(lambda cls, s: Model("openai", "", "k", transport=httpx.MockTransport(down)))
    try:
        reply = run(bot.answer("play something calm"))[0]
    finally:
        botmod.Model.from_settings = orig
    assert reply.startswith("The assistant is not available") and "k" not in reply.split(":", 1)[1].split()


class StatusMPD:
    def __init__(self, sounding):
        self.sounding, self.radio = sounding, None

    async def one(self, cmd):
        name = self.radio.calls[-1][1] if self.radio.calls else ""
        return {"state": "play", "elapsed": "1.5"} if name in self.sounding else {"state": "play", "elapsed": "0"}


def ring_rig(sounding, monkeypatch):
    import hmradiod.actions as act
    store, radio = Stations(), FakeRadio()
    mpd = StatusMPD(sounding)
    mpd.radio = radio
    a = Actions(radio, store, al.Alarm(store, lambda x: None), mpd)
    a.SETTLE = 2
    tones = []

    async def fake_run(argv, stdin=None, timeout=30):
        tones.append(argv)
        return 0, ""

    async def no_sleep(s):
        return None
    monkeypatch.setattr(act.system, "run", fake_run)
    monkeypatch.setattr(act.asyncio, "sleep", no_sleep)
    return a, radio, tones


def test_the_alarm_falls_back_to_another_station_then_a_tone(monkeypatch):
    a, radio, tones = ring_rig({"Classic"}, monkeypatch)
    run(a.ring({**al.DEFAULT, "station": 1, "volume": 25}))
    assert radio.calls == [("volume", 10), ("station", "Jazz FM"), ("station", "Classic"),
                           ("ramp", 10, 25, 10, 60)] and not tones and radio.by == "alarm"
    a, radio, tones = ring_rig(set(), monkeypatch)
    run(a.ring({**al.DEFAULT, "station": 2}))
    # three tries, then no fallback track and no tone file: the speaker tone at the alarm's volume
    assert [c[1] for c in radio.calls[1:4]] == ["Classic", "Jazz FM", "Classic"] and "sine" in tones[0]


def test_the_alarm_plays_the_fallback_track_then_the_beeps(monkeypatch, tmp_path):
    a, radio, tones = ring_rig({"Music/Thunder.mp3"}, monkeypatch)
    run(a.ring({**al.DEFAULT, "station": 1, "volume": 40, "fallback": "Music/Thunder.mp3"}))
    assert radio.calls[-2:] == [("loop", "Music/Thunder.mp3"), ("ramp", 10, 40, 10, 60)] and radio.by == "alarm fallback"
    tone = tmp_path / "alarm-tone.wav"
    a, radio, tones = ring_rig({"file://" + str(tone)}, monkeypatch)
    a.tone_path = tone
    run(a.ring({**al.DEFAULT, "station": 1, "volume": 40}))
    assert radio.calls[-2] == ("loop", "file://" + str(tone)) and tone.read_bytes()[:4] == b"RIFF" and not tones


def test_alarm_fallback_must_be_a_library_track():
    assert al.validate({"fallback": "AC_DC/Thunderstruck.mp3"}) == {"fallback": "AC_DC/Thunderstruck.mp3"}
    assert al.validate({"fallback": None}) == {"fallback": None}
    for bad in ("http://x/y.mp3", "/etc/passwd", "../x.mp3", "", 5):
        with pytest.raises(al.Invalid):
            al.validate({"fallback": bad})


def test_alarm_menu_has_done():
    bot, _, alarm = rig()
    kb = keyboard(alarm.get())
    assert kb["inline_keyboard"][-1] == [{"text": "✓ Done", "callback_data": "alarm:done"}]
    alarm.update({"enabled": True, "hour": 6, "minute": 55, "days": [0]})
    from hmradiod.bot import done_text
    t = done_text(alarm.view())
    assert t.startswith("✅ Alarm on: 06:55, Mon") and "\nNext: Mon " in t and t.endswith("06:55")


def test_model_is_picked_from_the_list():
    from hmradiod.llm import pick_model
    ids = ["gpt-4o-mini", "gpt-5-mini-2025-08-07", "gpt-5.1-mini", "gpt-5.2-mini", "gpt-5.2", "gpt-5.2-nano",
           "gpt-realtime-mini", "gpt-5.2-mini-search-preview"]
    assert pick_model("openai", ids) == "gpt-5.2-nano"                 # the cheapest tier
    assert pick_model("openai", ["gpt-4o-mini", "o3"]) == "gpt-4o-mini"
    assert pick_model("anthropic", ["claude-opus-5-5", "claude-haiku-5-5", "claude-haiku-4-5-20251001"]) == "claude-haiku-5-5"
    assert pick_model("google", ["gemini-2.5-flash", "gemini-3-flash", "gemini-3-pro", "gemini-3-flash-lite"]) == "gemini-3-flash-lite"
    from hmradiod.llm import ranked
    r = ranked("openai", ids + ["text-embedding-3-small", "tts-1"])
    assert [m["id"] for m in r] == ["gpt-5.2-nano", "gpt-5.2-mini", "gpt-5.1-mini", "gpt-4o-mini", "gpt-5.2"]
    assert [m["tier"] for m in r] == ["cheapest", "cheap", "cheap", "cheap", "larger"]


def test_a_refused_reasoning_effort_is_lowered_and_kept():
    store, sent = MemStore(), []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        sent.append(body.get("reasoning_effort"))
        if body.get("reasoning_effort") == "minimal":
            return httpx.Response(400, json={"error": {"message": "Unsupported value: 'reasoning_effort' does not support "
                "'minimal' with this model. Supported values are: 'none', 'low', 'medium', 'high', and 'xhigh'."}})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
    m = Model("openai", "gpt-5.4-nano", "k", transport=httpx.MockTransport(handler), store=store)
    assert run(m._complete([{"role": "user", "content": "hi"}]))["content"] == "ok"
    assert sent == ["minimal", "none"] and store.get("assistant_effort") == {"gpt-5.4-nano": "none"}
    again = Model("openai", "gpt-5.4-nano", "k", transport=httpx.MockTransport(handler), store=store)
    run(again._complete([{"role": "user", "content": "hi"}]))
    assert sent[-1] == "none" and len(sent) == 3                     # remembered: one request


def test_the_bot_token_never_reaches_the_log(capsys):
    import logging
    from hmradiod.__main__ import setup_logging
    root = logging.getLogger()
    saved, level = root.handlers[:], root.level
    try:
        setup_logging()
        fake = "123456789:AAAA" + "b" * 30
        logging.getLogger("httpx").warning("POST https://api.telegram.org/bot%s/getUpdates failed", fake)
        logging.getLogger("hmradio.bot").info("x https://api.telegram.org/bot%s/sendMessage", fake)
    finally:
        root.handlers, root.level = saved, level
    err = capsys.readouterr().err
    assert fake not in err and err.count("bot<token>") == 2


def test_a_retired_model_is_replaced_from_the_list_and_kept():
    store, seen = MemStore(), []

    def handler(req: httpx.Request):
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-5.2-mini"}, {"id": "gpt-5.2"}]})
        body = json.loads(req.content)
        seen.append(body["model"])
        if body["model"] == "gpt-5-mini":
            return httpx.Response(404, json={"error": {"message": "The model `gpt-5-mini` has been deprecated"}})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ready"}}]})
    m = Model("openai", "", "k", transport=httpx.MockTransport(handler), store=store)
    assert run(m._complete([{"role": "user", "content": "hi"}]))["content"] == "ready"
    assert seen == ["gpt-5-mini", "gpt-5.2-mini"] and store.get("assistant_auto_model") == {"openai": "gpt-5.2-mini"}
    assert Model("openai", "", "k", store=store).model == "gpt-5.2-mini"
    # a model named in Settings is never swapped behind the person's back
    named = Model("openai", "gpt-5-mini", "k", transport=httpx.MockTransport(handler), store=MemStore())
    with pytest.raises(Exception, match="no model gpt-5-mini"):
        run(named._complete([{"role": "user", "content": "hi"}]))
    t = run(Model("openai", "", "k", transport=httpx.MockTransport(handler), store=MemStore()).test())
    assert t["model"] == "gpt-5.2-mini" and t["automatic"] and t["tier"] == "cheap" and t["reply"] == "ready"
    assert t["models"] == [{"id": "gpt-5.2-mini", "tier": "cheap"}, {"id": "gpt-5.2", "tier": "larger"}]


def test_the_model_list_is_cheapest_first_with_the_automatic_pick():
    def handler(req: httpx.Request):
        assert req.url.path.endswith("/models")  # listing asks the model nothing
        return httpx.Response(200, json={"data": [{"id": "gpt-5.2"}, {"id": "gpt-5.2-mini"}, {"id": "gpt-5.2-mini-2026-01-01"}]})
    r = run(Model("openai", "", "k", transport=httpx.MockTransport(handler)).listing())
    assert [m["id"] for m in r["models"]] == ["gpt-5.2-mini", "gpt-5.2"] and r["auto"] == "gpt-5.2-mini"


def private(uid, text, first="Anna", uid_update=10):
    return {"update_id": uid_update, "message": {"chat": {"id": uid, "type": "private"},
                                                 "from": {"id": uid, "first_name": first}, "text": text}}


def poll(bot, updates, sent):
    async def go():
        async with httpx.AsyncClient(transport=telegram(updates, sent)) as c:
            await bot.poll_once(c)
    run(go())


def test_a_new_private_chat_waits_until_approved_and_revoke_shuts_it_out():
    bot, radio, _ = rig()
    sent = []
    poll(bot, [private(42, "/pause"), private(42, "/pause", uid_update=11)], sent)
    assert radio.calls == []
    assert [(b["chat_id"], "waits" in b["text"]) for _, b in sent] == [(42, True), (CHAT, True)]  # told once each
    assert [(c["id"], c["name"], c["state"]) for c in bot.chats.rows()] == [(42, "Anna", "waiting")]

    assert bot.chats.approve(42)
    sent.clear()
    poll(bot, [private(42, "/pause", uid_update=12)], sent)
    assert radio.calls == [("control", "pause")] and sent[0][1] == {"chat_id": 42, "text": "Paused."}

    assert bot.chats.revoke(42)
    sent.clear()
    poll(bot, [private(42, "/pause", uid_update=13)], sent)
    assert radio.calls == [("control", "pause")] and "waits" in sent[0][1]["text"]
    assert bot.chats.state(42) == "waiting"


def test_groups_never_wait_and_the_bot_works_without_a_reports_chat():
    bot, radio, _ = rig(**{"telegram.chat": ""})
    sent = []
    poll(bot, [{"update_id": 1, "message": {"chat": {"id": -5, "type": "group"}, "text": "/pause"}},
               private(7, "/now")], sent)
    assert radio.calls == [] and [b["chat_id"] for _, b in sent] == [7]
    assert [c["id"] for c in bot.chats.rows()] == [7]


def test_the_waiting_list_is_capped_oldest_out():
    from hmradiod.chats import MAX_WAITING, Chats
    from .test_alarm import MemStore
    c = Chats(MemStore())
    c.note(1, "Kept", now=0)
    c.approve(1)
    for i in range(MAX_WAITING + 5):
        c.note(100 + i, f"s{i}", now=10 + i)
    ids = [r["id"] for r in c.waiting()]
    assert len(ids) == MAX_WAITING and 100 not in ids and 100 + MAX_WAITING + 4 in ids
    assert c.state(1) == "approved" and not c.note(1, "Kept")
