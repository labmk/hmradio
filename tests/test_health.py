"""Health checks, the Telegram channel and the read-only root's pure parts."""
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from hmradiod import health, notify, rootfs
from hmradiod.settings import Settings
from hmradiod.store import Store

from .test_daemon import env, login  # noqa: F401  (fixture)

OK_ROOTFS = {"protected": True, "read_only": True, "data": True, "holders": [], "reboot_needed": False,
             "repart_pending": False, "repart_log": ""}


class FakeProbe(health.Probe):
    def __init__(self):
        self.cmd = {("vcgencmd", "get_throttled"): (0, "throttled=0x0\n"),
                    ("timedatectl", "show", "-p", "NTPSynchronized", "--value"): (0, "yes\n")}
        self.files = {"/proc/sys/kernel/random/boot_id": "boot-1", "/proc/uptime": "100000.0 1.0",
                      "/proc/asound/Headphones/id": "Headphones\n",
                      "/var/lib/hmradio/update.json": '{"started": 996000.0, "finished": 996400.0, "ok": true}'}
        self.fs = OK_ROOTFS.copy()
        self.t = 1_000_000.0
        self.disk = {"/": (4e9, 6e9), "/persist": (2e9, 3e9)}
        self.health = {"ok": True}

    def run(self, *argv):
        if argv[:2] == ("systemctl", "is-enabled"):
            return 1, ""
        return self.cmd.get(argv, (0, ""))

    def read(self, path):
        return self.files.get(str(path))

    def glob(self, pattern):
        return [k for k in self.files if k.startswith("/sys/fs/ext4/")]

    def free(self, path):
        return self.disk.get(path)

    def mtime(self, path):
        return None

    def rootfs(self):
        return self.fs

    def daemon(self):
        return self.health

    def now(self):
        return self.t


class FakeChannel:
    def __init__(self):
        self.sent, self.down = [], False

    def send(self, text, silent=False):
        if self.down:
            raise notify.SendFailed("Telegram not reachable (ConnectError)")
        self.sent.append(text)


@pytest.fixture
def settings(tmp_path):
    s = Settings(Store(tmp_path / "db.sqlite"))
    s.update({"name": "Kitchen"})
    return s


def test_quiet_system_has_no_issues(tmp_path, settings):
    st = health.run(tmp_path, settings, FakeProbe(), FakeChannel())
    assert st["issues"] == {} and st["outbox"] == []


def test_issue_is_sent_once_reminded_daily_and_resolved(tmp_path, settings):
    p, ch = FakeProbe(), FakeChannel()
    health.run(tmp_path, settings, p, ch)
    p.cmd[("vcgencmd", "get_throttled")] = (0, "throttled=0x50005\n")
    health.run(tmp_path, settings, p, ch)
    assert ch.sent == ["⚠️ Kitchen: Under-voltage: the power supply is too weak",
                       "⚠️ Kitchen: The CPU slowed down from heat"]
    p.t += 600
    health.run(tmp_path, settings, p, ch)
    assert len(ch.sent) == 2  # nothing new
    p.t += health.REMIND_S
    health.run(tmp_path, settings, p, ch)
    assert ch.sent[2].startswith("⚠️ Kitchen, still: ") and len(ch.sent) == 4
    p.cmd[("vcgencmd", "get_throttled")] = (0, "throttled=0x0\n")
    st = health.run(tmp_path, settings, p, ch)
    assert ch.sent[-1] == "✅ Kitchen: resolved: The CPU slowed down from heat" and st["issues"] == {}


def test_messages_wait_for_the_channel(tmp_path, settings):
    p, ch = FakeProbe(), FakeChannel()
    ch.down = True
    p.files["/sys/fs/ext4/mmcblk0p2/errors_count"] = "3\n"
    st = health.run(tmp_path, settings, p, ch)
    assert len(st["outbox"]) == 1 and "not reachable" in st["send_error"]
    assert health.report(st)["queued"] == 1
    ch.down = False
    st = health.run(tmp_path, settings, p, ch)
    assert ch.sent == ["⚠️ Kitchen: File system errors on mmcblk0p2 (3): the SD card may be failing"]
    assert st["outbox"] == [] and st["send_error"] == ""


