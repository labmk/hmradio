"""Settings schema: every value a person can change, with its form."""
import json
import re

from .updates import valid_window

NAME_RE = re.compile(r"^[A-Za-z0-9 ._-]{1,40}$")
TOKEN_RE = re.compile(r"^[0-9]{5,15}:[A-Za-z0-9_-]{30,60}$")
CHAT_RE = re.compile(r"^(-?[0-9]{5,20}|@[A-Za-z][A-Za-z0-9_]{4,31})$")

# Sound output -> ALSA card id. The MiniAmp is the hifiberry-dac overlay, read at boot.
OUTPUTS = {"jack": "Headphones", "miniamp": "sndrpihifiberry", "hdmi": "vc4hdmi0"}

ACTIONS = ["toggle", "next", "prev", "volume_up", "volume_down", "mute", "stop",
           "preset_1", "preset_2", "preset_3", "preset_4", "preset_5", "preset_6"]

KEY_CHOICES = [{"value": "toggle", "label": "Play or pause"}, {"value": "next", "label": "Next"},
               {"value": "prev", "label": "Previous"}, {"value": "volume_up", "label": "Volume up"},
               {"value": "volume_down", "label": "Volume down"}, {"value": "mute", "label": "Mute"},
               {"value": "stop", "label": "Stop"},
               *({"value": f"preset_{n}", "label": f"Station {n}"} for n in range(1, 7)),
               {"value": "none", "label": "Nothing"}]


def _key(name, label, default):
    return {"key": f"keypad.{name}", "type": "enum", "label": f"USB keypad: {label}", "group": "Buttons",
            "default": default, "choices": KEY_CHOICES}


SCHEMA = [
    {"key": "name", "type": "string", "label": "Radio name (Spotify and AirPlay show it)", "group": "General", "default": "HMRadio"},
    {"key": "system.leds", "type": "bool", "label": "Board lights (power and activity)", "group": "General", "default": False},
    {"key": "audio.output", "type": "enum", "label": "Speakers", "group": "Sound", "default": "jack",
     "choices": [{"value": "jack", "label": "3.5 mm jack"}, {"value": "miniamp", "label": "HiFiBerry MiniAmp (2 × 3 W)"},
                 {"value": "hdmi", "label": "HDMI"}]},
    {"key": "audio.max_volume", "type": "int", "label": "Maximum volume", "group": "Sound", "default": 100, "min": 10, "max": 100},
    {"key": "alarm.holidays", "type": "string", "label": "Holiday calendars (ICS addresses, a space between two)",
     "group": "Alarm", "default": "", "secret": True, "max_len": 2000},
    {"key": "keypad.enabled", "type": "bool", "label": "Use a USB keypad", "group": "Buttons", "default": True},
    _key("prev", "previous key", "prev"),
    _key("play", "play/pause key", "toggle"),
    _key("next", "next key", "next"),
    _key("volume_down", "knob left", "volume_down"),
    _key("volume_up", "knob right", "volume_up"),
    _key("mute", "knob press", "mute"),
    {"key": "inputs.enabled", "type": "bool", "label": "Use the buttons and knob on GPIO pins", "group": "Buttons", "default": False},
    {"key": "inputs.chip", "type": "string", "label": "GPIO chip", "group": "Buttons", "default": "/dev/gpiochip0"},
    {"key": "inputs.buttons", "type": "json", "label": "Buttons: [{\"pin\": 17, \"action\": \"toggle\"}]", "group": "Buttons", "default": []},
    {"key": "inputs.rotary", "type": "json", "label": "Knob: {\"a\": 5, \"b\": 6, \"press\": 13, \"step\": 3}", "group": "Buttons", "default": {}},
    {"key": "library.share", "type": "string", "label": "Music share (//host/share or host:/path), empty for none", "group": "Music", "default": ""},
    {"key": "library.share_user", "type": "string", "label": "Share user", "group": "Music", "default": ""},
    {"key": "library.share_password", "type": "string", "label": "Share password", "group": "Music", "default": "", "secret": True},
    {"key": "backup.nightly", "type": "bool", "label": "Copy a backup to the music share each night (without secrets)",
     "group": "Music", "default": True},
    {"key": "update.auto", "type": "bool", "label": "Update automatically inside the update window", "group": "Updates", "default": True},
    {"key": "update.window", "type": "string", "label": "Update window (local time, HH:MM-HH:MM; a reboot an update needs waits for it too)",
     "group": "Updates", "default": "03:00-05:00"},
    {"key": "telegram.token", "type": "string", "label": "Telegram bot token", "group": "Reports", "default": "", "secret": True},
    {"key": "telegram.chat", "type": "string", "label": "Telegram chat or channel (id or @name)", "group": "Reports", "default": ""},
    {"key": "telegram.notices", "type": "bool", "label": "Also send notices (started, updated)", "group": "Reports", "default": True},
    {"key": "telegram.commands", "type": "bool", "label": "Take commands (this chat and the approved chats)", "group": "Reports", "default": True},
    {"key": "catalogues.jamendo_id", "type": "string", "label": "Jamendo client id (devportal.jamendo.com)", "group": "Free music",
     "default": "", "secret": True},
    {"key": "catalogues.soundcloud_id", "type": "string", "label": "SoundCloud client id", "group": "Free music", "default": "", "secret": True},
    {"key": "catalogues.soundcloud_secret", "type": "string", "label": "SoundCloud client secret", "group": "Free music",
     "default": "", "secret": True},
    {"key": "hass.enabled", "type": "bool", "label": "Show the radio in Home Assistant (MQTT)", "group": "Home Assistant", "default": False},
    {"key": "hass.broker", "type": "string", "label": "MQTT broker (host or host:port)", "group": "Home Assistant", "default": ""},
    {"key": "hass.user", "type": "string", "label": "MQTT user", "group": "Home Assistant", "default": ""},
    {"key": "hass.password", "type": "string", "label": "MQTT password", "group": "Home Assistant", "default": "", "secret": True},
    {"key": "alerts.cpu", "type": "int", "label": "Alert when the CPU stays over (%)", "group": "Alerts", "default": 90, "min": 50, "max": 100},
    {"key": "alerts.ram", "type": "int", "label": "Alert when memory stays over (%)", "group": "Alerts", "default": 90, "min": 50, "max": 100},
    {"key": "alerts.disk", "type": "int", "label": "Alert when a disk is fuller than (%)", "group": "Alerts", "default": 90, "min": 50, "max": 100},
    {"key": "alerts.api_tokens_day", "type": "int", "label": "Alert when the assistant uses more API tokens a day than (0 for never)",
     "group": "Alerts", "default": 200000, "min": 0, "max": 100000000},
    {"key": "assistant.provider", "type": "enum", "label": "Assistant for free text", "group": "Assistant", "default": "none",
     "choices": [{"value": "none", "label": "None (commands only)"}, {"value": "openai", "label": "OpenAI"},
                 {"value": "ollama", "label": "Ollama"}, {"value": "anthropic", "label": "Anthropic"},
                 {"value": "google", "label": "Google"}]},
    {"key": "assistant.base_url", "type": "string", "label": "Address (Ollama: http://host:11434/v1), empty for the provider's", "group": "Assistant", "default": ""},
    {"key": "assistant.key", "type": "string", "label": "API key", "group": "Assistant", "default": "", "secret": True,
     "test": "/api/assistant/test"},
    {"key": "assistant.model", "type": "string", "label": "Model", "group": "Assistant", "default": "",
     "choices_from": "/api/assistant/models"},
]
BY_KEY = {s["key"]: s for s in SCHEMA}


