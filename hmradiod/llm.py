"""Free text through a model: one OpenAI-compatible chat client with tools.

OpenAI, Ollama, Anthropic and Google all serve the OpenAI chat-completions shape; the provider
only picks the base URL. The model reaches the radio through `actions.Actions` and nothing else.
"""
import json
import logging
import re

import httpx

from . import alarm as alarm_mod, metrics
from .actions import Refused

log = logging.getLogger("hmradio.llm")

BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "ollama": "http://localhost:11434/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "google": "https://generativelanguage.googleapis.com/v1beta/openai",
}
# Used until the provider's model list has been read; a retired one is replaced from that list.
DEFAULT_MODELS = {"openai": "gpt-5-mini", "ollama": "qwen2.5:3b", "anthropic": "claude-haiku-5-5",
                  "google": "gemini-2.5-flash"}
# Price tiers by name, cheapest first. The radio's task is a short reply with a tool call, which
# the cheapest tier handles, so the automatic choice is the newest model of the cheapest tier.
# Providers publish no prices in their model lists; the names carry the tier.
TIERS = {"openai": [r"^gpt-[\d.]+-nano$", r"^gpt-[\d.]+-mini$|^gpt-4o-mini$", r"^gpt-|^o\d"],
         "anthropic": [r"haiku", r"sonnet", r"opus"],
         "google": [r"flash-lite", r"flash", r"pro"],
         "ollama": [r"."]}
TIER_NAMES = ["cheapest", "cheap", "larger"]
NOT_CHAT = ("audio", "realtime", "search", "transcribe", "tts", "image", "embedding", "whisper",
            "dall-e", "moderation", "davinci", "babbage", "codex", "computer-use", "preview")
EFFORT_KEY = "assistant_effort"  # store: {model: reasoning effort it accepts, or ""}
LOW_EFFORT = ["none", "minimal", "low"]
AUTO_KEY = "assistant_auto_model"  # store: {provider: model} picked from the list
TIMEOUT = 30
MAX_ROUNDS = 4

SYSTEM = """You control a kitchen radio called {name}. Answer in one or two short sentences, in the \
language of the message. Use the tools to act; never claim something happened unless a tool \
returned it, and repeat the tool's reply about the alarm word for word.

The radio has exactly one alarm. It is either on or off. It rings once (then switches itself \
off) or on chosen weekdays. Times are 24-hour: hour 0-23, minute 0-59. If the person writes \
am/pm or a time that is unclear, ask instead of guessing. The week starts on Monday. It can \
stay quiet on holidays (skip_holidays). There is no snooze and no second alarm: say so if asked.

Saved stations: {stations}."""


def _fn(name, description, props=None, required=None):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props or {}, "required": required or [], "additionalProperties": False}}}


TOOLS = [
    _fn("now_playing", "What is playing now."),
    _fn("play_station", "Play a saved station by name, else the best match from the station directory.",
        {"name": {"type": "string"}}, ["name"]),
    _fn("search_and_play_radio", "Find an internet radio station by name or genre and play it.",
        {"query": {"type": "string"}}, ["query"]),
    _fn("play_library", "Play tracks from the music library matching an artist, album or title.",
        {"query": {"type": "string"}}, ["query"]),
    _fn("play_podcast", "Play the newest episode of a followed podcast, by its name.",
        {"name": {"type": "string"}}, ["name"]),
    _fn("control", "Playback control.", {"action": {"type": "string", "enum": ["play", "pause", "next", "prev", "stop"]}},
        ["action"]),
    _fn("set_volume", "Set the volume.", {"level": {"type": "integer", "minimum": 0, "maximum": 100}}, ["level"]),
    _fn("get_alarm", "The alarm as it is set now."),
    _fn("set_alarm", "Change the alarm. Send only the fields that change. Setting a time switches it on.", {
        "hour": {"type": "integer", "minimum": 0, "maximum": 23},
        "minute": {"type": "integer", "minimum": 0, "maximum": 59},
        "days": {"type": "array", "items": {"type": "string", "enum": alarm_mod.DAYS},
                 "description": "Weekdays it rings on; empty or omitted with once=true for one time only."},
        "once": {"type": "boolean", "description": "Ring one time only, then switch off."},
        "enabled": {"type": "boolean"},
        "skip_holidays": {"type": "boolean", "description": "Stay quiet on school holidays and days off."},
    }),
]


class Unreachable(RuntimeError):
    pass


class ModelGone(Unreachable):
    """The provider has retired the model or never had it."""


def _why(r) -> str:
    try:
        return str(r.json().get("error", {}).get("message", ""))
    except (ValueError, AttributeError):
        return ""


