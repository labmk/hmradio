"""Minimal asyncio MPD protocol client."""
import asyncio


class MPDError(Exception):
    pass


def quote(arg) -> str:
    s = str(arg).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"'


class MPD:
    def __init__(self, address: str):
        self.address = address  # unix socket path or host:port
        self.reader = self.writer = None
        self.lock = asyncio.Lock()

    async def connect(self):
        if self.address.startswith("/"):
            self.reader, self.writer = await asyncio.open_unix_connection(self.address)
        else:
            host, port = self.address.rsplit(":", 1)
            self.reader, self.writer = await asyncio.open_connection(host, int(port))
        hello = await self.reader.readline()
        if not hello.startswith(b"OK MPD"):
            raise MPDError(f"not MPD: {hello!r}")

    async def close(self):
        if self.writer:
            self.writer.close()
            self.reader = self.writer = None

    async def raw(self, cmd: str, *args) -> list[tuple[str, str]]:
        """Send one command, return its key/value pairs. Binary responses are not handled here."""
        line = " ".join([cmd, *(quote(a) for a in args)]) + "\n"
        async with self.lock:
            # A kept connection goes stale when MPD restarts (a speaker change restarts it): the
            # first command then finds it closed. One fresh connection and one retry, no more.
            fresh = not self.writer
            if fresh:
                await self.connect()
            try:
                return await self._send(line)
            except (ConnectionError, asyncio.IncompleteReadError):
                await self.close()
                if fresh:
                    raise
            await self.connect()
            try:
                return await self._send(line)
            except (ConnectionError, asyncio.IncompleteReadError):
                await self.close()
                raise

    async def _send(self, line: str):
        self.writer.write(line.encode())
        await self.writer.drain()
        return await self._read()

    async def _read(self):
        pairs = []
        while True:
            line = await self.reader.readline()
            if not line:
                raise ConnectionError("MPD closed the connection")
            line = line.decode("utf-8", "replace").rstrip("\n")
            if line == "OK":
                return pairs
            if line.startswith("ACK"):
                raise MPDError(line)
            k, _, v = line.partition(": ")
            pairs.append((k, v))

    async def binary(self, cmd: str, uri: str) -> tuple[bytes, str]:
        """albumart / readpicture: read all chunks."""
        data, offset, mime = b"", 0, ""
        async with self.lock:
            if not self.writer:
                await self.connect()
            while True:
                self.writer.write(f"{cmd} {quote(uri)} {offset}\n".encode())
                await self.writer.drain()
                size = length = None
                while True:
                    line = (await self.reader.readline()).decode("utf-8", "replace").rstrip("\n")
                    if line.startswith("ACK"):
                        raise MPDError(line)
                    if line == "OK":  # readpicture with no picture
                        return data, mime
                    k, _, v = line.partition(": ")
                    if k == "size":
                        size = int(v)
                    elif k == "type":
                        mime = v
                    elif k == "binary":
                        length = int(v)
                        break
                chunk = await self.reader.readexactly(length)
                await self.reader.readexactly(1)  # newline
                if (await self.reader.readline()).strip() != b"OK":
                    raise MPDError("bad binary trailer")
                data += chunk
                offset += length
                if not length or size is None or offset >= size:
                    return data, mime

    async def one(self, cmd, *args) -> dict:
        return dict(await self.raw(cmd, *args))

    async def items(self, cmd, *args, start=("file", "directory", "playlist")) -> list[dict]:
        """Split a response into objects, each starting at one of the `start` keys."""
        out = []
        for k, v in await self.raw(cmd, *args):
            if k in start:
                out.append({"_kind": k})
            if out:
                out[-1].setdefault(k, v)
        return out

    async def idle(self, *subsystems) -> list[str]:
        return [v for k, v in await self.raw("idle", *subsystems) if k == "changed"]
