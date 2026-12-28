"""Regular health checks. Each check returns the issues present now as {key: text}; a new issue, a
resolved one and a daily reminder go to the Telegram channel, with notices (started, updated).

Runs every ten minutes from hmradio-check.timer (`python3 -m hmradiod.health`) and on demand from
the daemon. Results are kept in <state>/health.json for the web UI.
"""
import fcntl
import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import rootfs, version
from .settings import OUTPUTS
from .notify import SendFailed, Telegram

REMIND_S = 24 * 3600
OUTBOX_MAX = 50
PLAYERS = ("mpd", "shairport-sync", "hmradio-spotify", "hmradio-nqptp", "hmradiod")


class Probe:
    """Everything a check reads from the system. Tests replace it."""

    def run(self, *argv) -> tuple[int, str]:
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=30)
            return r.returncode, r.stdout
        except (OSError, subprocess.TimeoutExpired):
            return 127, ""

    def read(self, path) -> str | None:
        try:
            return Path(path).read_text()
        except OSError:
            return None

    def glob(self, pattern) -> list[str]:
        return [str(p) for p in Path("/").glob(pattern.lstrip("/"))]

    def free(self, path) -> tuple[int, int] | None:
        try:
            s = os.statvfs(path)
            return s.f_bavail * s.f_frsize, s.f_blocks * s.f_frsize
        except OSError:
            return None

    def mtime(self, path) -> float | None:
        try:
            return os.stat(path).st_mtime
        except OSError:
            return None

    def rootfs(self) -> dict:
        return rootfs.status()

    def daemon(self) -> dict | None:
        import httpx
        try:
            r = httpx.get("http://127.0.0.1/api/health", timeout=10)
            return r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None

    def now(self) -> float:
        return time.time()

    def uptime(self) -> float:
        t = self.read("/proc/uptime")
        return float(t.split()[0]) if t else 0.0


def check_rootfs(p: Probe, s) -> dict:
    st, out = p.rootfs(), {}
    if not st["data"] and not st["repart_pending"]:
        why = st["repart_log"].splitlines()[-1] if st["repart_log"] else "it was never made"
        out["rootfs:data"] = f"No data partition, so the system stays writable: {why}"
    if st["protected"] and st["data"] and not st["read_only"] and not st["reboot_needed"]:
        if not st["holders"]:
            out["rootfs:rw"] = "The system partition is writable while nothing is updating"
        elif "dpkg" in st["holders"] and p.run("fuser", "/var/lib/dpkg/lock-frontend")[0] == 1:  # 1: nobody holds it
            out["rootfs:rw"] = "The system partition was left writable after an update"
    return out


def check_space(p: Probe, s) -> dict:
    out = {}
    for path, label in (("/", "system partition"), (str(rootfs.PERSIST_MNT), "data partition")):
        f = p.free(path)
        if f and f[1] and (f[0] < 200e6 or f[0] / f[1] < 0.10):
            out[f"space:{path}"] = f"The {label} is nearly full: {f[0] / 1e6:.0f} MB free"
    return out


def check_fs_errors(p: Probe, s) -> dict:
    out = {}
    for f in p.glob("/sys/fs/ext4/*/errors_count"):
        n = (p.read(f) or "0").strip()
        if n.isdigit() and int(n) > 0:
            dev = f.split("/")[-2]
            out[f"fs:{dev}"] = f"File system errors on {dev} ({n}): the SD card may be failing"
    return out


def check_power(p: Probe, s) -> dict:
    rc, txt = p.run("vcgencmd", "get_throttled")
    m = re.search(r"0x([0-9a-fA-F]+)", txt) if rc == 0 else None
    if not m:
        return {}
    v, out = int(m.group(1), 16), {}
    if v & 0x1 or v & 0x10000:
        out["power:volt"] = "Under-voltage: the power supply is too weak" + ("" if v & 0x1 else " (earlier since boot)")
    if v & 0xC or v & 0xC0000:
        out["power:heat"] = "The CPU slowed down from heat"
    return out


def check_temp(p: Probe, s) -> dict:
    t = (p.read("/sys/class/thermal/thermal_zone0/temp") or "").strip()
    if t.lstrip("-").isdigit() and int(t) >= 80000:
        return {"temp": f"CPU at {int(t) / 1000:.0f} °C"}
    return {}


def check_units(p: Probe, s) -> dict:
    out = {}
    rc, txt = p.run("systemctl", "list-units", "--failed", "--plain", "--no-legend", "--no-pager")
    for line in txt.splitlines():
        if line.split():
            unit = line.split()[0]
            out[f"unit:{unit.removesuffix('.service')}"] = f"{unit} failed"
    for u in PLAYERS:
        if f"unit:{u}" in out:
            continue
        if p.run("systemctl", "is-enabled", "--quiet", u)[0] == 0 and p.run("systemctl", "is-active", "--quiet", u)[0] != 0:
            out[f"unit:{u}"] = f"{u} is not running"
    return out


def check_daemon(p: Probe, s) -> dict:
    if p.daemon() is None:
        return {"daemon": "The radio's web service does not answer"}
    return {}