def alarm_changes(args: dict) -> dict:
    """The model's set_alarm arguments to alarm fields; anything else is refused."""
    out = {}
    for k in ("hour", "minute", "enabled", "skip_holidays"):
        if k in args:
            out[k] = args[k]
    if args.get("once"):
        out["days"] = []
    elif "days" in args:
        days = args["days"]
        if not isinstance(days, list) or not all(d in alarm_mod.DAYS for d in days):
            raise Refused("days: mon to sun")
        out["days"] = [alarm_mod.DAYS.index(d) for d in days]
    if ("hour" in out) != ("minute" in out):
        raise Refused("give both hour and minute")
    if "hour" in out and "enabled" not in out:
        out["enabled"] = True
    if not out:
        raise Refused("nothing to change")
    return out


async def call_tool(actions, name: str, args: dict, by: str = "assistant") -> str:
    try:
        if name == "now_playing":
            return actions.now_playing()
        if name == "play_station":
            return await actions.play_station(args.get("name"), by=by)
        if name == "search_and_play_radio":
            return await actions.search_and_play_radio(args.get("query"), by=by)
        if name == "play_library":
            return await actions.play_library(args.get("query"), by=by)
        if name == "play_podcast":
            return await actions.play_podcast(args.get("name"), by=by)
        if name == "control":
            return await actions.control(args.get("action"), by=by)
        if name == "set_volume":
            return await actions.set_volume(args.get("level"), by=by)
        if name == "get_alarm":
            return actions.get_alarm()
        if name == "set_alarm":
            return actions.set_alarm(alarm_changes(args))
    except Refused as e:
        return f"Refused: {e}"
    return f"Refused: no tool {name}"


