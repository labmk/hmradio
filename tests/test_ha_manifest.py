"""The Home Assistant integration ships with the radio's version."""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_manifest_version_is_the_radio_version():
    m = json.loads((ROOT / "homeassistant/custom_components/hmradio/manifest.json").read_text())
    assert m["version"] == (ROOT / "VERSION").read_text().strip()
    assert m["domain"] == "hmradio" and m["config_flow"] is True
    s = json.loads((ROOT / "homeassistant/custom_components/hmradio/strings.json").read_text())
    assert s == json.loads((ROOT / "homeassistant/custom_components/hmradio/translations/en.json").read_text())
