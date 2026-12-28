"""Paths and fixed endpoints. Everything a person changes is a setting (settings.py), not here."""
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Paths:
    state: Path
    static: Path
    helper: str
    mpd: str
    spotify_api: str
    airplay_pipe: str

    @classmethod
    def from_env(cls) -> "Paths":
        # Env vars only point tests and development at other places; the radio uses the defaults.
        return cls(
            state=Path(os.environ.get("HMRADIO_STATE", "/var/lib/hmradio")),
            static=Path(os.environ.get("HMRADIO_STATIC", Path(__file__).with_name("static"))),
            helper=os.environ.get("HMRADIO_HELPER", "/usr/lib/hmradio/hmradio-helper"),
            mpd=os.environ.get("HMRADIO_MPD", "/run/mpd/socket"),
            spotify_api=os.environ.get("HMRADIO_SPOTIFY", "http://127.0.0.1:3678"),
            airplay_pipe=os.environ.get("HMRADIO_AIRPLAY_PIPE", "/run/hmradio/airplay"),
        )
