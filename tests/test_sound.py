"""Speaker choice, the MiniAmp boot overlay and the speaker test."""
import importlib.machinery
import importlib.util
from pathlib import Path

from .test_daemon import env, login  # noqa: F401

HELPER = Path(__file__).resolve().parents[1] / "packaging/root/usr/lib/hmradio/hmradio-helper"


def helper_module():
    loader = importlib.machinery.SourceFileLoader("hmradio_helper", str(HELPER))
    spec = importlib.util.spec_from_loader("hmradio_helper", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


CONFIG = "dtparam=audio=on\ndtoverlay=vc4-kms-v3d\n\n[pi5]\ndtoverlay=nospi10\n\n[all]\nauto_initramfs=1\n"


def test_boot_block_adds_and_removes_the_overlay():
    h = helper_module()
    on = h.boot_block(CONFIG, "miniamp")
    assert on.count("dtoverlay=hifiberry-dac") == 1 and on.startswith(CONFIG.rstrip("\n"))
    # the overlay sits under [all], so a [pi5] section above cannot swallow it
    assert on.index("[all]", on.index(h.BEGIN)) < on.index("dtoverlay=hifiberry-dac")
    assert h.boot_block(on, "miniamp") == on  # once only
    assert h.boot_block(on, "jack") == CONFIG and h.boot_block(CONFIG, "hdmi") == CONFIG
    assert "dtparam=audio=on" in on  # the jack keeps working beside the MiniAmp


def test_output_setting_and_reboot_note(env):  # noqa: F811
    c, _, runner, _ = env
    login(c)
    assert c.put("/api/settings", json={"audio.output": "usb"}).status_code == 400
    orig = runner.__class__.__call__

    async def reply(self, argv, stdin=None):
        if argv[:2] == ["sudo", "-n"] and argv[3] == "apply-output":
            self.calls.append((argv, stdin))
            return 0, "reboot\n"
        return await orig(self, argv, stdin)
    runner.__class__.__call__ = reply
    try:
        r = c.put("/api/settings", json={"audio.output": "miniamp"}).json()
    finally:
        runner.__class__.__call__ = orig
    assert ["apply-output", "miniamp"] in [a[0][3:5] for a in runner.calls if a[0][0] == "sudo"]
    assert any("Reboot" in w for w in r["warnings"]) and r["reboot"] is True
    c.post("/api/volume", json={"level": 40})
    assert any(a[0][:4] == ["amixer", "-M", "-q", "-c"] and a[0][4] == "sndrpihifiberry" for a in runner.calls)


def test_speaker_test(env):  # noqa: F811
    c, _, runner, _ = env
    assert c.post("/api/system/sound-test", json={"channel": "left"}).status_code == 401
    login(c)
    assert c.post("/api/system/sound-test", json={"channel": "rear"}).status_code == 400
    for ch, tail in (("left", ["-s", "1"]), ("right", ["-s", "2"]), ("both", ["-l", "1"])):
        assert c.post("/api/system/sound-test", json={"channel": ch}).json() == {"ok": True, "channel": ch}
        argv = [a[0] for a in runner.calls if a[0][0] == "speaker-test"][-1]
        assert argv[:3] == ["speaker-test", "-D", "hmradio"] and argv[-2:] == tail


def test_stale_mpd_connection_is_retried_once(env):  # noqa: F811
    c, fake, _, app = env
    import asyncio
    from hmradiod.mpdclient import MPD

    async def go():
        m = MPD(app.state.radio.mpd.address)
        await m.raw("status")
        m.writer.close()  # MPD restarted under us
        await m.writer.wait_closed()
        return await m.raw("status")
    assert isinstance(asyncio.run(go()), list)
