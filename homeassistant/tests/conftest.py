"""A real hmradiod (fake MPD) on 127.0.0.1 for the integration to talk to."""
import json
import pathlib
import socket
import subprocess
import sys

import pytest
import pytest_socket

HERE = pathlib.Path(__file__).resolve().parent


# The harness blocks sockets and may do it after the enable_socket mark was read: the order of the two
# plugins is the order of their folders on disk. So the radio's fixtures lift the block themselves.
@pytest.fixture(autouse=True)
def sockets(socket_enabled):
    yield


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def mock_bluetooth_adapters():
    """Not a bluetooth integration; the harness's patch breaks on a newer habluetooth."""
    yield


def daemon():
    pytest_socket.enable_socket()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, str(HERE / "radio_server.py"), str(port)], stdout=subprocess.PIPE, text=True)
    line = proc.stdout.readline()
    assert line, "the radio did not start"
    yield {"host": f"127.0.0.1:{port}", **json.loads(line)}
    proc.terminate()
    proc.wait(10)


@pytest.fixture(scope="session")
def radio():
    """{host, token, token_id, cookie}: a daemon with a passphrase, a token, a name and two stations."""
    yield from daemon()


@pytest.fixture(scope="session")
def radio_alarm():
    """Another one: test_player revokes the first one's token."""
    yield from daemon()
