import asyncio
import json

from hmradiod import hass as H
from hmradiod.settings import Invalid, Settings, validate
from hmradiod.store import Store

import pytest


class Broker:
    """Enough of an MQTT broker: CONNACK (refusing a wrong password), SUBACK, keeps what is
    published, and can send a message to the client."""

    def __init__(self, password="pw"):
        self.password, self.pubs, self.subs, self.connects, self.writer = password, [], [], [], None
        self.got = asyncio.Event()

    async def handle(self, reader, writer):
        self.writer = writer
        try:
            while True:
                kind, flags, body = await H.read_packet(reader)
                if kind == 1:
                    self.connects.append(body)
                    ok = self.password.encode() in body
                    writer.write(bytes([0x20, 2, 0, 0 if ok else 4]))
                elif kind == 8:
                    self.subs.append(body)
                    writer.write(bytes([0x90, 3]) + body[:2] + b"\x00")
                elif kind == 3:
                    topic, payload = H.parse_publish(flags, body)
                    self.pubs.append((topic, payload, bool(flags & 1)))
                    self.got.set()
                elif kind == 12:
                    writer.write(bytes([0xD0, 0]))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass

    def send(self, topic, payload):
        self.writer.write(H.publish_packet(topic, payload))

    def last(self, topic):
        return next(json.loads(p) if p.startswith(("{", "[")) else p for t, p, _ in reversed(self.pubs) if t == topic)


class Radio:
    def __init__(self):
        self.on_change, self.calls = [], []
        self.s = {"source": "radio", "playing": True, "title": "Song", "artist": "Band", "station": "Jazz",
                  "art": "https://logo.example/j.png", "volume": 30}

    def state(self):
        return dict(self.s)

    async def control(self, action, by=""):
        self.calls.append(("control", action, by))
        self.s["playing"] = action not in ("pause", "stop", "toggle")

    async def set_volume(self, level, by=None):
        self.calls.append(("volume", level, by))
        self.s["volume"] = level

    async def play_station(self, st, by=""):
        self.calls.append(("station", st["name"], by))
        self.s["station"] = st["name"]


class Alarm:
    def __init__(self):
        self.on_change, self.a = [], {"enabled": False, "next": "2026-12-21T06:45:00"}

    def view(self):
        return dict(self.a)

    def update(self, ch):
        self.a.update(ch)
        for f in self.on_change:
            f(self.a)


def make(tmp_path, port, password="pw"):
    store = Store(tmp_path / "db")
    store.add_station("Jazz", "http://j.example/s")
    store.add_station("News", "http://n.example/s")
    settings = Settings(store)
    settings.update({"name": "Kitchen", "hass.enabled": True, "hass.broker": f"127.0.0.1:{port}",
                     "hass.user": "radio", "hass.password": password})
    radio, alarm = Radio(), Alarm()
    return H.Hass(settings, store, radio, None, alarm, "0.13.0", base_url="http://kitchen.local"), radio, alarm, store


async def wait_for(cond, timeout=3):
    for _ in range(int(timeout / 0.02)):
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


def test_hass_announces_the_device_and_takes_commands(tmp_path):
    async def go():
        broker = Broker()
        srv = await asyncio.start_server(broker.handle, "127.0.0.1", 0)
        hass, radio, alarm, store = make(tmp_path, srv.sockets[0].getsockname()[1])
        task = asyncio.create_task(hass.session())
        await wait_for(lambda: any(t == "hmradio/kitchen/state" for t, _, _ in broker.pubs))
        assert b"radio" in broker.connects[0] and b"hmradio/kitchen/status" in broker.connects[0]  # user and last will
        topics = {t for t, _, _ in broker.pubs}
        for kind, key in (("sensor", "title"), ("image", "cover"), ("number", "volume"), ("button", "play_pause"),
                          ("select", "station"), ("switch", "alarm"), ("sensor", "next_alarm")):
            assert f"homeassistant/{kind}/kitchen/{key}/config" in topics
        cfg = broker.last("homeassistant/select/kitchen/station/config")
        assert cfg["options"] == ["Jazz", "News"] and cfg["device"]["name"] == "Kitchen" and cfg["unique_id"] == "hmradio_kitchen_station"
        assert all(r for t, _, r in broker.pubs if t.endswith("/config"))  # retained
        st = broker.last("hmradio/kitchen/state")
        assert st == {"state": "playing", "title": "Song", "artist": "Band", "source": "radio", "station": "Jazz",
                      "volume": 30, "alarm": "OFF", "next_alarm": None}
        assert broker.last("hmradio/kitchen/art") == "https://logo.example/j.png"
        assert broker.last("hmradio/kitchen/status") == "online"

        n = len(broker.pubs)
        hass.publish_state()  # nothing changed: nothing sent
        assert len(broker.pubs) == n

        broker.send("hmradio/kitchen/cmd", "toggle")
        broker.send("hmradio/kitchen/volume/set", "55")
        broker.send("hmradio/kitchen/station/set", "News")
        broker.send("hmradio/kitchen/alarm/set", "ON")
        broker.send("hmradio/kitchen/cmd", "rm -rf")  # ignored
        await wait_for(lambda: broker.last("hmradio/kitchen/state")["alarm"] == "ON")
        assert radio.calls == [("control", "toggle", "home assistant"), ("volume", 55, "home assistant"),
                               ("station", "News", "home assistant")]
        st = broker.last("hmradio/kitchen/state")
        assert st["volume"] == 55 and st["station"] == "News" and st["next_alarm"].startswith("2026-12-21T06:45:00")

        # a library cover is an address on the radio
        radio.s["art"] = "/api/art?v=3"
        for f in radio.on_change:
            f(radio.state())
        await wait_for(lambda: broker.last("hmradio/kitchen/art") == "http://kitchen.local/api/art?v=3")

        # a new station reaches the select; Home Assistant restarting gets the device again
        store.add_station("Rock", "http://r.example/s")
        hass.stations_changed()
        await wait_for(lambda: broker.last("homeassistant/select/kitchen/station/config")["options"][-1] == "Rock")
        before = sum(t.endswith("/config") for t, _, _ in broker.pubs)
        broker.send("homeassistant/status", "online")
        await wait_for(lambda: sum(t.endswith("/config") for t, _, _ in broker.pubs) >= before + 14)
        task.cancel()
        srv.close()
    asyncio.run(go())


def test_hass_wrong_password_is_named_in_needs_attention(tmp_path):
    async def go():
        broker = Broker(password="other")
        srv = await asyncio.start_server(broker.handle, "127.0.0.1", 0)
        hass, *_ = make(tmp_path, srv.sockets[0].getsockname()[1])
        with pytest.raises(ConnectionError, match="wrong user or password"):
            await hass.session()
        assert not hass.connected
        srv.close()
    asyncio.run(go())


def test_hass_mqtt_encoding_and_settings():
    assert H._len(0) == b"\x00" and H._len(127) == b"\x7f" and H._len(128) == b"\x80\x01" and H._len(16383) == b"\xff\x7f"
    assert H.split_broker("broker") == ("broker", 1883) and H.split_broker("10.0.0.2:8883") == ("10.0.0.2", 8883)
    assert H.slug("Kitchen Radio!") == "kitchen_radio"
    assert validate("hass.broker", "mqtt.local:1883") == "mqtt.local:1883"
    with pytest.raises(Invalid):
        validate("hass.broker", "mqtt://x y")