def test_notices_started_and_updated(tmp_path, settings, monkeypatch):
    p, ch = FakeProbe(), FakeChannel()
    health.run(tmp_path, settings, p, ch)
    p.files["/proc/sys/kernel/random/boot_id"] = "boot-2"
    monkeypatch.setattr(health, "version", lambda: "9.99.9")
    health.run(tmp_path, settings, p, ch)
    assert ch.sent == ["ℹ️ Kitchen started, version 9.99.9", "ℹ️ Kitchen updated to 9.99.9"]
    settings.update({"telegram.notices": False})
    p.files["/proc/sys/kernel/random/boot_id"] = "boot-3"
    health.run(tmp_path, settings, p, ch)
    assert len(ch.sent) == 2


@pytest.mark.parametrize("change, key", [
    (lambda p: p.fs.update(read_only=False), "rootfs:rw"),
    (lambda p: p.fs.update(data=False, repart_log="rc=2\nhmradio-repart: card too small: needs 13 GiB"), "rootfs:data"),
    (lambda p: p.disk.update({"/persist": (100e6, 3e9)}), "space:/persist"),
    (lambda p: p.files.update({"/sys/class/thermal/thermal_zone0/temp": "83500"}), "temp"),
    (lambda p: p.cmd.update({("systemctl", "list-units", "--failed", "--plain", "--no-legend", "--no-pager"):
                             (0, "mpd.service loaded failed failed Music Player Daemon\n")}), "unit:mpd"),
    (lambda p: setattr(p, "health", None), "daemon"),
    (lambda p: p.files.pop("/proc/asound/Headphones/id"), "sound"),
    (lambda p: p.files.update({"/var/lib/hmradio/update.json": '{"finished": 500000.0, "ok": true}'}), "updates:stale"),
    (lambda p: p.files.update({"/var/lib/hmradio/update.json": '{"finished": 999000.0, "ok": false, "error": "E: x"}'}),
     "updates:failed"),
    (lambda p: p.cmd.update({("dpkg", "--audit"): (0, "The following packages are only half configured\n")}), "updates:dpkg"),
    (lambda p: p.cmd.update({("timedatectl", "show", "-p", "NTPSynchronized", "--value"): (0, "no\n")}), "clock"),
])
def test_each_check_finds_its_issue(tmp_path, settings, change, key):
    p = FakeProbe()
    change(p)
    issues = health.collect(p, settings)
    assert list(issues) == [key], issues
    if key == "rootfs:data":
        assert issues[key].endswith("card too small: needs 13 GiB")


def test_writable_during_an_update_is_not_an_issue(settings):
    p = FakeProbe()
    p.fs.update(read_only=False, holders=["dpkg"])  # fuser answers 0: dpkg is running
    assert health.collect(p, settings) == {}
    p.cmd[("fuser", "/var/lib/dpkg/lock-frontend")] = (1, "")
    assert list(health.collect(p, settings)) == ["rootfs:rw"]


def test_writable_until_the_settle_or_reboot_is_not_an_issue(settings):
    p = FakeProbe()
    p.fs.update(read_only=False, reboot_needed=True)
    assert health.collect(p, settings) == {}


def test_a_broken_check_is_reported_not_raised(settings, monkeypatch):
    p = FakeProbe()
    monkeypatch.setattr(p, "free", lambda path: 1 / 0)
    assert list(health.collect(p, settings)) == ["check:check_space"]


