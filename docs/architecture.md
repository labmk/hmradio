# Architecture

## Decisions that bind

- Context: an appliance on the LAN, not an HMC-hosted app. One Raspberry Pi, one household.
- Base: Raspberry Pi OS Lite, Debian trixie, arm64. The image is a pi-gen stage over it.
- Install: Raspberry Pi Imager writes Pi OS Lite, then `image/install.sh` adds the the forge apt
  source and the packages. The pi-gen stage in `image/` does the same into a ready image.
- Delivery: `hmradio` (all) and `hmradio-spotify` (arm64, go-librespot pinned by sha256) `.deb`s from
  a signed apt archive. `packaging/archive/` holds its address and public key; the `hmradio` package
  carries both, so an update moves a radio to another archive.
- Updates: hmradiod starts `hmradio-update.service` once inside the update window (`update.window`,
  local time, may cross midnight) or on Update now. The unit is its own, so an upgrade that restarts
  hmradiod cannot kill dpkg; it keeps the root writable for the whole run (apt takes the dpkg lock
  before dpkg's hook would open it), finishes an interrupted dpkg, installs HMRadio's packages with
  any new dependency, then runs `unattended-upgrade` for the OS. apt's own nightly run is off. The
  outcome is `/var/lib/hmradio/update.json`, read by the update screen, the attention light and the
  health check. A reboot an update asks for waits for the window and for silence. The running version is on `/api/health` and in the UI footer.
- Daemon: `hmradiod`, Python 3 + FastAPI + uvicorn, one process, systemd unit, user `hmradio`
  in the `audio`, `gpio`, `dialout`, `input` groups. State in SQLite under `/var/lib/hmradio`.
- Players, each its own systemd unit, all writing to the ALSA `hmradio` dmix device:
  - MPD for web radio and the local library, driven over its socket.
  - go-librespot for Spotify Connect, driven over its local HTTP API and event WebSocket. It
    announces itself through Avahi (`zeroconf_backend: avahi`), not a second mDNS responder.
  - Shairport Sync for AirPlay, reporting through its metadata pipe `/run/hmradio/airplay`. The
    daemon reads it non-blocking from its event loop and holds a write end of its own, so the pipe
    never reads as closed between sessions and no thread blocks a stop.
    Debian's build is classic AirPlay only. `hmradio-airplay2` (arm64) carries Shairport Sync
    built with `--with-airplay-2` and NQPTP (`hmradio-nqptp.service`, UDP 319/320), both from
    pinned sources (`packaging/airplay2.pin`), cross-compiled in CI by `build-airplay2.sh`. A
    drop-in on Debian's `shairport-sync.service` points it at that binary; Debian's package stays
    for its user and `/etc/shairport-sync.conf`. Removing `hmradio-airplay2` brings classic back.
    `hmradio-spotify` depends on it, so a radio that updates nightly gets it without a new install.
- One source plays at a time: when a source starts, the arbiter pauses the others.
- The speaker setting picks the ALSA card by name (`Headphones`, `sndrpihifiberry`, `vc4hdmi0`);
  the helper writes `/etc/alsa/conf.d/50-hmradio.conf` and, for the MiniAmp, a marked block in
  `config.txt`. The speaker test is `speaker-test` on the `hmradio` device, so it mixes over playback.
- Volume is one ALSA softvol control, `HMRadio`, owned by the daemon; every player plays at full
  scale and hands its volume requests (Spotify app, AirPlay slider) to the daemon.
- Players' own configs are replaced through `dpkg-divert`; theirs stay as `.distrib`.
- Configuration is in the web UI only. A setting that needs a shell is a defect.
- Access: playback is open on the LAN, like any network speaker. Settings and updates
  need the device passphrase set on first run. Other programs use `/api/v1` with an API token.
- Privileged actions (mount a share, update now, reboot, protect, board lights) run through one root helper,
  `hmradio-helper`, allowed by a sudoers rule for its fixed verbs only.
- Must not hold: credentials beyond the Spotify Connect cache, an optional share password and the
  Telegram bot token for reports.

## Read-only root

- Card layout: boot, root (shrunk once to 5 GiB), 6 GiB free for a second boot+root slot, data
  partition labelled `hmdata` (the rest) mounted on `/persist` with fsck at boot.
- The shrink runs once from the initramfs (`hmradio-repart`, asked for by `/etc/hmradio/repart`),
  before the root is mounted. Every step can be rerun after a power cut; a card under the minimum
  is refused with no change, and the reason is kept in `/etc/hmradio/repart.log`.
- `/` and `/boot/firmware` are `ro` in fstab. At early boot `hmradio-persist.service` copies each
  path in `hmradiod/rootfs.py` `PERSIST` to `/persist/root/<path>` once and bind-mounts it back.
  Without the data partition the root is remounted writable, so the radio still runs.
- The root is writable only inside a window: `hmradio-rootfs open NAME` / `close NAME`, read-only
  again when no holder is left. apt opens it around dpkg (`DPkg::Pre-Invoke`); apt lists and the
  package cache are on the data partition, so downloads need no window. The helper opens it around
  its writes to `/etc`. A remount refused when the window closes (apt still holds the dpkg locks
  during its hook) is retried by `hmradio-rootfs settle` after 20 s, 2 min and 10 min, with the
  04:30 reboot as the fallback.
- `/var/tmp` is tmpfs; resolv.conf is a link to NetworkManager's file in `/run`; swap is zram
  only. `/etc/netplan` stays on the root: netplan's generator reads it before any bind exists.
  cloud-init is disabled after its first boot.
- The repartition writes the table without a re-read and adds the data partition to the kernel
  with `partx` (BLKPG): the whole-table re-read is refused while any partition is open.
- A/B updates later: all changing state is already off the root and found by label, and the free
  slot sits between root and data, so a second boot+root pair (tryboot) needs no data move.

## Health and reports

- `hmradiod/health.py`: each check returns the issues present now as `{key: text}`. A new key is
  sent, a key still present is reminded once a day, a key gone is sent as resolved. Notices: a new
  boot id (started) and a new version (updated), unless turned off.
- Run by `hmradio-check.timer` as user `hmradio` (group `video` for `vcgencmd`) and on demand by the
  daemon; one lock serialises them. Record and outbox in `<state>/health.json`.
- Channel: Telegram `sendMessage` (`hmradiod/notify.py`). Errors never carry the request URL, which
  holds the token, and the daemon's log formatter redacts `bot<id>:<secret>` from every line
  (`httpx` logs request URLs). Unsent messages wait in the outbox, at most 50.

## Alarm, bot and assistant

- `hmradiod/alarm.py`: one alarm `{enabled, hour, minute, days, station, volume, fallback, skip_holidays}` in the store,
  `days` 0 (Monday) to 6, empty for once. The scheduler wakes every 15 s and on every change. The
  minute it last rang is stored, so a restart or an edit never rings twice; a ring missed by under
  five minutes (the radio was starting) still rings, an older one is skipped. Once switches itself
  off after ringing. It wakes on the ring itself, not a tick late.
- `hmradiod/holidays.py`: the days `skip_holidays` leaves out, every event of the ICS addresses in
  `alarm.holidays`, read every 6 h (15 min after a failure) 400 days ahead. The spans live in the
  store under a hash of the address, so a restart or a dead network keeps them; an address that
  fails for two days is an attention item, named by its number because it can carry a token. The
  alarm moves its next ring past them itself: nothing outside the radio has to switch it.
- `alarm.view()` is part of the player state, so a change reaches the page's socket and Home
  Assistant at once. `skipped` is the holiday that takes the ring that would come next.
- A ring makes three tries at a station (the alarm's, else the last one, then the other saved
  ones, each given 15 s to start sounding), then loops `fallback` (a library path) or a beeping
  WAV the daemon writes to `<state>/alarm-tone.wav`, through MPD with `repeat` and `single` on;
  `speaker-test` only when MPD plays nothing. An alarm never stays silent because a stream failed.
- The volume ramps from 10 by 10 a minute to the alarm's volume (`Radio.ramp`); any other volume
  change, a pause, a skip or another source ends the ramp.
- The parser takes 24-hour times only (`6:55`, `06:55`, `0655`, `6 55`, `6.55`) and refuses
  `am`/`pm` instead of guessing; days are names, ranges and groups.
- `hmradiod/actions.py`: the one tool layer for commands, the model and later hmobile. Every
  argument is validated there; replies are built from what the radio did.
- `hmradiod/bot.py`: `getUpdates` long polling (no inbound port), messages and channel posts from the
  Reports chat, and private chats the admin approved; inline buttons for the alarm. Any other
  private chat is put on the waiting list (`hmradiod/chats.py`, one JSON value in the settings
  table, at most 20 waiting, oldest out) and told once, and the Reports chat hears of it; a group
  or channel that is not the Reports chat is ignored, so whoever adds the bot to one decides
  nothing. Approved chats have every command; there are no levels. A message is tried as a command, then by the
  alarm parser, then by the model.
- `hmradiod/llm.py`: one OpenAI-compatible chat-completions client with tools; the provider picks
  the base URL (OpenAI, Ollama, Anthropic, Google). The alarm tool takes integer hour and minute;
  the reply about the alarm is the stored alarm, whatever the model wrote. No model runs on the Pi:
  a Pi 4 CPU is too slow and small models confuse times.
- With no model named, the model comes from the provider's `GET /models`: the newest of the
  cheapest price tier by name (`TIERS` in `llm.py`: nano, mini, rest; haiku, sonnet, opus;
  flash-lite, flash, pro), since providers list no prices. Dated snapshots and non-chat models are
  skipped; the choice is kept in the store. Test and `/api/assistant/models` return the chat models ranked by tier for the
  picker. `reasoning_effort` starts at `minimal`; a 400 naming it is answered once with the lowest
  value the error lists (`none`, `minimal`, `low`) or none, kept per model in the store. A chat refused
  because the model is retired or unknown picks again once; a model named in Settings is never
  swapped. `POST /api/assistant/test` runs the typed (unsaved) values through the same path.

## Attention and versions

- `GET /api/attention` (signed in): health issues red, Telegram errors, chats waiting for
  approval and an available update yellow, worst first, with `level` and counts. apt is asked at most every 10 minutes.
- The light in the bar (`view-attention.js`, after HMC's) shows the worst level and the count and
  is also the connection light. Signed out there is no light and the plain netdot stands in. The
  poll uses `fetch`, not `api.js`, so a 401 does not rebuild the Settings login form.
- `index.html` is served with its version in `<meta name="hmradio-version">`; the page compares it
  with `/api/health` on load, on return to the tab, after a reconnect and every 30 minutes, and
  offers Reload. It never reloads by itself.
- Saving settings marks the sent values as saved in place; the form is not rebuilt.

## Play history

- `history` table: `ts, event (play|stop), source, title, artist, station, cause`, newest 500 kept.
- `Radio.cause(by)` names who asked (`web`, `button`, `telegram`, `assistant`, `alarm`,
  `alarm fallback`) for the next change within 30 s; without one the cause is the source's
  (`Spotify app`, `AirPlay: <device>` from `ssnc/snam`, `track change`, `started by MPD`).
  Metadata arriving within 15 s of a start fills the same entry.

## Buttons and keypad

- `inputs.py` reads GPIO lines, `keypad.py` USB input devices (evdev); both hand an action to
  `Radio.control(action, by="button")`.
- The keypad is known by its media key codes, not by its model. Only devices on the USB bus are
  read, since the HDMI ports are input devices that a TV remote reaches. New devices are looked
  for every two seconds.
- Mute is volume 0 with the former level in `muted_from`; any other volume change clears it.

## Podcasts

- `podcasts` and `episodes` tables (`UNIQUE(podcast, guid)`), the newest 200 episodes per show.
- Search is the iTunes directory (no key); a feed is RSS with audio enclosures. A feed that
  declares XML entities is refused. Feeds are read every six hours; an episode that appears after
  the first read is `new` until its show is opened. A show restored from a backup has no episodes,
  so its first read marks none new.
- Playback is the `podcast` source on MPD: `Radio.play_episode` starts the file with `seek 0 <s>`,
  so a resume never sounds from 0 first. Next/previous are `seekcur +30` / `-15`.
- The position is saved every 15 s from MPD's status (no emit) and on every state
  change; within 90 s of the end the episode is `played` and its position goes back to 0.
- `/podcast <name>` and the assistant's `play_podcast` play the newest episode of a followed show.

## Metrics and alerts

- `metrics.py` samples once a minute: CPU from `/proc/stat` deltas, memory from `MemAvailable`,
  both disks by `statvfs`, the SoC temperature, network bytes per second (not `lo`), the volume,
  play seconds per source, and counters bumped where they happen (`metrics.count`): songs
  started, assistant requests, tokens (the provider's `usage`) and errors, Telegram messages in
  and out.
- `metrics_raw (ts, name, value)` keeps 7 days; each sample also folds into
  `metrics_hour (ts, name, min, max, sum, n)`, kept for good. Charts: 24 h from raw in 5-minute
  buckets, 7 d from hours, a year from hours folded into days.
- Alerts: CPU and memory after five minutes at or over the limit, a disk and the daily token
  total at once; each ends 10 points under its limit (hysteresis). The text names the cause: the
  process with the most CPU ticks or resident memory and its service, the largest things on the
  data partition, the tokens used. Start and end go to Telegram (whatever the notices switch
  says) and the open ones are yellow Needs attention items.

## Free catalogues

- `catalogues.py`: Internet Archive advanced search (`mediatype:(audio)`, items with an MP3 or Ogg
  format) and item metadata; an item's tracks are its MP3 files (Ogg where there is none), one per
  recording, the original over derivatives, in track order. The Free Music Archive is the same
  through its mirror, the collection `freemusicarchive`. Jamendo v3 tracks with a client id
  (`audioformat=mp32`). SoundCloud with client credentials: `access=playable` (and `preview`,
  marked), the OAuth token kept until it expires, the stream address signed at play time.
- Playback is the `catalogue` source on MPD: the queue's metadata is kept beside it
  (`last_items`), since a stream address carries no tags. SoundCloud plays one track at a time
  (its addresses expire); the others queue the whole list from the chosen track.
- `POST /api/catalogues/play` takes the tracks as the search returned them and accepts only
  http(s) addresses, as for stations.

## More like this

- `hmradiod/recommend.py`, computed on request, nothing stored. Tracks come from MPD: up to 10 by
  the artist (any case; of several artists the first one found), then up to 20 by genre from a
  random part of the library, never the playing one.
- Stations come from radio-browser by exact tag, at most four tags, ordered by tags in common, then
  votes, with stations that tag every genre last; saved stations are left out. The tags are the playing station's own (by address, else by
  exact name) that name a genre, else the genres of the song or of the artist's tracks. Answers are kept an hour.
- When the directory cannot be reached the tracks still come, with the reason in `error`.
- Spotify's recommendations are not used: its Web API refuses them to development-mode apps.
- An unsaved station plays with `id` null: next and previous then start at the first saved one.

## MCP

- `mcp.py`: an MCP server at `POST /mcp`, streamable HTTP, one JSON-RPC message (or a batch) per
  request, answered as `application/json`; a notification gets 202. GET and DELETE are 405: the
  radio sends nothing unasked, so there is no stream and no session id.
- Same token dependency as `/api/v1`. An `Origin` that is not the radio's own host is refused
  (DNS rebinding).
- Tools are `llm.TOOLS` through `llm.call_tool`, the layer the bot and the assistant use, with the
  cause `mcp`, plus `list_stations` and `recent_history`, which an outside client needs because it
  has no system prompt. A `Refused` reply or an exception is `isError: true`, never a 500.
- Protocol versions 2025-11-25 back to 2024-11-05; an unknown one is answered with the newest.

## Home Assistant integration

- `homeassistant/custom_components/hmradio`: a config-flow integration (address + API token),
  `local_push`, no requirements beyond Home Assistant. Its `manifest.json` version is the radio's
  `VERSION` (`tests/test_ha_manifest.py`).
- A `DataUpdateCoordinator` reads `/api/v1/state`, `/stations` and `/health` every 60 s and on
  every reconnect; `WS /api/v1/events` pushes the state between them. A 401 raises
  `ConfigEntryAuthFailed`, so Home Assistant asks for a new token (reauth).
- One `media_player`: transport, volume set and step, stations as `source_list` and as a browse
  tree (`station:<id>`, played with `play_media`). A cover on the radio (`/api/art…`) is fetched
  with the token through `async_get_media_image`; an outside cover is proxied by Home Assistant.
- CI tests it in `homeassistant/tests` with `pytest-homeassistant-custom-component` (pinned)
  against a real hmradiod with a fake MPD, started as a subprocess so its threads are not
  counted as the integration's. Main publishes the folder as the generic package
  `hmradio-homeassistant/current/hmradio.zip`.

## Home Assistant (MQTT)

- `hass.py`: MQTT discovery with a minimal MQTT 3.1.1 client in the daemon (QoS 0, retain, last
  will, keepalive), so the radio needs no MQTT package. Entities: state, title, artist, source
  (sensors, one JSON state topic), cover (`image` with `url_topic`; a library cover is an address
  on the radio), volume (`number`, 0 to 100, and a 0 to 1 `volume_level` sensor for a media player), play/pause, next, previous, stop (`button`), station (`select`,
  options are the saved stations, republished when they change), alarm (`switch`) and next alarm
  (`sensor`, timestamp).
- Commands go through the same `Radio` methods as the web page, with the cause `home assistant`.
- An unchanged state is not republished; `homeassistant/status` `online` (Home Assistant
  restarted) republishes the discovery. Saving a Home Assistant setting or the name reconnects.

## Backup

- `backup.export` writes `{format: hmradio-backup, version: 1, app_version, created, secrets,
  settings, stations, alarm, podcasts, history?}`; secrets and history only when asked.
- `backup.restore` validates the whole file first (settings through `settings.validate`, the alarm
  through `alarm.validate`, stations need a name and an http(s) address), so a bad file writes
  nothing. Station ids are not kept: the list is replaced and the alarm's station is remapped.
  Settings this version does not know are skipped; an empty secret keeps the radio's own.
- The restored settings go through the same apply step as a save (speakers, name, share).
- `backup.Nightly` copies once per update window, without secrets, through `hmradio-helper
  backup-copy`: the share stays mounted read-only for the library and is remounted read-write only
  while the file is written. A failed copy is a yellow Needs attention item.

## Nothing plays by itself

MPD restores its queue paused (`restore_paused`). On every connection to MPD the daemon also
checks: playing, MPD up for under two minutes and nobody asked within 30 s means a restore, so
it pauses and records `started by itself after a restart`. A daemon restart alone leaves a
long-running MPD playing.

## HTTP API

JSON over HTTP on port 80, same origin as the UI. `auth` routes need the session cookie from
`/api/auth/login`; the rest are open on the LAN.

`/api/v1` is the same player routes for other programs, behind a token: one `APIRouter` is
mounted at `/api` (open, for the page) and at `/api/v1` (a dependency wants
`Authorization: Bearer hmr_…` or the page's session). `WS /api/v1/events` takes the header, a
`token` query parameter or the session, and closes with 4401 otherwise. A call through `/api/v1`
records the cause `api` in the play history. `GET /api/v1/openapi.json` (open) is the generated
description of those routes only; `/openapi.json` is off.

- In v1: health, state, events, player, volume, art, stations (list, add, delete, order, play, play unsaved,
  search), recommendations, library (browse, artists, albums, album, search, play), queue, history, alarm (get,
  put), podcasts (list, one), episode play. Never settings, tokens, backup, system or updates.
- Tokens: `hmr_` + 32 random bytes, kept as a SHA-256 hash in `api_tokens` with a name, created
  and last used (written at most once a minute). Shown once on creation. Not in a backup: a
  backup restored on another radio would otherwise carry working credentials.

| Route | Does |
|---|---|
| `GET /api/health` | `{ok, version, db, bot_error}`; touches the database |
| `GET /api/alarm` | the alarm, its summary `text`, the `next` ring (local time), `skipped` `{title, until}` or null, `holidays` `{calendars, error}` |
| `GET /api/history?limit=` | play history, newest first |
| `POST /api/assistant/test` (auth) `{assistant.*?}` | `{model, models, reply}` or 502 with the reason |
| `POST /api/assistant/models` (auth) `{assistant.*?}` | `{models, auto}`: the Model drop-down, nothing asked of the model; 502 with the reason |
| `GET /api/metrics` (auth) | `{ts, metrics:[{name, label, unit, value}], alerts, tokens_today}` |
| `GET /api/metrics/series?name=&range=24h\|7d\|1y` (auth) | `{points:[[ts, min, avg, max]]}` |
| `GET /api/catalogues` | `{items:[{id, name, kind, ready, why}]}`: archive, fma, jamendo, soundcloud |
| `GET /api/catalogues/{id}/search?q=` · `GET /api/catalogues/{id}/album/{item}` | `{albums, tracks}`; `{title, artist, art, tracks}`; 502 when the service is down |
| `POST /api/catalogues/play` `{catalogue, tracks, pos}` | plays the tracks from `pos` (SoundCloud: that one) |
| `GET /api/podcasts` · `POST` `{feed}` · `DELETE /api/podcasts/{id}` | followed shows `{id, title, author, image, feed, new, error}`; follow; unfollow |
| `GET /api/podcasts/search?q=` | iTunes directory `{results:[{title, author, feed, image}]}`; 502 when unreachable |
| `GET /api/podcasts/{id}` · `POST /api/podcasts/{id}/seen` · `POST /api/podcasts/{id}/refresh` | `{show, episodes}`; clear New; read the feed now |
| `POST /api/episodes/{id}/play` | `{id, start}`: plays, resuming at `start` seconds |
| `GET /api/backup?secrets=&history=` (auth) | the backup file, as a download |
| `POST /api/backup/restore` (auth) `{backup file}` | `{changed, stations, history, secrets, warnings, reboot}`; 400 and nothing written on a bad file |
| `GET /api/backup/nightly` · `POST` (auth) | the last nightly copy `{ts, ok, error, file, share, on}`; copy now |
| `PUT /api/alarm` `{enabled?, hour?, minute?, days?, station?, volume?, fallback?, skip_holidays?}` | change the alarm |
| `GET /api/state` | the player state below |
| `WS /api/events` | the player state, pushed on every change |
| `POST /api/player/{play,pause,toggle,next,prev,stop}` | acts on the active source |
| `POST /api/volume` `{level}` | 0..100 |
| `GET /api/stations` · `POST` `{name,url,favicon?}` · `DELETE /api/stations/{id}` | saved stations |
| `POST /api/stations/{id}/play` · `POST /api/stations/order` `{ids}` | play, reorder |
| `GET /api/stations/search?q=` | radio-browser.info results `{name,url,favicon,country,codec,bitrate}` |
| `POST /api/stations/play` `{name,url,favicon?}` | play a station without saving it |
| `GET /api/recommendations` | like what plays now: `{artist, tags, tracks:[track], stations, error}` |
| `GET /api/library/browse?path=` | `{dirs:[{path,name}], tracks:[track]}` |
| `GET /api/library/artists` · `GET /api/library/albums?artist=` · `GET /api/library/album?artist=&album=` | by tag |
| `GET /api/library/search?q=` | `{tracks:[track]}` |
| `POST /api/library/play` `{uris, pos}` | replace the queue and play |
| `GET /api/queue` | `{tracks:[track], pos}` |
| `GET /api/auth/status` | `{configured, signed_in}` |
| `POST /api/auth/setup` `{passphrase}` | first run only |
| `POST /api/auth/login` `{passphrase}` · `POST /api/auth/logout` | session cookie |
| `GET /api/settings` · `PUT /api/settings` `{key: value}` (auth) | `{schema, values}` |
| `POST /api/library/update` (auth) | rescan the music |
| `GET /api/system/update` · `POST /api/system/update` · `POST /api/system/reboot` (auth) | `{installed, candidate, last_run, running, ok, error, auto, window}`; update now; reboot |
| `GET /api/system/health` · `POST /api/system/health/check` (auth) | `{checked_at, issues:[{key,text,since}], queued, send_error, channel, rootfs}`; check now |
| `POST /api/system/sound-test` `{channel: left\|right\|both}` (auth) | each speaker says its side |
| `POST /api/system/notify/test` (auth) | send a test message to the Telegram chat |
| `POST /api/system/protect` `{on}` (auth) | keep the root read-only, or writable |
| `GET /api/telegram/chats` · `POST /api/telegram/chats/{id}/approve` · `DELETE /api/telegram/chats/{id}` (auth) | `{items:[{id, name, state: waiting\|approved, seen, approved}]}`; approve; remove or revoke |
| `GET /api/tokens` · `POST` `{name}` · `DELETE /api/tokens/{id}` (auth) | `{items:[{id, name, created, last_used}]}`; a new one adds `token`, shown once |
| `GET /api/v1/openapi.json` | the v1 description |

State: `{source: "radio"|"library"|"podcast"|"catalogue"|"spotify"|"airplay"|null, playing, title, artist, album,
station, episode, art, elapsed, duration, volume, name, sources: {spotify: {available}, airplay:
{available}}}`. A track: `{uri, title, artist, album, duration, track}`.

Settings schema entries: `{key, type: "string"|"int"|"bool"|"enum"|"json", label, group,
default, choices?, min?, max?, secret?}`; a `secret` value is returned as `""` when set.
