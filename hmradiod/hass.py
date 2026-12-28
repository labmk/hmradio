"""Home Assistant through MQTT discovery: the radio announces itself as one device with the
entities a media player needs, and takes commands on their topics. Nothing of Home Assistant runs
in the radio; any MQTT broker and any Home Assistant with the MQTT integration will do.

Home Assistant's MQTT integration has no media_player platform, so the device carries the
pieces (state, title, artist, source, cover, volume, transport buttons, station select, alarm)
and a `universal` media player in Home Assistant's own configuration joins them into one
(docs/operations.md › Home Assistant).

The MQTT client is a minimal 3.1.1 one (QoS 0, retain, last will, keepalive): enough for this,
without another package on the radio.
"""
import asyncio
import json
import logging
import re
import socket
import struct
import time

log = logging.getLogger("hmradio.hass")

PREFIX = "homeassistant"
KEEPALIVE = 60
RETRY_S = 30


# ---------------- MQTT 3.1.1, the parts used here ----------------
def _str(s: str) -> bytes:
    b = s.encode()
    return struct.pack("!H", len(b)) + b


def _len(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def packet(kind: int, body: bytes, flags: int = 0) -> bytes:
    return bytes([(kind << 4) | flags]) + _len(len(body)) + body


def connect_packet(client_id, user="", password="", will=None, keepalive=KEEPALIVE) -> bytes:
    flags = 0x02  # clean session
    payload = _str(client_id)
    if will:
        flags |= 0x04 | 0x20  # will flag, will retain, QoS 0
        payload += _str(will[0]) + _str(will[1])
    if user:
        flags |= 0x80
        payload += _str(user)
        if password:
            flags |= 0x40
            payload += _str(password)
    return packet(1, _str("MQTT") + bytes([4, flags]) + struct.pack("!H", keepalive) + payload)


def publish_packet(topic: str, payload: str, retain=False) -> bytes:
    return packet(3, _str(topic) + payload.encode(), 0x01 if retain else 0)


def subscribe_packet(mid: int, topics: list[str]) -> bytes:
    return packet(8, struct.pack("!H", mid) + b"".join(_str(t) + b"\x00" for t in topics), 0x02)


async def read_packet(reader) -> tuple[int, int, bytes]:
    head = (await reader.readexactly(1))[0]
    n, mult = 0, 1
    while True:
        b = (await reader.readexactly(1))[0]
        n += (b & 0x7F) * mult
        if not b & 0x80:
            break
        mult *= 128
        if mult > 128 ** 3:
            raise ValueError("bad MQTT length")
    return head >> 4, head & 0x0F, await reader.readexactly(n) if n else b""


def parse_publish(flags: int, body: bytes) -> tuple[str, str]:
    tl = struct.unpack("!H", body[:2])[0]
    topic = body[2:2 + tl].decode("utf-8", "replace")
    rest = body[2 + tl:]
    if (flags >> 1) & 0x03:  # QoS 1/2 carry a packet id; we subscribe at 0, a broker may still send it
        rest = rest[2:]
    return topic, rest.decode("utf-8", "replace")


CONNACK_ERRORS = {1: "protocol refused", 2: "client id refused", 3: "broker unavailable",
                  4: "wrong user or password", 5: "not authorised"}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "hmradio"


def split_broker(spec: str) -> tuple[str, int]:
    spec = (spec or "").strip()
    host, _, port = spec.rpartition(":") if ":" in spec else (spec, "", "")
    return host, int(port) if port.isdigit() else 1883


# ---------------- the device ----------------
class Hass:
    def __init__(self, settings, store, radio, actions, alarm, version: str, base_url: str | None = None):
        self.settings, self.store, self.radio, self.actions, self.alarm = settings, store, radio, actions, alarm
        self.version = version
        self.base_url = base_url
        self.writer = None
        self.task = None
        self.last_error = ""
        self.connected = False
        self._sent = {}  # topic -> payload last published, so an unchanged state is not resent
        self._restart = False
        radio.on_change.append(lambda s: self.publish_state())
        alarm.on_change.append(lambda a: self.publish_state())

    # topics
    @property
    def node(self) -> str:
        return slug(self.settings.get("name"))

    @property
    def base(self) -> str:
        return f"hmradio/{self.node}"

    def url(self) -> str:
        return (self.base_url or f"http://{socket.gethostname()}.local").rstrip("/")

    def device(self) -> dict:
        return {"identifiers": [f"hmradio_{self.node}"], "name": self.settings.get("name"), "manufacturer": "HM",
                "model": "HMRadio", "sw_version": self.version, "configuration_url": self.url() + "/"}

    def discovery(self) -> list[tuple[str, dict]]:
        """(topic, config) for every entity; the station select carries the current station names."""
        b, n = self.base, self.node
        common = {"device": self.device(), "availability_topic": f"{b}/status"}

        def ent(kind, key, name, **extra):
            return (f"{PREFIX}/{kind}/{n}/{key}/config",
                    {**common, "name": name, "unique_id": f"hmradio_{n}_{key}", "object_id": f"{n}_{key}", **extra})
        st = f"{b}/state"
        names = [s["name"] for s in self.store.stations()] or ["(no stations)"]
        return [
            ent("sensor", "state", "State", state_topic=st, value_template="{{ value_json.state }}", icon="mdi:radio"),
            ent("sensor", "title", "Title", state_topic=st, value_template="{{ value_json.title }}", icon="mdi:music"),
            ent("sensor", "artist", "Artist", state_topic=st, value_template="{{ value_json.artist }}", icon="mdi:account-music"),
            ent("sensor", "source", "Source", state_topic=st, value_template="{{ value_json.source }}", icon="mdi:import"),
            ent("image", "cover", "Cover", url_topic=f"{b}/art"),
            ent("number", "volume", "Volume", state_topic=st, value_template="{{ value_json.volume }}",
                command_topic=f"{b}/volume/set", min=0, max=100, step=1, mode="slider", icon="mdi:volume-high"),
            ent("sensor", "volume_level", "Volume level", state_topic=st, value_template="{{ value_json.volume / 100 }}",
                entity_category="diagnostic", icon="mdi:volume-high"),
            ent("button", "play_pause", "Play/pause", command_topic=f"{b}/cmd", payload_press="toggle", icon="mdi:play-pause"),
            ent("button", "next", "Next", command_topic=f"{b}/cmd", payload_press="next", icon="mdi:skip-next"),
            ent("button", "previous", "Previous", command_topic=f"{b}/cmd", payload_press="prev", icon="mdi:skip-previous"),
            ent("button", "stop", "Stop", command_topic=f"{b}/cmd", payload_press="stop", icon="mdi:stop"),
            ent("select", "station", "Station", state_topic=st, value_template="{{ value_json.station }}",
                command_topic=f"{b}/station/set", options=names, icon="mdi:radio-tower"),
            ent("switch", "alarm", "Alarm", state_topic=st, value_template="{{ value_json.alarm }}",
                command_topic=f"{b}/alarm/set", payload_on="ON", payload_off="OFF", icon="mdi:alarm"),
            ent("sensor", "next_alarm", "Next alarm", state_topic=st, value_template="{{ value_json.next_alarm }}",
                device_class="timestamp"),
        ]

    def state(self) -> dict:
        s = self.radio.state()
        a = self.alarm.view()
        nxt = a.get("next")
        if nxt:
            try:
                nxt = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(time.mktime(time.strptime(nxt[:19], "%Y-%m-%dT%H:%M:%S"))))
            except ValueError:
                pass
        playing = "playing" if s.get("playing") else "paused" if s.get("source") and s.get("title") else "idle"
        return {"state": playing, "title": s.get("title") or s.get("station") or "", "artist": s.get("artist") or "",
                "source": s.get("source") or "", "station": s.get("station") or "",
                "volume": s.get("volume") if s.get("volume") is not None else 0,
                "alarm": "ON" if a.get("enabled") else "OFF", "next_alarm": nxt if a.get("enabled") and nxt else None}

    def art(self) -> str:
        a = self.radio.state().get("art") or ""
        return self.url() + a if a.startswith("/") else a

    # publishing
    def _send(self, data: bytes):
        if self.writer and not self.writer.is_closing():
            self.writer.write(data)

    def pub(self, topic: str, payload, retain=True, force=False):
        text = payload if isinstance(payload, str) else json.dumps(payload)
        if not force and self._sent.get(topic) == text:
            return
        self._sent[topic] = text
        self._send(publish_packet(topic, text, retain))

    def announce(self):
        for topic, cfg in self.discovery():
            self.pub(topic, cfg, force=True)
        self.pub(f"{self.base}/status", "online", force=True)
        self.publish_state(force=True)

    def publish_state(self, force=False):
        if not self.connected:
            return
        self.pub(f"{self.base}/state", self.state(), force=force)
        self.pub(f"{self.base}/art", self.art(), force=force)

    def stations_changed(self):
        if self.connected:
            for topic, cfg in self.discovery():
                if "/select/" in topic:
                    self.pub(topic, cfg)

    # commands
    async def command(self, topic: str, payload: str):
        b, p = self.base, payload.strip()
        try:
            if topic == f"{b}/cmd" and p in ("toggle", "next", "prev", "stop", "play", "pause"):
                await self.radio.control(p, by="home assistant")
            elif topic == f"{b}/volume/set":
                await self.radio.set_volume(int(float(p)), by="home assistant")
            elif topic == f"{b}/station/set":
                st = next((s for s in self.store.stations() if s["name"] == p), None)
                if st:
                    await self.radio.play_station(self.store.station(st["id"]), by="home assistant")
            elif topic == f"{b}/alarm/set" and p in ("ON", "OFF"):
                self.alarm.update({"enabled": p == "ON"})
            elif topic == f"{PREFIX}/status" and p == "online":
                self.announce()  # Home Assistant restarted: tell it again
        except (ValueError, RuntimeError, OSError) as e:
            log.warning("home assistant %s: %s", topic, e)
        self.publish_state()

    # connection
    async def session(self):
        host, port = split_broker(self.settings.get("hass.broker"))
        v = self.settings.values(reveal=True)
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 10)
        try:
            writer.write(connect_packet(f"hmradio-{self.node}", v["hass.user"], v["hass.password"],
                                        will=(f"{self.base}/status", "offline")))
            kind, _, body = await asyncio.wait_for(read_packet(reader), 10)
            if kind != 2 or len(body) < 2:
                raise ConnectionError("the broker did not answer as MQTT")
            if body[1]:
                raise ConnectionError(f"the broker refused: {CONNACK_ERRORS.get(body[1], body[1])}")
            self.writer, self.connected, self._sent, self.last_error = writer, True, {}, ""
            writer.write(subscribe_packet(1, [f"{self.base}/cmd", f"{self.base}/volume/set", f"{self.base}/station/set",
                                              f"{self.base}/alarm/set", f"{PREFIX}/status"]))
            self.announce()
            log.info("home assistant: connected to %s:%s", host, port)
            while True:
                try:
                    kind, flags, body = await asyncio.wait_for(read_packet(reader), KEEPALIVE / 2)
                except asyncio.TimeoutError:
                    writer.write(packet(12, b""))  # PINGREQ
                    continue
                if kind == 3:
                    await self.command(*parse_publish(flags, body))
        finally:
            self.connected, self.writer = False, None
            writer.close()

    async def run(self):
        while True:
            if not (self.settings.get("hass.enabled") and self.settings.get("hass.broker")):
                self.last_error = ""
                await asyncio.sleep(5)
                continue
            try:
                await self.session()
            except (OSError, ConnectionError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError) as e:
                if not self._restart:
                    self.last_error = f"Home Assistant: {e or type(e).__name__}"[:300]
                    log.info("%s", self.last_error)
            await asyncio.sleep(1 if self._restart else RETRY_S)
            self._restart = False

    def restart(self):
        """Settings changed: drop the connection; run() connects again with the new values."""
        if self.writer:
            self._restart = True
            self.writer.close()

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self.run())
