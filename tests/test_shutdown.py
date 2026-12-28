"""The daemon stops while a page is open: the page's event socket must not hold it up."""
import asyncio
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import websockets


def test_stops_with_an_open_page(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "HMRADIO_HOST": "127.0.0.1", "HMRADIO_PORT": str(port), "HMRADIO_STATE": str(tmp_path)}
    p = subprocess.Popen([sys.executable, "-m", "hmradiod"], env=env, cwd=Path(__file__).parents[1],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    async def run():
        for _ in range(100):
            try:
                ws = await websockets.connect(f"ws://127.0.0.1:{port}/api/events")
                break
            except OSError:
                await asyncio.sleep(0.2)
        else:
            raise AssertionError("the daemon did not start")
        await ws.recv()
        p.send_signal(signal.SIGTERM)
        t0 = time.monotonic()
        while p.poll() is None and time.monotonic() - t0 < 15:
            await asyncio.sleep(0.1)
        return p.poll() is not None

    try:
        assert asyncio.run(run()), "still running 15 s after SIGTERM"
    finally:
        p.kill()
        p.wait()
