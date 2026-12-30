# HMRadio interface reference

## HTTP API

The radio serves JSON on the same origin as the web interface. Routes marked **auth**
require the session cookie from `/api/auth/login`.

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

## Web routes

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
## Administration routes

| Route | Does |
|---|---|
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

## Response fields

State: `{source: "radio"|"library"|"podcast"|"catalogue"|"spotify"|"airplay"|null, playing, title, artist, album,
station, episode, art, elapsed, duration, volume, name, sources: {spotify: {available}, airplay:
{available}}}`. A track: `{uri, title, artist, album, duration, track}`.

Settings schema entries: `{key, type: "string"|"int"|"bool"|"enum"|"json", label, group,
default, choices?, min?, max?, secret?}`; a `secret` value is returned as `""` when set.