def test_telegram_send_never_leaks_the_token(monkeypatch):
    token = "123456:" + "A" * 35

    def boom(url, **kw):
        raise httpx.ConnectError(f"cannot reach {url}")
    monkeypatch.setattr(httpx, "post", boom)
    with pytest.raises(notify.SendFailed) as e:
        notify.Telegram(token, "-100123").send("x")
    assert token not in str(e.value) and e.value.__cause__ is None and e.value.__suppress_context__

    def refused(url, **kw):
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
    monkeypatch.setattr(httpx, "post", refused)
    with pytest.raises(notify.SendFailed, match="401 Unauthorized"):
        notify.Telegram(token, "-100123").send("x")


def test_report_routes_and_settings(env, monkeypatch):  # noqa: F811
    c, *_ = env
    assert c.get("/api/system/health").status_code == 401
    login(c)
    assert c.put("/api/settings", json={"telegram.token": "nope"}).status_code == 400
    assert c.put("/api/settings", json={"telegram.chat": "x"}).status_code == 400
    assert c.post("/api/system/notify/test").status_code == 400
    token = "123456:" + "B" * 35
    assert c.put("/api/settings", json={"telegram.token": token, "telegram.chat": "@hmradio_test"}).status_code == 200
    assert c.get("/api/settings").json()["values"]["telegram.token"] == ""
    sent = []
    monkeypatch.setattr(httpx, "post", lambda url, **kw: sent.append((url, kw["json"])) or httpx.Response(200, json={"ok": True}))
    assert c.post("/api/system/notify/test").json() == {"ok": True}
    assert sent[0][0].endswith(f"/bot{token}/sendMessage") and sent[0][1]["chat_id"] == "@hmradio_test"
    monkeypatch.setattr(health, "Probe", FakeProbe)
    r = c.post("/api/system/health/check").json()
    assert r["issues"] == [] and r["channel"] is True and "rootfs" in r
    assert c.get("/api/system/health").json()["checked_at"] == r["checked_at"]
    assert c.post("/api/system/protect", json={"on": "yes"}).status_code == 400
    assert c.post("/api/system/protect", json={"on": True}).json()["ok"]  # helper is /bin/true here


# ---------- read-only root ----------

FSTAB = """proc            /proc           proc    defaults          0       0
PARTUUID=abcd-01  /boot/firmware  vfat    defaults          0       2
PARTUUID=abcd-02  /               ext4    defaults,noatime  0       1
# a comment / with ro words
"""


def test_fstab_protect_round_trip():
    on = rootfs.fstab_protect(FSTAB, True)
    assert rootfs.fstab_protected(on)
    assert "defaults,noatime,ro" in on and "defaults,ro" in on and "proc\tdefaults" not in on
    assert "LABEL=hmdata /persist" in on and "tmpfs /var/tmp" in on
    assert rootfs.fstab_protect(on, True) == on  # idempotent: no doubled ro, no second data line
    off = rootfs.fstab_protect(on, False)
    assert not rootfs.fstab_protected(off) and ",ro" not in off and off.count("LABEL=hmdata") == 1
    assert "# a comment / with ro words" in off


def test_seed_copies_once_and_keeps_owners(tmp_path):
    root, persist = tmp_path / "root", tmp_path / "persist"
    (root / "var/lib/mpd").mkdir(parents=True)
    (root / "var/lib/mpd/state").write_text("one")
    (root / "var/lib/mpd/link").symlink_to("state")
    (root / "etc").mkdir()
    (root / "etc/fake-hwclock.data").write_text("2026-12-19")
    dst = rootfs.seed(persist, "/var/lib/mpd", root)
    assert (dst / "state").read_text() == "one" and (dst / "link").is_symlink()
    (root / "var/lib/mpd/state").write_text("two")
    assert (rootfs.seed(persist, "/var/lib/mpd", root) / "state").read_text() == "one"  # never re-copied
    assert rootfs.seed(persist, "/etc/fake-hwclock.data", root).read_text() == "2026-12-19"
    assert rootfs.seed(persist, "/var/lib/alsa", root) is None  # no mount point yet
    rootfs.prepare_mountpoints(["/var/lib/alsa", "/var/lib/systemd/random-seed"], root)
    assert (root / "var/lib/alsa").is_dir() and (root / "var/lib/systemd/random-seed").is_file()


