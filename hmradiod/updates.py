"""The update window: the radio takes its updates on its own, once a night, inside a time window a
person sets (local time, HH:MM-HH:MM, may cross midnight), as HMC does. The run itself is
hmradio-update.service (its own unit, so restarting hmradiod cannot kill dpkg halfway); its outcome
is update.json, which the update screen, the attention light and the health check read.

A reboot an update asks for (/run/reboot-required) also waits for the window, and for silence."""
import asyncio
import json
import logging
import re
import time
from pathlib import Path

log = logging.getLogger(__name__)

WINDOW_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")
REBOOT_FLAG = Path("/run/reboot-required")
TICK_S = 60


def valid_window(spec: str) -> bool:
    return bool(WINDOW_RE.match(spec)) and spec[:5] != spec[6:]


def _minutes(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:])


def inside(spec: str, now: float | None = None) -> bool:
    """True inside an HH:MM-HH:MM window (local time); a window may cross midnight."""
    if not valid_window(spec):
        return False
    t = time.localtime(now)
    m, a, b = t.tm_hour * 60 + t.tm_min, _minutes(spec[:5]), _minutes(spec[6:])
    return a <= m < b if a < b else (m >= a or m < b)


def window_start(spec: str, now: float) -> float:
    """When the window that contains `now` opened (for a window across midnight, possibly yesterday)."""
    t = time.localtime(now)
    a = _minutes(spec[:5])
    start = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, a // 60, a % 60, 0, 0, 0, -1))
    return start - 86400 if start > now else start


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def due(spec: str, state: dict, now: float) -> bool:
    """Inside the window and not yet started in this window."""
    return inside(spec, now) and (state.get("started") or 0) < window_start(spec, now)


class Window:
    def __init__(self, settings, state_path: Path, start, reboot, playing):
        self.settings, self.path = settings, state_path
        self.start_update, self.reboot, self.playing = start, reboot, playing
        self.task = None

    async def tick(self, now: float | None = None):
        now = now or time.time()
        spec = self.settings.get("update.window")
        st = load(self.path)
        if self.settings.get("update.auto") and due(spec, st, now) and not st.get("running"):
            log.info("update window %s: starting the update", spec)
            await self.start_update()
        elif inside(spec, now) and REBOOT_FLAG.exists() and not st.get("running") and not self.playing():
            log.info("update window %s: rebooting, an update asked for it", spec)
            await self.reboot()

    async def run(self):
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("update window")
            await asyncio.sleep(TICK_S)

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self.run())
