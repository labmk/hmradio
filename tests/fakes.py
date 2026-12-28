"""A fake MPD server and a fake command runner, enough for the daemon's use of them."""
import asyncio
import shlex


class FakeMPD:
    def __init__(self):
        self.queue, self.state, self.pos, self.log = [], "stop", 0, []
        self.db = {
            "Artist A/Album 1/01.flac": {"Title": "One", "Artist": "Artist A", "AlbumArtist": "Artist A", "Album": "Album 1", "Track": "1", "Genre": "Jazz", "duration": "200.5"},
            "Artist A/Album 1/02.flac": {"Title": "Two", "Artist": "Artist A", "AlbumArtist": "Artist A", "Album": "Album 1", "Track": "2", "Genre": "Jazz", "duration": "180.0"},
        }
        self.idlers = []
        self.uptime, self.repeat, self.single = 3600, "0", "0"
        self.elapsed, self.seeked = 1.0, None

    def changed(self):
        for q in self.idlers:
            q.put_nowait("player")

    def song(self, uri):
        if uri.startswith("http"):
            return [("file", uri), ("Name", "Stream"), ("Title", "Band - Song")]
        return [("file", uri)] + [(k, v) for k, v in self.db.get(uri, {}).items()]

    async def handle(self, reader, writer):
        writer.write(b"OK MPD 0.23.5\n")
        idle_q = asyncio.Queue()
        while line := await reader.readline():
            args = shlex.split(line.decode())
            cmd, a = args[0], args[1:]
            self.log.append(args)
            out = []
            if cmd == "idle":
                self.idlers.append(idle_q)
                out = [("changed", await idle_q.get())]
                self.idlers.remove(idle_q)
            elif cmd == "status":
                out = [("state", self.state), ("song", str(self.pos)), ("elapsed", str(self.elapsed))]
            elif cmd == "currentsong":
                out = self.song(self.queue[self.pos]) if self.queue and self.state != "stop" else []
                if out:
                    out.append(("Id", str(self.pos + 1)))
            elif cmd == "clear":
                self.queue, self.state = [], "stop"
            elif cmd == "add":
                self.queue.append(a[0])
            elif cmd == "play":
                self.pos = int(a[0]) if a else self.pos
                self.state = "play"
                self.changed()
            elif cmd == "pause":
                self.state = "pause"
                self.changed()
            elif cmd == "stats":
                out = [("uptime", str(self.uptime))]
            elif cmd in ("repeat", "single"):
                setattr(self, cmd, a[0])
            elif cmd == "seek":
                self.pos, self.state, self.seeked = int(a[0]), "play", float(a[1])
                self.changed()
            elif cmd == "seekcur":
                self.seeked = a[0]
            elif cmd in ("stop", "next", "previous", "update"):
                pass
            elif cmd == "lsinfo":
                p = a[0] if a else ""
                if not p:
                    out = [("directory", "Artist A")]
                elif p == "Artist A":
                    out = [("directory", "Artist A/Album 1")]
                else:
                    for uri in self.db:
                        out += self.song(uri)
            elif cmd == "list":
                if a[0] == "genre":
                    out = [("Genre", g) for g in sorted({v["Genre"] for v in self.db.values() if v.get("Genre")})]
                elif a[0] == "albumartist":
                    out = [("AlbumArtist", "Artist A")]
                else:
                    out = [("Album", "Album 1")]
            elif cmd == "count":
                out = [("songs", str(sum(v.get("Genre") == a[1] for v in self.db.values())))]
            elif cmd in ("find", "search") and a[0] in ("genre", "artist"):
                tag, want = a[0].capitalize(), a[1]
                for uri, v in self.db.items():
                    have = v.get(tag, "")
                    if have == want if cmd == "find" else want.lower() in have.lower():
                        out += self.song(uri)
            elif cmd in ("find", "search", "playlistinfo"):
                uris = self.queue if cmd == "playlistinfo" else list(self.db)
                for uri in uris:
                    out += self.song(uri)
            elif cmd in ("readpicture", "albumart"):
                writer.write(b"size: 3\ntype: image/png\nbinary: 3\nPNG\nOK\n")
                await writer.drain()
                continue
            else:
                writer.write(f"ACK [5@0] {{{cmd}}} unknown command\n".encode())
                await writer.drain()
                continue
            writer.write("".join(f"{k}: {v}\n" for k, v in out).encode() + b"OK\n")
            await writer.drain()


class FakeRunner:
    def __init__(self):
        self.calls, self.mixer = [], 50

    async def __call__(self, argv, stdin=None):
        self.calls.append((argv, stdin))
        if argv[0] == "amixer" and "sget" in argv:
            return 0, f"  Front Left: Playback 128 [{self.mixer}%] [on]\n"
        if argv[0] == "amixer" and "sset" in argv:
            self.mixer = int(argv[-1].rstrip("%"))
            return 0, ""
        if argv[0] == "dpkg-query":
            return 0, "0.01.0"
        if argv[0] == "apt-cache":
            return 0, "hmradio:\n  Installed: 0.01.0\n  Candidate: 0.02.0\n"
        if argv[0] == "stat":
            return 1, ""
        return 0, ""
