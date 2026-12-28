"""Free catalogues next to Radio and Library: search, open an album, play through MPD.

- Internet Archive audio: no key. A search finds items (albums, recordings); an item's tracks
  are its MP3 files (Ogg where there is no MP3), played from archive.org/download.
- Free Music Archive: no public API; its mirror is the Internet Archive collection
  `freemusicarchive`, read the same way.
- Jamendo: a client id (free for non-commercial use, devportal.jamendo.com); a search finds tracks
  with their stream address.
- SoundCloud: an application's client id and secret (client credentials). Only tracks whose
  uploader allows streaming are listed; their stream address is signed and short-lived, so it is
  asked for when the track is played, one track at a time.
"""
import re
import time
from urllib.parse import quote

import httpx

from . import version

IA_SEARCH = "https://archive.org/advancedsearch.php"
IA_META = "https://archive.org/metadata/"
IA_FORMATS = '("VBR MP3" OR "128Kbps MP3" OR "MP3" OR "64Kbps MP3" OR "Ogg Vorbis")'
JAMENDO = "https://api.jamendo.com/v3.0/tracks/"
SC_TOKEN = "https://secure.soundcloud.com/oauth/token"
SC_API = "https://api.soundcloud.com"

CATALOGUES = [
    {"id": "archive", "name": "Internet Archive", "kind": "albums"},
    {"id": "fma", "name": "Free Music Archive", "kind": "albums"},
    {"id": "jamendo", "name": "Jamendo", "kind": "tracks", "needs": "catalogues.jamendo_id"},
    {"id": "soundcloud", "name": "SoundCloud", "kind": "tracks", "needs": "catalogues.soundcloud_id"},
]
BY_ID = {c["id"]: c for c in CATALOGUES}
IA_ID = re.compile(r"^[A-Za-z0-9._-]{1,200}$")


class Invalid(ValueError):
    pass


def _client(**kw):
    return httpx.AsyncClient(timeout=10, follow_redirects=True, headers={"User-Agent": f"HMRadio/{version()}"}, **kw)


def _length(v) -> float:
    s = str(v or "").strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}", s):
        n = 0.0
        for p in s.split(":"):
            n = n * 60 + int(p)
        return n
    return 0.0


def _first(v) -> str:
    return (v[0] if isinstance(v, list) and v else v or "") if not isinstance(v, (int, float)) else str(v)


def ready(cat: str, settings) -> tuple[bool, str]:
    c = BY_ID.get(cat)
    if not c:
        return False, "no such catalogue"
    need = c.get("needs")
    if need and not settings.values(reveal=True).get(need):
        return False, f"{c['name']} needs its key under Settings › Free music"
    if cat == "soundcloud" and not settings.values(reveal=True).get("catalogues.soundcloud_secret"):
        return False, "SoundCloud needs its client secret under Settings › Free music"
    return True, ""


def listing(settings) -> list[dict]:
    out = []
    for c in CATALOGUES:
        ok, why = ready(c["id"], settings)
        out.append({"id": c["id"], "name": c["name"], "kind": c["kind"], "ready": ok, "why": why})
    return out


# ---------------- Internet Archive and its FMA mirror ----------------
def ia_query(cat: str, term: str) -> str:
    scope = "collection:(freemusicarchive)" if cat == "fma" else "mediatype:(audio)"
    return f"({term}) AND {scope} AND format:{IA_FORMATS}"


async def ia_search(cat: str, term: str, client=None) -> list[dict]:
    params = {"q": ia_query(cat, term), "fl[]": ["identifier", "title", "creator"], "rows": 30,
              "output": "json", "sort[]": "downloads desc"}
    async with client or _client() as c:
        r = await c.get(IA_SEARCH, params=params)
        r.raise_for_status()
        docs = r.json().get("response", {}).get("docs", [])
    return [{"id": d["identifier"], "title": _first(d.get("title")) or d["identifier"], "artist": _first(d.get("creator")),
             "art": f"https://archive.org/services/img/{d['identifier']}"} for d in docs if d.get("identifier")]


