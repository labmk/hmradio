"""A real hmradiod with a fake MPD, for the integration tests: python3 radio_server.py <port>.

Prints one JSON line {token, token_id, cookie} once it serves. Runs in its own process, so its
worker threads are not counted as threads the integration left behind.
"""
import asyncio
import importlib.util
import json
import pathlib
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from hmradiod import system  # noqa: E402
from hmradiod.app import create_app  # noqa: E402
from hmradiod.config import Paths  # noqa: E402

spec = importlib.util.spec_from_file_location("hmradio_fakes", ROOT / "tests" / "fakes.py")
fakes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fakes)

port = int(sys.argv[1])
fake, loop, holder, ready = fakes.FakeMPD(), asyncio.new_event_loop(), {}, threading.Event()


def mpd():
    asyncio.set_event_loop(loop)
    srv = loop.run_until_complete(asyncio.start_server(fake.handle, "127.0.0.1", 0))
    holder["mpd"] = srv.sockets[0].getsockname()[1]
    ready.set()
    loop.run_forever()


threading.Thread(target=mpd, daemon=True).start()
ready.wait(5)
system.Runner = fakes.FakeRunner()
tmp = pathlib.Path(tempfile.mkdtemp())
(tmp / "static").mkdir()
(tmp / "static" / "index.html").write_text("x")
app = create_app(Paths(state=tmp / "state", static=tmp / "static", helper="/bin/true",
                       mpd=f"127.0.0.1:{holder['mpd']}", spotify_api="http://127.0.0.1:9",
                       airplay_pipe=str(tmp / "nope")), start_tasks=False)
c = TestClient(app)
c.post("/api/auth/setup", json={"passphrase": "secret1"})
tok = c.post("/api/tokens", json={"name": "Home Assistant"}).json()
c.put("/api/settings", json={"name": "Kitchen radio"})
for name in ("Test FM", "Jazz FM"):
    c.post("/api/stations", json={"name": name, "url": f"http://example.invalid/{name[:4]}"})
config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
server = uvicorn.Server(config)


async def main():
    config.load()
    server.lifespan = config.lifespan_class(config)
    await server.startup()
    print(json.dumps({"token": tok["token"], "token_id": tok["id"], "cookie": c.cookies.get("hmradio_session")}), flush=True)
    await server.main_loop()
    await server.shutdown()

asyncio.run(main())
