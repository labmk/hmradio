# Development

- Daemon: `hmradiod/`, Python 3 + FastAPI on Debian's own packages; no venv on the radio.
- UI: `hmradiod/static/`, below.
- Tests: `PYTHONPATH=. python3 -m pytest -q tests` (fake MPD);
  `python3 tests/ui/render_check.py` renders the UI in Chromium and WebKit.
- Home Assistant integration: in `python:3.14-slim`,
  `pip install pytest-homeassistant-custom-component==<pin in ci.yml>` plus the daemon's packages,
  then `cd homeassistant && python3 -m pytest -q tests`. Its `manifest.json` version moves with
  `VERSION`.
- AirPlay 2: `packaging/build-airplay2.sh dist` as root in Debian trixie cross-compiles the pinned
  Shairport Sync and NQPTP (`packaging/airplay2.pin`) for arm64. Moving a pin: new tag and sha256.
- Package: `packaging/build-deb.sh dist` in Debian trixie; `packaging/install-test.sh` installs it
  in a clean trixie and asks `/api/health`.
- Own packages instead of the author's server: build the `.deb`s as above, copy them to a Pi with
  Raspberry Pi OS Lite trixie and run `sudo apt install ./hmradio_*.deb`. CI install-tests the
  `hmradio` package this way in a clean trixie; a whole radio from self-built packages is not
  checked end to end. The package also adds the project's apt source (`packaging/archive/`).
- Image: pi-gen with `image/config`; needs an arm64 host or qemu-user binfmt.
- Archive as static files: `packaging/build-archive.sh dist out` signs it with the private key in
  `HMRADIO_ARCHIVE_KEY`; `packaging/archive-test.sh dist` makes one with a throwaway key and reads it
  with apt.
- The public archive is on GitHub Pages: CI on `main` signs it with the Actions secret `HMRADIO_ARCHIVE_KEY`
  and puts the packages, `install.sh` and the Home Assistant integration on the release.
- Release: `VERSION` moves with every change; CI on main builds, install-tests and publishes the
  `.deb`s and `install.sh`, never overwriting a published version.

## Web UI

- `hmradiod/static/` is the whole UI: plain ES modules, no build, served at the site root
  (`/app.js`, `/style.css`, `/sw.js`, ...). `tokens.css`, `primitives.css`, `icons.js`,
  `netdot.js` and `netdot.css` are byte-identical copies of the hmkit files and are never edited
  here; glyphs hmkit lacks are in `glyphs.js`.
- `sw.js` carries `__VERSION__` in its cache name; the route that serves it replaces the
  placeholder with the package version. Every file the page loads is in its `SHELL` list.
- `tests/test_health.py` runs `hmradio-repart` on image files (no loop devices, no mounts); it
  needs `fdisk` and `e2fsprogs` and is skipped without them.
- `packaging/initramfs-test.sh` builds an initramfs with the hook in trixie and lists the tools
  it carries; run it after any change under `usr/share/initramfs-tools`.
- Render check: `python3 tests/ui/render_check.py` drives Chromium and WebKit against
  `tests/ui/mock_api.py` at 390x844 and 1280x800, light and dark, and saves screenshots to `$SHOTS` (default `/tmp/hmradio-shots`). WebKit
  needs its system libraries, so run it in `mcr.microsoft.com/playwright/python:v1.63.0-noble`
  with `--network=host` and `pip install playwright==1.63.0` inside.

## README screenshot

Install Playwright and its Chromium, then run `python3 tests/ui/readme.py` from the checkout.
The script starts the local mock API with fictional station and track names and original cover art.
It writes `docs/images/main.png`.

## Playback and alarm behaviour

Shairport Sync writes to `/run/hmradio/airplay`. The daemon reads it
without blocking and keeps its own write end open between sessions.
Player configuration is installed with `dpkg-divert` so the distribution's
versions survive package replacement.

Alarm tests cover missed and duplicate rings, holiday updates and a fallback
to a local track or generated tone if MPD cannot play a stream. The scheduler
consults cached holiday dates after a restart or a failed fetch. Expose a feed
failure in Attention by its position, because a calendar address can contain
a credential.

The assistant validates tool arguments through the shared action layer before
applying a request. Tests should inspect the stored alarm or player state
as well as the assistant's reply. The Settings model picker and test request
use the same provider client.
