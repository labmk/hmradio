"""Read-only root: the system partitions stay read-only, every changing file lives on the data partition.

Layout on the card: boot, root (shrunk once to ROOT_GIB), free space kept for a second boot+root
slot (A/B updates later), then the data partition labelled `hmdata`, mounted on /persist.
Each path in PERSIST is copied to /persist/root<path> once and bind-mounted over the original at
boot. The root is writable only inside a window: `open NAME` remounts / and /boot/firmware
read-write, `close NAME` drops that holder and remounts read-only when no holder is left.
apt opens the window around dpkg; the helper opens it around its writes to /etc.

Pure functions here are tested; the CLI (hmradio-rootfs) and the helper call them as root.
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

DATA_LABEL = "hmdata"
PERSIST_MNT = Path("/persist")
SYSTEM_MOUNTS = ("/", "/boot/firmware")
HOLDERS = Path("/run/hmradio/rw")
REPART_FLAG = Path("/etc/hmradio/repart")
REPART_LOG = Path("/etc/hmradio/repart.log")

# What changes while the radio runs. A directory is copied whole on first use; a file is bound alone.
PERSIST = [
    "/var/log",
    "/var/lib/hmradio",
    "/var/lib/mpd",
    "/var/lib/alsa",
    "/var/lib/apt",
    "/var/cache/apt",
    "/var/lib/unattended-upgrades",
    "/var/lib/cloud",
    "/var/lib/NetworkManager",
    "/etc/NetworkManager/system-connections",
    "/var/lib/systemd/timers",
    "/var/lib/systemd/timesync",
    "/var/lib/systemd/random-seed",
    "/var/lib/logrotate",
    "/var/lib/sudo",
    "/var/backups",
    "/etc/fake-hwclock.data",
    "/home",
    "/root",
]
# Kept as plain files (not directories) when they do not exist yet.
FILES = {"/var/lib/systemd/random-seed", "/etc/fake-hwclock.data"}

FSTAB_EXTRA = [
    f"LABEL={DATA_LABEL} {PERSIST_MNT} ext4 defaults,noatime,nofail,x-systemd.device-timeout=10s 0 2",
    "tmpfs /var/tmp tmpfs nosuid,nodev,mode=1777,size=64M 0 0",
]


def fstab_protect(text: str, on: bool) -> str:
    """Set or clear `ro` on the system mounts; add the data and /var/tmp lines when missing."""
    out, seen = [], set()
    for line in text.splitlines():
        f = line.split()
        if line.lstrip().startswith("#") or len(f) < 4:
            out.append(line)
            continue
        seen.add(f[1])
        if f[1] in SYSTEM_MOUNTS:
            opts = [o for o in f[3].split(",") if o not in ("ro", "rw")]
            if on:
                opts.append("ro")
            f[3] = ",".join(opts) or "defaults"
            line = "\t".join(f)
        out.append(line)
    for extra in FSTAB_EXTRA:
        if extra.split()[1] not in seen:
            out.append(extra)
    return "\n".join(out) + "\n"


def fstab_protected(text: str) -> bool:
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 4 and not line.lstrip().startswith("#") and f[1] == "/":
            return "ro" in f[3].split(",")
    return False


def target(persist: Path, path: str) -> Path:
    return persist / "root" / path.lstrip("/")


def seed(persist: Path, path: str, root: Path = Path("/")) -> Path | None:
    """Copy `path` to the data partition the first time; return the copy, or None when it cannot be bound."""
    src, dst = root / path.lstrip("/"), target(persist, path)
    if not src.exists() and not src.is_symlink():
        return None  # no mount point on the read-only root; `prepare` makes it while writable
    if dst.exists():
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".seed")
    if tmp.exists() or tmp.is_symlink():
        shutil.rmtree(tmp) if tmp.is_dir() and not tmp.is_symlink() else tmp.unlink()
    if src.is_dir():
        shutil.copytree(src, tmp, symlinks=True)
        shutil.copystat(src, tmp)
        st = src.stat()
        os.chown(tmp, st.st_uid, st.st_gid)
        for d, dirs, files in os.walk(src):
            for n in dirs + files:
                s = Path(d) / n
                st = s.lstat()
                os.lchown(tmp / s.relative_to(src), st.st_uid, st.st_gid)
    else:
        shutil.copy2(src, tmp, follow_symlinks=False)
        st = src.lstat()
        os.lchown(tmp, st.st_uid, st.st_gid)
    tmp.rename(dst)  # a power cut before here leaves only a .seed, retried next boot
    return dst


def prepare_mountpoints(paths=PERSIST, root: Path = Path("/")):
    """While the root is writable, make every mount point the binds need."""
    for p in paths:
        q = root / p.lstrip("/")
        if q.exists() or q.is_symlink():
            continue
        q.parent.mkdir(parents=True, exist_ok=True)
        q.touch() if p in FILES else q.mkdir()


# ---------- the system side (root, on the radio) ----------

def sh(*argv, check=True):
    return subprocess.run(argv, check=check, capture_output=True, text=True, timeout=120)


def mounted(path: str) -> dict | None:
    r = sh("findmnt", "-J", "-o", "TARGET,SOURCE,OPTIONS", "--mountpoint", path, check=False)
    if r.returncode != 0:
        return None
    fs = json.loads(r.stdout)["filesystems"]
    return fs[-1] if fs else None


def is_ro(path: str) -> bool:
    m = mounted(path)
    return bool(m) and "ro" in m["options"].split(",")


def remount(mode: str) -> list[str]:
    """Remount the system mounts that are not `mode` yet; return the ones that refused."""
    failed = []
    for m in SYSTEM_MOUNTS:
        if mounted(m) and is_ro(m) != (mode == "ro") and \
                sh("mount", "-o", f"remount,{mode}", m, check=False).returncode != 0:
            failed.append(m)
    return failed


def protected() -> bool:
    try:
        return fstab_protected(Path("/etc/fstab").read_text())
    except OSError:
        return False


def holders() -> list[str]:
    return sorted(p.name for p in HOLDERS.glob("*")) if HOLDERS.is_dir() else []


def open_window(name: str):
    HOLDERS.mkdir(parents=True, exist_ok=True)
    (HOLDERS / name).write_text(str(time.time()))
    failed = remount("rw")
    if failed:
        raise RuntimeError("cannot make writable: " + " ".join(failed))


def close_window(name: str) -> str:
    (HOLDERS / name).unlink(missing_ok=True)
    if holders() or not protected():
        return "writable"
    if remount("ro"):
        # apt still holds the dpkg lock files open while its Post-Invoke hook runs: retry once it has
        # exited. A program replaced by the update and still running can keep the root busy for good;
        # the 04:30 reboot is the fallback for that.
        Path("/run/hmradio").mkdir(parents=True, exist_ok=True)
        Path("/run/hmradio/reboot-needed").touch()
        for delay in ("20s", "2min", "10min"):
            sh("systemd-run", f"--unit=hmradio-settle-{delay}", f"--on-active={delay}",
               "/usr/sbin/hmradio-rootfs", "settle", check=False)
        sh("systemd-run", "--unit=hmradio-reboot", "--on-calendar=*-*-* 04:30", "systemctl", "reboot", check=False)
        return "read-only once apt has finished, at the latest after the 04:30 reboot"
    return "read-only"


def settle() -> str:
    """Retry the read-only remount after a window closed while the root was busy."""
    if holders() or not protected():
        return "writable"
    if not is_ro("/") and remount("ro"):
        return "still busy"
    Path("/run/hmradio/reboot-needed").unlink(missing_ok=True)
    sh("systemctl", "stop", "hmradio-reboot.timer", check=False)
    return "read-only"


class window:
    """with window("helper"): ... writes to / ... (a no-op when the root is not protected)."""

    def __init__(self, name):
        self.name = name

    def __enter__(self):
        open_window(self.name)

    def __exit__(self, *exc):
        close_window(self.name)


def set_protect(on: bool) -> str:
    with window("protect"):
        fstab = Path("/etc/fstab")
        new = fstab_protect(fstab.read_text(), on)
        tmp = fstab.with_name("fstab.new")
        tmp.write_text(new)
        tmp.replace(fstab)
        prepare_mountpoints()
    return close_window("protect")


def boot() -> str:
    """Early boot: bind the persistent paths. Without the data partition the root stays writable."""
    if not mounted(str(PERSIST_MNT)):
        if protected():
            remount("rw")
        return "no data partition: root left writable"
    for p in PERSIST:
        dst = seed(PERSIST_MNT, p)
        if dst is not None and not mounted(p):
            sh("mount", "--bind", str(dst), p)
    return "bound"


def status() -> dict:
    data = mounted(str(PERSIST_MNT))
    log = REPART_LOG.read_text().strip() if REPART_LOG.exists() else ""
    return {
        "protected": protected(),
        "read_only": is_ro("/"),
        "data": bool(data),
        "holders": holders(),
        "reboot_needed": Path("/run/hmradio/reboot-needed").exists(),
        "repart_pending": REPART_FLAG.exists(),
        "repart_log": log[-300:],
    }