def ia_tracks(ident: str, meta: dict) -> dict:
    """An item's playable files: MP3s, else Ogg, in track order."""
    m = meta.get("metadata") or {}
    files = meta.get("files") or []
    album, artist = _first(m.get("title")) or ident, _first(m.get("creator"))
    for want in (lambda f: "MP3" in (f.get("format") or ""), lambda f: (f.get("format") or "") == "Ogg Vorbis"):
        picked = [f for f in files if want(f) and f.get("name")]
        if picked:
            break
    else:
        picked = []
    # one copy of each recording: the original MP3 over its derivatives
    seen, tracks = set(), []
    for f in sorted(picked, key=lambda f: (f.get("source") != "original", f["name"])):
        stem = f["name"].rsplit(".", 1)[0].rsplit("_vbr", 1)[0]
        if stem in seen:
            continue
        seen.add(stem)
        tn = re.match(r"\d+", str(f.get("track") or ""))
        tracks.append({"title": f.get("title") or stem.replace("_", " "), "artist": f.get("creator") or f.get("artist") or artist,
                       "album": album, "duration": _length(f.get("length")), "track": int(tn.group()) if tn else 0,
                       "url": f"https://archive.org/download/{quote(ident)}/{quote(f['name'])}",
                       "art": f"https://archive.org/services/img/{ident}"})
    tracks.sort(key=lambda t: (t["track"] == 0, t["track"]))
    return {"id": ident, "title": album, "artist": artist, "art": f"https://archive.org/services/img/{ident}", "tracks": tracks}


async def ia_album(ident: str, client=None) -> dict:
    if not IA_ID.match(ident or ""):
        raise Invalid("not an Internet Archive item")
    async with client or _client() as c:
        r = await c.get(IA_META + ident)
        r.raise_for_status()
        return ia_tracks(ident, r.json())


# ---------------- Jamendo ----------------
async def jamendo_search(term: str, client_id: str, client=None) -> list[dict]:
    async with client or _client() as c:
        r = await c.get(JAMENDO, params={"client_id": client_id, "format": "json", "limit": 30, "search": term,
                                         "audioformat": "mp32", "include": "musicinfo", "order": "relevance"})
        r.raise_for_status()
        d = r.json()
    head = d.get("headers") or {}
    if head.get("status") == "failed":
        raise Invalid(f"Jamendo refused: {head.get('error_message') or 'check the client id'}")
    return [{"title": t.get("name", ""), "artist": t.get("artist_name", ""), "album": t.get("album_name", ""),
             "duration": float(t.get("duration") or 0), "url": t.get("audio", ""), "art": t.get("image") or t.get("album_image", "")}
            for t in d.get("results", []) if t.get("audio")]


