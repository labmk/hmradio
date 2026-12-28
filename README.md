# HMRadio

HMRadio turns a Raspberry Pi into a network radio. It plays Spotify Connect, AirPlay, web radio,
podcasts and your own music library, one source at a time. You control it from a phone-friendly
web page that installs like an app.

It is a device, not an app for a server. You install it on a Pi as Debian packages. It keeps its
system read-only against power cuts, updates itself at night, checks itself regularly and reports
problems to a Telegram channel.

![The Now playing page of HMRadio: a track with its cover, play controls, the volume and the alarm](docs/images/main.png)

## What you get

- Spotify Connect, AirPlay (also AirPlay 2), web radio, podcasts and a local music library.
- A web page for the phone: now playing, stations, library, podcasts, settings.
- One alarm that gets louder slowly, and stays quiet on the days of a holiday calendar.
- Hardware buttons, a rotary knob and USB keypads.
- Commands, plain or free text, from Telegram chats you approve.
- Control from other programs through a token-protected API, from AI assistants through MCP,
  and from Home Assistant through its own integration.
- Nightly updates, a read-only system, health checks and reports.

## Install

You need a Raspberry Pi, a microSD card and speakers. The full list of parts and every step, from
an empty card to sound, is in [docs/start.md](docs/start.md). In short:

1. Write Raspberry Pi OS Lite (64-bit, trixie) to the card with Raspberry Pi Imager.
2. On the Pi, run the install script and reboot.
3. Open `http://hmradio/` in a browser.

The install script, the packages and the updates come from the project's signed package archive;
[docs/start.md](docs/start.md) says what that means.

## Limits

- One radio, one household. There is no user account system: playback is open on the local
  network like any network speaker, and Settings need the radio's passphrase.
- It runs on 64-bit Raspberry Pi OS (Debian trixie). Other systems are not supported.
- No AI model runs on the Pi. An assistant needs an outside provider or another machine.

## Documentation

- [Start: from an empty card to sound](docs/start.md)
- [Using it](docs/user.md)
- [Looking after it](docs/admin.md)
- [When something does not work](docs/troubleshooting.md)
- [Running it: wiring, speakers, read-only system](docs/operations.md)
- [How it is built](docs/architecture.md)
- [Working on it](docs/development.md)
- [Changes](CHANGELOG.md)
- [Security](SECURITY.md) and [contributing](CONTRIBUTING.md)

## Licence

MIT, see [LICENSE](LICENSE). The players it starts (MPD, Shairport Sync, go-librespot) are separate
programs under their own licences, listed in the [third-party notices](THIRD-PARTY.md).

Made with AI, directed by a human: [AI declaration](AI-DECLARATION.md).
