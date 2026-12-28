"""HMRadio daemon."""
from pathlib import Path

def version() -> str:
    for p in (Path(__file__).with_name("VERSION"), Path(__file__).parent.parent / "VERSION"):
        if p.exists():
            return p.read_text().strip()
    return "0.00.0"
