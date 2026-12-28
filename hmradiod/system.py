"""Volume through ALSA and privileged actions through the root helper."""
import asyncio
import re

from .settings import OUTPUTS

Runner = None  # tests replace this with a fake: async (argv, stdin) -> (rc, stdout)


async def run(argv: list[str], stdin: bytes | None = None, timeout: float = 30) -> tuple[int, str]:
    if Runner:
        return await Runner(argv, stdin)
    p = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE if stdin else None,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(p.communicate(stdin), timeout)
    except asyncio.TimeoutError:
        p.kill()
        return 124, "timeout"
    return p.returncode, out.decode("utf-8", "replace")


class Volume:
    CONTROL = "HMRadio"

    def __init__(self, settings):
        self.settings = settings

    @property
    def card(self) -> str:
        return OUTPUTS[self.settings.get("audio.output")]

    async def get(self) -> int | None:
        rc, out = await run(["amixer", "-M", "-c", self.card, "sget", self.CONTROL])
        m = re.search(r"\[(\d+)%\]", out) if rc == 0 else None
        if not m:
            return None
        cap = self.settings.get("audio.max_volume")
        return min(100, round(int(m.group(1)) * 100 / cap))

    async def set(self, level: int):
        level = max(0, min(100, int(level)))
        raw = round(level * self.settings.get("audio.max_volume") / 100)
        await run(["amixer", "-M", "-q", "-c", self.card, "sset", self.CONTROL, f"{raw}%"])


class Helper:
    """sudo -n <helper> <verb> [arg]: the only way the daemon changes the system."""
    VERBS = {"reboot", "update", "airplay-stop", "apply-name", "apply-output", "mount-share", "set-auto", "protect", "backup-copy", "apply-leds"}

    def __init__(self, path: str):
        self.path = path

    async def __call__(self, verb: str, arg: str | None = None, stdin: bytes | None = None):
        if verb not in self.VERBS:
            raise ValueError(verb)
        rc, out = await run(["sudo", "-n", self.path, verb, *([arg] if arg is not None else [])], stdin, timeout=600)
        if rc != 0:
            raise RuntimeError(f"{verb}: {out.strip()[-300:]}")
        return out


async def update_status(auto: bool, window: str, state_path) -> dict:
    """What is installed and available, and the last run of hmradio-update.service (update.json)."""
    from . import updates
    rc, installed = await run(["dpkg-query", "-W", "-f=${Version}", "hmradio"])
    rc2, policy = await run(["apt-cache", "policy", "hmradio"])
    m = re.search(r"Candidate:\s*(\S+)", policy) if rc2 == 0 else None
    last = updates.load(state_path)
    return {"installed": installed.strip() if rc == 0 else None,
            "candidate": m.group(1) if m and m.group(1) != "(none)" else None,
            "last_run": last.get("finished") or last.get("started"),
            "running": bool(last.get("running")), "ok": last.get("ok"), "error": last.get("error") or "",
            "auto": auto, "window": window}


SPEAKERS = {"left": ["-s", "1"], "right": ["-s", "2"], "both": []}


async def sound_test(channel: str) -> tuple[int, str]:
    """Each speaker says its side ("Front left", "Front right") through the shared "hmradio" device,
    so it mixes over whatever is playing."""
    return await run(["speaker-test", "-D", "hmradio", "-c", "2", "-t", "wav", "-l", "1", *SPEAKERS[channel]], timeout=20)
