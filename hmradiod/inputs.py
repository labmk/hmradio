"""GPIO buttons and a rotary encoder via libgpiod v2. Active low, internal pull-ups."""
import logging
import threading
import time

log = logging.getLogger("hmradio.inputs")

# quadrature: (previous AB, new AB) -> step; full cycle = 4 steps = one detent
_Q = {(0b00, 0b01): 1, (0b01, 0b11): 1, (0b11, 0b10): 1, (0b10, 0b00): 1,
      (0b00, 0b10): -1, (0b10, 0b11): -1, (0b11, 0b01): -1, (0b01, 0b00): -1}


class Rotary:
    def __init__(self, a=1, b=1):
        self.ab = (a << 1) | b
        self.acc = 0

    def update(self, a: int, b: int) -> int:
        """Feed the new pin levels; returns +1/-1 on each detent, else 0."""
        new = (a << 1) | b
        self.acc += _Q.get((self.ab, new), 0)
        self.ab = new
        if new != 0b11:
            return 0
        # back at rest: one detent if most of a cycle was seen, so one missed edge still counts
        step = 1 if self.acc >= 2 else -1 if self.acc <= -2 else 0
        self.acc = 0
        return step


class Inputs:
    def __init__(self, settings, dispatch):
        self.settings = settings
        self.dispatch = dispatch  # thread-safe callable(action)
        self.stop_flag = threading.Event()
        self.thread = None

    def mapping(self):
        buttons = {b["pin"]: b["action"] for b in self.settings.get("inputs.buttons")}
        rot = self.settings.get("inputs.rotary") or {}
        if rot.get("press") is not None:
            buttons.setdefault(rot["press"], "toggle")
        return buttons, rot

    def start(self):
        if not self.settings.get("inputs.enabled"):
            return
        self.thread = threading.Thread(target=self._run, name="gpio", daemon=True)
        self.thread.start()

    def _run(self):
        try:
            import gpiod
            from datetime import timedelta
            from gpiod.line import Bias, Edge, Value
        except ImportError:
            log.warning("python3-libgpiod is missing; buttons off")
            return
        buttons, rot = self.mapping()
        pins = sorted(set(buttons) | ({rot["a"], rot["b"]} if rot.get("a") is not None else set()))
        if not pins:
            return
        cfg = {tuple(pins): gpiod.LineSettings(edge_detection=Edge.BOTH, bias=Bias.PULL_UP,
                                                debounce_period=timedelta(milliseconds=2))}
        try:
            req = gpiod.request_lines(self.settings.get("inputs.chip"), consumer="hmradio", config=cfg)
        except OSError as e:
            log.warning("gpio: %s", e)
            return
        lvl = lambda p: 1 if req.get_value(p) == Value.ACTIVE else 0  # noqa: E731
        enc = Rotary(lvl(rot["a"]), lvl(rot["b"])) if rot.get("a") is not None else None
        pressed = {}
        with req:
            while not self.stop_flag.is_set():
                if not req.wait_edge_events(timedelta(milliseconds=500)):
                    continue
                for ev in req.read_edge_events():
                    p = ev.line_offset
                    if enc and p in (rot["a"], rot["b"]):
                        step = enc.update(lvl(rot["a"]), lvl(rot["b"]))
                        if step:
                            self.dispatch("volume_up" if step > 0 else "volume_down")
                    elif p in buttons:
                        now = time.monotonic()
                        if ev.event_type == ev.Type.FALLING_EDGE:
                            if now - pressed.get(p, 0) > 0.25:  # debounce a bouncing switch
                                pressed[p] = now
                                self.dispatch(buttons[p])

    def stop(self):
        self.stop_flag.set()
        if self.thread:
            self.thread.join(timeout=2)  # release the lines before a new request takes them
