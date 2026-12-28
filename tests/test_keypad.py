import asyncio
import os
import time

from hmradiod.core import Radio
from hmradiod.keypad import EVENT, Keypad
from hmradiod.settings import BY_KEY


class Settings(dict):
    def get(self, key):
        return super().get(key, BY_KEY[key]["default"])


def press(code, value=1):
    return EVENT.pack(0, 0, 1, code, value)


def wait(cond):
    end = time.monotonic() + 8
    while not cond() and time.monotonic() < end:
        time.sleep(0.02)
    assert cond()


def test_keys_to_actions():
    got, st = [], Settings()
    k = Keypad(st, got.append)
    k.feed(b"".join(press(c) + press(c, 0) for c in (165, 164, 163, 114, 115, 113, 46)))
    assert got == ["prev", "toggle", "next", "volume_down", "volume_up", "mute"]  # a letter is nothing
    got.clear()
    k.feed(press(115, 2) + press(163, 2))
    assert got == ["volume_up"]  # held: only the volume repeats
    got.clear()
    st["keypad.prev"], st["keypad.next"] = "preset_1", "none"
    k.feed(press(165) + press(163))
    assert got == ["preset_1"]
    st["keypad.enabled"] = False
    k.feed(press(165))
    assert got == ["preset_1"]


def test_plug_unplug_and_only_usb(tmp_path):
    dev, sysd, got = tmp_path / "dev", tmp_path / "sys", []
    dev.mkdir()

    def plug(name, bus):
        (sysd / name / "device/id").mkdir(parents=True, exist_ok=True)
        (sysd / name / "device/id/bustype").write_text(bus + "\n")
        os.mkfifo(dev / name)
    plug("event0", "001e")  # HDMI
    k = Keypad(Settings(), got.append, dev=dev, sys=sysd)
    k.start()
    try:
        for n in (1, 2):  # plugged in, then again after being pulled out
            plug("event4", "0003")
            wait(lambda: "event4" in k.open.values())
            assert "event0" not in k.open.values()
            fd = os.open(dev / "event4", os.O_WRONLY)
            os.write(fd, press(164))
            wait(lambda: len(got) == n)
            (dev / "event4").unlink()
            os.close(fd)
            wait(lambda: not k.open)
    finally:
        k.stop()
    assert got == ["toggle", "toggle"] and not k.open


def test_mute_and_fast_knob():
    class Store(dict):
        put = dict.__setitem__

    class Volume:
        async def set(self, level):
            await asyncio.sleep(0.001)

    async def run():
        r = Radio(Store(), Settings(), Volume(), None, None)
        r._history = lambda s: None
        await r.set_volume(40)
        await r.control("mute", by="button")
        assert r.vol == 0
        await r.control("mute", by="button")
        assert r.vol == 40
        await r.control("mute", by="button")
        await r.control("volume_up", by="button")
        assert r.vol == 43
        await r.control("mute", by="button")
        await r.set_volume(0)  # by hand: the mute is over
        await r.control("mute", by="button")
        assert r.vol == 20
        await asyncio.gather(*(r.control("volume_up", by="button") for _ in range(5)))
        assert r.vol == 35
    asyncio.run(run())