class Invalid(ValueError):
    pass


def validate(key, value):
    s = BY_KEY.get(key)
    if not s:
        raise Invalid(f"unknown setting {key}")
    t = s["type"]
    if t == "bool":
        if not isinstance(value, bool):
            raise Invalid(f"{key}: true or false")
    elif t == "int":
        if not isinstance(value, int) or isinstance(value, bool) or not s["min"] <= value <= s["max"]:
            raise Invalid(f"{key}: a whole number {s['min']}..{s['max']}")
    elif t == "enum":
        allowed = [c["value"] if isinstance(c, dict) else c for c in s["choices"]]
        if value not in allowed:
            raise Invalid(f"{key}: one of {', '.join(allowed)}")
    elif t == "string":
        top = s.get("max_len", 200)
        if not isinstance(value, str) or len(value) > top:
            raise Invalid(f"{key}: text up to {top} characters")
    elif t == "json":
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError as e:
                raise Invalid(f"{key}: not JSON ({e})")
    if key == "name" and not NAME_RE.match(value):
        raise Invalid("name: 1-40 letters, digits, space . _ -")
    if key == "update.window" and not valid_window(value):
        raise Invalid("update.window: HH:MM-HH:MM, two different times, e.g. 03:00-05:00")
    if key == "telegram.token" and value and not TOKEN_RE.match(value):
        raise Invalid("telegram.token: the token BotFather gave, like 123456:ABC...")
    if key == "telegram.chat" and value and not CHAT_RE.match(value):
        raise Invalid("telegram.chat: a numeric id like -1001234567890, or @channelname")
    if key == "alarm.holidays" and not all(re.match(r"^(https?|webcal)://[^\s/]+", u) for u in value.split()):
        raise Invalid("alarm.holidays: https:// or webcal:// addresses with a space between two")
    if key == "assistant.base_url" and value and not re.match(r"^https?://[^\s/]+(/\S*)?$", value):
        raise Invalid("assistant.base_url: an address like http://homesrv:11434/v1")
    if key == "hass.broker" and value and not re.match(r"^[A-Za-z0-9.-]+(:\d{1,5})?$", value):
        raise Invalid("hass.broker: a host name or address, with :port if not 1883")
    if key == "inputs.buttons":
        if not isinstance(value, list) or not all(
                isinstance(b, dict) and isinstance(b.get("pin"), int) and b.get("action") in ACTIONS for b in value):
            raise Invalid("inputs.buttons: a list of {pin, action}, action one of " + ", ".join(ACTIONS))
    if key == "inputs.rotary":
        if not isinstance(value, dict) or (value and not all(isinstance(value.get(k), int) for k in ("a", "b"))):
            raise Invalid("inputs.rotary: {} or {a, b, press?, step?} with pin numbers")
    return value


class Settings:
    def __init__(self, store):
        self.store = store
        store.x("DELETE FROM settings WHERE key LIKE 's:display.%'")  # settings of the e-paper tags, gone; one was a secret

    def get(self, key):
        return self.store.get("s:" + key, BY_KEY[key]["default"])

    def values(self, reveal=False):
        out = {}
        for s in SCHEMA:
            v = self.get(s["key"])
            out[s["key"]] = ("" if not reveal else v) if s.get("secret") else v
        return out

    def update(self, changes: dict) -> list:
        clean = {}
        for k, v in changes.items():
            if BY_KEY.get(k, {}).get("secret") and v == "":
                continue  # "" keeps the stored secret
            clean[k] = validate(k, v)
        for k, v in clean.items():
            self.store.put("s:" + k, v)
        return list(clean)