def check_updates(p: Probe, s) -> dict:
    out = {}
    try:
        last = json.loads(p.read("/var/lib/hmradio/update.json") or "{}")
    except ValueError:
        last = {}
    if s.get("update.auto") and p.uptime() > 86400:
        at = last.get("finished") or last.get("started")
        if at is None or p.now() - at > 3 * 86400:
            days = "never" if at is None else f"{(p.now() - at) / 86400:.0f} days ago"
            out["updates:stale"] = (f"Automatic updates have not run (last: {days}); "
                                    f"check the update window ({s.get('update.window')}) under Settings")
    if last.get("ok") is False:
        out["updates:failed"] = f"The last update failed: {last.get('error') or 'no detail'}. Try Update now"[:300]
    rc, txt = p.run("dpkg", "--audit")
    if txt.strip():
        out["updates:dpkg"] = "Some packages are half-installed: run Update now"
    return out


def check_clock(p: Probe, s) -> dict:
    if p.uptime() < 900:
        return {}
    rc, txt = p.run("timedatectl", "show", "-p", "NTPSynchronized", "--value")
    return {"clock": "The clock is not synchronised"} if rc == 0 and txt.strip() != "yes" else {}


def check_sound(p: Probe, s) -> dict:
    """The chosen speakers' card must exist: after a speaker change it appears only with a reboot,
    and until then nothing plays."""
    card = OUTPUTS.get(s.get("audio.output"))
    if card and p.read(f"/proc/asound/{card}/id") is None:
        return {"sound": f"No sound: the {card} card is missing; reboot, or check the speaker setting"}
    return {}


CHECKS = [check_sound, check_rootfs, check_space, check_fs_errors, check_power, check_temp, check_units,
          check_daemon, check_updates, check_clock]


TITLES = {"rootfs": "System partition", "space": "Storage", "fs": "SD card", "power": "Power", "temp": "Heat",
          "unit": "Service", "daemon": "Web service", "updates": "Updates",
          "clock": "Clock", "sound": "Sound", "check": "Health check"}


def title(key: str) -> str:
    """A short heading for an issue key ("space:/" is "Storage")."""
    return TITLES.get(key.split(":", 1)[0], "Issue")


def collect(p: Probe, settings, in_daemon=False) -> dict:
    """All issues now. The daemon itself does not ask over HTTP whether it answers."""
    issues = {}
    for check in CHECKS:
        if check is check_daemon and in_daemon:
            continue
        try:
            issues.update(check(p, settings))
        except Exception as e:  # a broken check is itself an issue, never a crash
            issues[f"check:{check.__name__}"] = f"{check.__name__} could not run ({type(e).__name__})"
    return issues


def load(state_dir: Path) -> dict:
    try:
        return json.loads((state_dir / "health.json").read_text())
    except (OSError, ValueError):
        return {"issues": {}, "outbox": []}


def run(state_dir: Path, settings, probe: Probe | None = None, channel=None, in_daemon=False) -> dict:
    """Check, record, queue messages for what changed, send what is queued. Returns the record."""
    p = probe or Probe()
    channel = channel if channel is not None else Telegram.from_settings(settings)
    state_dir.mkdir(parents=True, exist_ok=True)
    with open(state_dir / "health.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        st = load(state_dir)
        now, name = p.now(), settings.get("name")
        msgs = []
        old, cur = st.get("issues", {}), collect(p, settings, in_daemon)
        issues = {}
        for k, text in cur.items():
            prev = old.get(k)
            if not prev:
                issues[k] = {"text": text, "since": now, "sent": now}
                msgs.append({"text": f"⚠️ {name}: {text}", "silent": False})
            else:
                issues[k] = {"text": text, "since": prev["since"], "sent": prev["sent"]}
                if now - prev["sent"] >= REMIND_S:
                    issues[k]["sent"] = now
                    msgs.append({"text": f"⚠️ {name}, still: {text}", "silent": True})
        for k, prev in old.items():
            if k not in cur:
                msgs.append({"text": f"✅ {name}: resolved: {prev['text']}", "silent": True})
        notices = settings.get("telegram.notices")
        boot = (p.read("/proc/sys/kernel/random/boot_id") or "").strip()
        ver = version()
        if boot and st.get("boot") and boot != st["boot"] and notices:
            msgs.append({"text": f"ℹ️ {name} started, version {ver}", "silent": True})
        if st.get("version") and ver != st["version"] and notices:
            msgs.append({"text": f"ℹ️ {name} updated to {ver}", "silent": True})
        outbox = (st.get("outbox", []) + msgs)[-OUTBOX_MAX:] if channel else []
        error = ""
        while outbox:
            try:
                channel.send(outbox[0]["text"], outbox[0]["silent"])
            except SendFailed as e:
                error = str(e)
                break
            outbox.pop(0)
        st = {"checked_at": now, "issues": issues, "outbox": outbox, "boot": boot or st.get("boot"),
              "version": ver, "send_error": error}
        tmp = state_dir / "health.json.new"
        tmp.write_text(json.dumps(st))
        tmp.replace(state_dir / "health.json")
    return st


def report(st: dict) -> dict:
    """What the web UI shows."""
    return {"checked_at": st.get("checked_at"),
            "issues": [{"key": k, "text": v["text"], "since": v["since"]}
                       for k, v in sorted(st.get("issues", {}).items(), key=lambda kv: kv[1]["since"])],
            "queued": len(st.get("outbox", [])), "send_error": st.get("send_error", "")}


def main():
    from .config import Paths
    from .settings import Settings
    from .store import Store
    paths = Paths.from_env()
    st = run(paths.state, Settings(Store(paths.state / "hmradio.db")))
    print(json.dumps(report(st)))


if __name__ == "__main__":
    main()
