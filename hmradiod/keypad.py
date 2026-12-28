"""USB keypads and keyboards with media keys, read from evdev.

A key is known by its media code, so any keypad that sends the standard ones works. Only USB
devices are read: the Pi's HDMI ports are input devices too, and a TV remote reaches them (CEC).
"""
import logging
import os
import select
import struct
import threading
from pathlib import Path

log = logging.getLogger("hmradio.keypad")

EVENT = struct.Struct("llHHi")  # struct input_event: time (two longs), type, code, value
EV_KEY = 1
BUS_USB = 3
# linux/input-event-codes.h -> the setting that holds the key's action
KEYS = {165: "keypad.prev", 164: "keypad.play", 163: "keypad.next",
        114: "keypad.volume_down", 115: "keypad.volume_up", 113: "keypad.mute"}


class Keypad:
    def __init__(self, settings, dispatch, dev="/dev/input", sys="/sys/class/input"):
        self.settings = settings
        self.dispatch = dispatch  # thread-safe callable(action)
        self.dev, self.sys = Path(dev), Path(sys)
        self.stop_flag = threading.Event()
        self.thread = None
        self.open = {}  # fd -> event name
        self.refused = set()

    def start(self):
        self.thread = threading.Thread(target=self._run, name="keypad", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_flag.set()
        if self.thread:
            self.thread.join(timeout=3)

    def scan(self):
        """Open USB input devices that appeared since the last look."""
        there = {p.name for p in self.dev.glob("event*")}
        self.refused &= there
        for name in sorted(there - set(self.open.values()) - self.refused):
            try:
                if int((self.sys / name / "device/id/bustype").read_text(), 16) != BUS_USB:
                    self.refused.add(name)
                    continue
                self.open[os.open(self.dev / name, os.O_RDONLY | os.O_NONBLOCK)] = name
                log.info("keypad: reading %s", name)
            except PermissionError as e:  # udev sets the group a moment after the node appears
                log.debug("keypad: %s", e)
            except (OSError, ValueError):
                pass  # gone again, or not ready: the next scan looks again

    def close(self, fd):
        log.info("keypad: %s is gone", self.open.pop(fd))
        os.close(fd)

    def feed(self, data: bytes):
        for _, _, kind, code, value in EVENT.iter_unpack(data[:len(data) - len(data) % EVENT.size]):
            key = KEYS.get(code) if kind == EV_KEY else None
            # 1 is a press, 2 the repeat of a held key: only the volume keeps moving
            if not key or value not in (1, 2) or not self.settings.get("keypad.enabled"):
                continue
            action = self.settings.get(key)
            if action != "none" and (value == 1 or action in ("volume_up", "volume_down")):
                self.dispatch(action)

    def _run(self):
        while not self.stop_flag.is_set():
            self.scan()
            if not self.open:
                self.stop_flag.wait(2)
                continue
            for fd in select.select(list(self.open), [], [], 2)[0]:
                try:
                    data = os.read(fd, EVENT.size * 64)
                except BlockingIOError:
                    continue
                except OSError:  # unplugged
                    data = b""
                if data:
                    self.feed(data)
                else:
                    self.close(fd)
        for fd in list(self.open):
            self.close(fd)