def test_every_persist_path_is_absolute_and_unique():
    assert len(set(rootfs.PERSIST)) == len(rootfs.PERSIST) and all(p.startswith("/") for p in rootfs.PERSIST)
    assert rootfs.FILES <= set(rootfs.PERSIST)
    assert "/var/lib/hmradio" in rootfs.PERSIST and "/var/lib/apt" in rootfs.PERSIST


REPART = Path(__file__).parent.parent / "packaging/root/usr/lib/hmradio/hmradio-repart"
TOOLS = ("sfdisk", "mkfs.ext4", "e2fsck", "resize2fs", "debugfs", "blkid")


def _sh(*a, **kw):
    return subprocess.run(a, capture_output=True, text=True, **kw)


@pytest.mark.skipif(not all(shutil.which(t) for t in TOOLS), reason="needs fdisk and e2fsprogs")
def test_repart_shrinks_root_keeps_its_files_and_makes_the_data_partition(tmp_path):
    G = 1 << 30
    card, p2, p3 = tmp_path / "card.img", tmp_path / "p2.img", tmp_path / "p3.img"
    with open(card, "wb") as f:
        f.truncate(16 * G)
    _sh("sfdisk", "-q", str(card), input="label: dos\n8192,1048576,c\n1056768,,83\n", check=True)
    with open(p2, "wb") as f:
        f.truncate(16 * G - 1056768 * 512)
    _sh("mkfs.ext4", "-q", "-F", "-L", "rootfs", str(p2), check=True)
    (tmp_path / "marker").write_text("keep")
    _sh("debugfs", "-w", "-R", f"write {tmp_path / 'marker'} marker", str(p2), check=True)
    with open(p3, "wb") as f:
        f.truncate(G)
    env = {"PATH": "/usr/sbin:/sbin:/usr/bin:/bin", "HMRADIO_DATADEV": str(p3)}
    r = _sh("sh", str(REPART), str(card), "2", str(p2), env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    parts = [ln for ln in _sh("sfdisk", "-d", str(card)).stdout.splitlines() if "start=" in ln]
    assert "start=     1056768, size=    10485760" in parts[1]  # root: 5 GiB, same start
    assert "start=    24125440" in parts[2]  # 6 GiB kept for a second slot
    assert _sh("blkid", "-p", "-o", "value", "-s", "LABEL", str(p3)).stdout.strip() == "hmdata"
    assert _sh("e2fsck", "-fn", str(p2)).returncode == 0
    assert _sh("debugfs", "-R", "cat marker", str(p2)).stdout == "keep"
    r = _sh("sh", str(REPART), str(card), "2", str(p2), env=env)
    assert r.returncode == 0 and "already done" in r.stdout
    with open(p3, "wb") as f:  # a power cut before mkfs: the partition exists, no file system yet
        f.truncate(0)
        f.truncate(G)
    assert _sh("sh", str(REPART), str(card), "2", str(p2), env=env).returncode == 0
    assert _sh("blkid", "-p", "-o", "value", "-s", "LABEL", str(p3)).stdout.strip() == "hmdata"


@pytest.mark.skipif(not shutil.which("sfdisk"), reason="needs fdisk")
def test_repart_refuses_a_small_card_without_change(tmp_path):
    card = tmp_path / "card.img"
    with open(card, "wb") as f:
        f.truncate(8 << 30)
    _sh("sfdisk", "-q", str(card), input="label: dos\n8192,1048576,c\n1056768,,83\n", check=True)
    before = _sh("sfdisk", "-d", str(card)).stdout
    r = _sh("sh", str(REPART), str(card), "2", str(tmp_path / "none"), env={"PATH": "/usr/sbin:/sbin:/usr/bin:/bin"})
    assert r.returncode == 2 and "card too small" in r.stdout
    assert _sh("sfdisk", "-d", str(card)).stdout == before