def _version(mid: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", mid))


def chat_models(ids: list[str]) -> list[str]:
    """The ids that are chat models under a stable name: no dated snapshots, no audio or images."""
    return [i for i in ids if not re.search(r"\d{4}-?\d{2}-?\d{2}$", i) and not any(w in i for w in NOT_CHAT)]


def tier(provider: str, mid: str) -> int:
    for n, pat in enumerate(TIERS.get(provider, [r"."])):
        if re.search(pat, mid):
            return n
    return len(TIER_NAMES) - 1


def ranked(provider: str, ids: list[str]) -> list[dict]:
    """Chat models cheapest tier first, newest first within a tier: what Settings offers."""
    out = sorted(chat_models(ids), key=lambda i: (tier(provider, i), [-n for n in _version(i)], i))
    return [{"id": i, "tier": TIER_NAMES[min(tier(provider, i), len(TIER_NAMES) - 1)]} for i in out]


def pick_model(provider: str, ids: list[str]) -> str | None:
    """The automatic choice: the newest model of the cheapest tier the list has."""
    ids = chat_models(ids)
    for pat in TIERS.get(provider, [r"."]):
        hits = [i for i in ids if re.search(pat, i)]
        if hits:
            return max(hits, key=_version)
    return None


def _efforts(why: str) -> list[str]:
    """The reasoning effort values an error message says the model accepts."""
    m = re.search(r"[Ss]upported values are:?\s*(.+)", why)
    return re.findall(r"'([a-z]+)'", m.group(1)) if m else []


class Model:
    def __init__(self, provider: str, model: str, key: str, base_url: str = "", transport=None, store=None):
        self.provider, self.key = provider, key
        self.store = store
        self.chosen = bool(model)  # named in Settings: never replaced
        auto = (store.get(AUTO_KEY) or {}).get(provider) if store and not model else None
        self.model = model or auto or DEFAULT_MODELS.get(provider, "")
        self.base = (base_url or BASE_URLS.get(provider, "")).rstrip("/")
        self.transport = transport

    @classmethod
    def from_settings(cls, settings, override: dict | None = None) -> "Model | None":
        v = {**settings.values(reveal=True), **{k: x for k, x in (override or {}).items() if x != ""}}
        p = v["assistant.provider"]
        if p == "none" or (p != "ollama" and not v["assistant.key"]):
            return None
        return cls(p, v["assistant.model"], v["assistant.key"], v["assistant.base_url"],
                   store=getattr(settings, "store", None))

    def _headers(self) -> dict:
        h = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        if self.provider == "anthropic" and self.key:
            h |= {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        return h

    async def models(self) -> list[str]:
        """The model ids the key may use, from the provider's list."""
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, transport=self.transport) as c:
                r = await c.get(f"{self.base}/models", headers=self._headers())
        except httpx.HTTPError as e:
            raise Unreachable(f"{self.provider} not reachable ({type(e).__name__})") from None
        if r.status_code != 200:
            raise Unreachable(f"{self.provider} refused the key: {r.status_code} {_why(r)}".strip()[:200])
        try:
            return sorted({(m.get("id") or m.get("name") or "").removeprefix("models/") for m in r.json().get("data", [])} - {""})
        except (ValueError, AttributeError):
            raise Unreachable(f"{self.provider} sent a model list that is not one") from None

    async def resolve(self) -> str:
        """Pick the small model from the list and keep it for next time."""
        chosen = pick_model(self.provider, await self.models())
        if not chosen:
            raise Unreachable(f"{self.provider} lists no model to use; name one in Settings")
        self.model = chosen
        if self.store:
            self.store.put(AUTO_KEY, {**(self.store.get(AUTO_KEY) or {}), self.provider: chosen})
        log.info("assistant model for %s: %s", self.provider, chosen)
        return chosen

    async def listing(self) -> dict:
        """Settings › Model: the models the key may use, cheapest first, and the automatic pick."""
        ids = await self.models()
        return {"models": ranked(self.provider, ids), "auto": pick_model(self.provider, ids) or ""}

    async def test(self) -> dict:
        """Settings › Test: the key works, the models it may use, the one in use, one reply."""
        ids = await self.models()
        if not self.chosen:
            await self.resolve()
        msg = await self._complete([{"role": "user", "content": "Answer with the single word: ready"}], tools=False)
        return {"ok": True, "model": self.model, "automatic": not self.chosen,
                "tier": TIER_NAMES[min(tier(self.provider, self.model), len(TIER_NAMES) - 1)],
                "models": ranked(self.provider, ids), "reply": (msg.get("content") or "").strip()[:80]}

    async def _complete(self, messages: list, tools: bool = True, retry: bool = True) -> dict:
        try:
            return await self._post(messages, tools)
        except ModelGone:
            if self.chosen or not retry:
                raise Unreachable(f"{self.provider} has no model {self.model}; name another in Settings") from None
            log.info("assistant model %s is gone; choosing again", self.model)
            await self.resolve()
            return await self._complete(messages, tools, retry=False)

    def _effort(self) -> str | None:
        """The lowest reasoning effort this model takes; None leaves the parameter out."""
        if self.provider != "openai" or not re.match(r"gpt-5|o\d", self.model):
            return None
        known = (self.store.get(EFFORT_KEY) or {}).get(self.model) if self.store else None
        if known is None:
            known = getattr(self, "_effort_seen", {}).get(self.model)
        return "minimal" if known is None else (known or None)

    def _learn_effort(self, why: str) -> bool:
        """A refused reasoning effort: keep the lowest the model takes. True to try again."""
        ok = _efforts(why)
        value = next((e for e in LOW_EFFORT if e in ok), "")
        if value == self._effort():
            return False
        self._effort_seen = {**getattr(self, "_effort_seen", {}), self.model: value}
        if self.store:
            self.store.put(EFFORT_KEY, {**(self.store.get(EFFORT_KEY) or {}), self.model: value})
        log.info("assistant model %s takes reasoning effort %r", self.model, value or "(left out)")
        return True

    async def _post(self, messages: list, tools: bool, again: bool = True) -> dict:
        body = {"model": self.model, "messages": messages}
        if tools:
            body["tools"] = TOOLS
        effort = self._effort()
        if effort:
            body["reasoning_effort"] = effort
        metrics.count("api_requests")
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, transport=self.transport) as c:
                r = await c.post(f"{self.base}/chat/completions", json=body, headers=self._headers())
        except httpx.HTTPError as e:
            metrics.count("api_errors")
            raise Unreachable(f"{self.provider} not reachable ({type(e).__name__})") from None
        if r.status_code != 200:
            metrics.count("api_errors")
            why = _why(r)
            if r.status_code == 400 and effort and "reasoning_effort" in why and again and self._learn_effort(why):
                return await self._post(messages, tools, again=False)
            if r.status_code in (400, 404) and re.search(r"model", why, re.I) and re.search(
                    r"deprecat|not exist|not found|does not have access|unknown|retired|invalid model", why, re.I):
                raise ModelGone(why)
            raise Unreachable(f"{self.provider} refused: {r.status_code} {why}".strip()[:200])
        try:
            data = r.json()
            usage = data.get("usage") or {}
            metrics.count("api_tokens", float(usage.get("total_tokens") or
                                              (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)))
            return data["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, AttributeError, TypeError):
            raise Unreachable(f"{self.provider} sent an answer that is not a chat reply") from None

    async def ask(self, text: str, actions, name: str = "HMRadio") -> str:
        stations = ", ".join(s["name"] for s in actions.store.stations()) or "none"
        messages = [{"role": "system", "content": SYSTEM.format(name=name, stations=stations)},
                    {"role": "user", "content": text}]
        alarm_reply = None
        for _ in range(MAX_ROUNDS):
            msg = await self._complete(messages)
            calls = msg.get("tool_calls") or []
            if not calls:
                reply = (msg.get("content") or "").strip() or "Done."
                # The alarm is echoed from what was stored, whatever the model wrote.
                return f"{reply}\n{alarm_reply}" if alarm_reply and alarm_reply not in reply else reply
            messages.append({"role": "assistant", "content": msg.get("content"), "tool_calls": calls})
            for c in calls:
                fn = c.get("function", {})
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = None
                out = await call_tool(actions, fn.get("name", ""), args) if isinstance(args, dict) else "Refused: arguments are not JSON"
                if fn.get("name") in ("set_alarm", "get_alarm") and not out.startswith("Refused"):
                    alarm_reply = out
                log.info("tool %s %s -> %s", fn.get("name"), args, out)
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": out})
        return alarm_reply or "That took too many steps; try a shorter request."