# ---------------- SoundCloud ----------------
class SoundCloud:
    def __init__(self):
        self.token, self.expires, self.for_id = "", 0.0, ""

    async def auth(self, cid: str, secret: str, c) -> str:
        if self.token and self.for_id == cid and time.time() < self.expires - 60:
            return self.token
        r = await c.post(SC_TOKEN, data={"grant_type": "client_credentials"}, auth=(cid, secret),
                         headers={"Accept": "application/json; charset=utf-8"})
        if r.status_code in (400, 401):
            raise Invalid("SoundCloud refused the client id or secret")
        r.raise_for_status()
        d = r.json()
        self.token, self.expires, self.for_id = d["access_token"], time.time() + float(d.get("expires_in") or 3600), cid
        return self.token

    async def search(self, term: str, cid: str, secret: str, client=None) -> list[dict]:
        async with client or _client() as c:
            tok = await self.auth(cid, secret, c)
            r = await c.get(f"{SC_API}/tracks", params={"q": term, "access": "playable", "limit": 30, "linked_partitioning": "true"},
                            headers={"Authorization": f"OAuth {tok}"})
            r.raise_for_status()
            d = r.json()
        rows = d.get("collection", d) if isinstance(d, dict) else d
        return [{"title": t.get("title", ""), "artist": (t.get("user") or {}).get("username", ""), "album": "",
                 "duration": float(t.get("duration") or 0) / 1000, "url": "", "ref": f"soundcloud:{t['id']}",
                 "art": (t.get("artwork_url") or "").replace("-large.", "-t500x500."),
                 "preview": t.get("access") == "preview"}
                for t in rows if t.get("id") and t.get("streamable", True) and t.get("access", "playable") in ("playable", "preview")]

    async def stream(self, track_id: str, cid: str, secret: str, client=None) -> str:
        if not re.fullmatch(r"\d{1,20}", track_id):
            raise Invalid("not a SoundCloud track")
        async with client or _client() as c:
            tok = await self.auth(cid, secret, c)
            r = await c.get(f"{SC_API}/tracks/{track_id}/streams", headers={"Authorization": f"OAuth {tok}"})
            if r.status_code in (401, 403, 404):
                raise Invalid("SoundCloud does not stream this track")
            r.raise_for_status()
            d = r.json()
        url = d.get("http_mp3_128_url") or d.get("preview_mp3_128_url") or ""
        if not url:
            raise Invalid("SoundCloud gave no MP3 stream for this track")
        return url


# ---------------- one entry point ----------------
class Catalogues:
    def __init__(self, settings, client_factory=None):
        self.settings = settings
        self.client = client_factory  # tests: returns an httpx.AsyncClient with a mock transport
        self.soundcloud = SoundCloud()

    def _c(self):
        return self.client() if self.client else None

    def _keys(self):
        v = self.settings.values(reveal=True)
        return v.get("catalogues.jamendo_id", ""), v.get("catalogues.soundcloud_id", ""), v.get("catalogues.soundcloud_secret", "")

    async def search(self, cat: str, term: str) -> dict:
        ok, why = ready(cat, self.settings)
        if not ok:
            raise Invalid(why)
        term = (term or "").strip()
        if len(term) < 2:
            raise Invalid("search for at least two letters")
        jam, scid, scsec = self._keys()
        try:
            if cat in ("archive", "fma"):
                return {"albums": await ia_search(cat, term.replace('"', " "), self._c()), "tracks": []}
            if cat == "jamendo":
                return {"albums": [], "tracks": await jamendo_search(term, jam, self._c())}
            return {"albums": [], "tracks": await self.soundcloud.search(term, scid, scsec, self._c())}
        except (httpx.HTTPError, ValueError, KeyError) as e:
            if isinstance(e, Invalid):
                raise
            raise Invalid(f"{BY_ID[cat]['name']} is not reachable") from e

    async def album(self, cat: str, ident: str) -> dict:
        if cat not in ("archive", "fma"):
            raise Invalid("albums are on the Internet Archive and the Free Music Archive")
        try:
            return await ia_album(ident, self._c())
        except (httpx.HTTPError, ValueError) as e:
            if isinstance(e, Invalid):
                raise
            raise Invalid("the Internet Archive is not reachable") from e

    async def resolve(self, track: dict) -> str:
        """The address MPD plays: as found, or for SoundCloud signed now."""
        ref = str(track.get("ref") or "")
        if ref.startswith("soundcloud:"):
            ok, why = ready("soundcloud", self.settings)
            if not ok:
                raise Invalid(why)
            _, scid, scsec = self._keys()
            try:
                return await self.soundcloud.stream(ref.split(":", 1)[1], scid, scsec, self._c())
            except httpx.HTTPError as e:
                raise Invalid("SoundCloud is not reachable") from e
        url = str(track.get("url") or "")
        if not re.match(r"^https?://\S+$", url):
            raise Invalid("a track needs an http(s) address")
        return url
