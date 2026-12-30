# HMRadio architecture

## Decisions that bind

HMRadio runs on a Raspberry Pi on the local network. Raspberry Pi OS Lite provides
systemd and the Linux audio and device interfaces. HMC can reach the radio on the
LAN, and playback and alarms work without an HMC installation. The public signed apt
archive supplies packages to either a standalone install or a prepared image.

`hmradiod` is a FastAPI service running as the unprivileged `hmradio` user. It stores
configuration and device state in SQLite under `/var/lib/hmradio`. A fixed set of
privileged operations goes through `hmradio-helper` for tasks such as remounting a share,
changing the speaker setup, updating packages and rebooting.

| Playback source | Service and interface |
|---|---|
| Web radio, local library, podcasts and public catalogues | MPD over its local socket |
| Spotify Connect | go-librespot over its local HTTP and event interfaces, announced through Avahi |
| AirPlay | Shairport Sync reports metadata through a pipe. The ARM64 AirPlay 2 package adds NQPTP. |

The playback arbiter pauses the previous source when another begins. All players write
to the same ALSA `hmradio` device. The daemon owns the `HMRadio` volume control and
handles volume requests from each source. A speaker setup selects the ALSA card, and
the speaker test mixes into playback through the same device.

The browser controls playback on the LAN. Settings and updates require the device
passphrase. Integrations use a revocable API token. See the [API reference](reference.md#http-api)
and [device administration](admin.md).

## Read-only root

The boot and system partitions are normally read-only. An initramfs job prepares the
data partition on first boot and records refusal reasons. Persistent paths are bound
from `/persist` at boot. An installation without the data partition stays writable
and reports why in Health.

Named write windows let the updater and the privileged helper change system files.
The system returns to read-only when the last window closes and retries a busy
remount. The update service holds its own window across package changes, so restarting
the daemon does not interrupt dpkg. It recovers unfinished package work and reboots
only when necessary, within the update window and while playback is idle.
See [read-only system operations](operations.md#read-only-system) and [updates](operations.md#running).

## Health and reports

`hmradiod/health.py` reconciles current issues by key, reports new and resolved issues
and reminds about persistent ones. A lock serializes timer and on-demand checks.
The outbox and check state are in `health.json`. Telegram failures leave messages in
the outbox. Logs redact the bot credential.

## Alarm, bot and assistant

The alarm scheduler stores its last ring so a restart or edit cannot ring twice.
It catches a recently missed ring and consults a locally cached holiday calendar.
If station attempts fail, the service uses a local fallback track or tone. The alarm
cancels its volume ramp when the listener changes playback or volume.

The Telegram bot polls outbound, accepts commands from the configured Reports chat
and authorised private chats, and puts unfamiliar private chats in an approval queue.
`actions.py` validates the arguments from chat, MCP and the assistant. The assistant
uses the configured remote model and reports the state the radio actually stored.
See [reports and assistant settings](admin.md#send-reports-to-telegram) and
[playback and alarm development](development.md#playback-and-alarm-behaviour).

## Attention and versions

The Attention light shows the worst active health or readiness issue and the count.
Signed-out clients see the plain connection indicator. The page compares its version
metadata with `/api/health` and offers a reload when they differ.

## Play history

The history records play and stop events, metadata and their cause. Late metadata can
complete the current entry. The history is bounded.

## Buttons and keypad

GPIO and USB media keys use the same playback controller. The input reader watches
USB devices so a television remote connected through HDMI does not act as a keypad.
Muting remembers the previous volume until another volume change.

## Podcasts

MPD plays podcast audio. Feed identity and episode IDs keep updates from duplicating
episodes. The daemon records playback position, resumes at the saved offset and
marks an episode played near the end. Feeds declaring XML entities are refused.

## Metrics and alerts

The daemon samples host and playback metrics and retains hourly rollups for longer
charts. CPU and memory alerts need sustained pressure, while disk and model usage
limits can alert immediately. The lower clearance threshold prevents repeated
alerts near a limit. See [setting alert thresholds](admin.md#choose-when-the-alerts-fire).

## Free catalogues

Catalogue adapters return tracks with playback metadata. MPD plays the selected
tracks, and the daemon keeps the queue metadata alongside it. Where a stream address
expires quickly, the adapter resolves a single track at playback time.

## More like this

Recommendations combine local library matches with station directory results. A
directory failure still leaves the local recommendations available.

## MCP

`/mcp` exposes the same validated actions to programs using the API token. Its
Origin check is limited to the radio's own host. It returns JSON responses for
Streamable HTTP, with no unsolicited stream. See [connecting an assistant](admin.md#let-an-ai-assistant-control-the-radio-mcp).

## Home Assistant integration

The integration reads HTTP state when it connects and subscribes to the event socket.
It exposes one radio media player and alarm controls, asking for a new token when
the radio revokes access. See [integration setup](operations.md#the-hmradio-integration-one-media-player).

## Home Assistant (MQTT)

The optional broker path publishes retained discovery and state for separate Home
Assistant entities. An MQTT last will marks the radio offline. Commands use the same
playback controller. See [MQTT discovery setup](operations.md#mqtt-discovery-separate-entities).

## Backup

The restore path validates the whole export before writing. It remaps the alarm's
station when recreating the station list. Nightly copies leave out credentials and
temporarily open the normally read-only library share for the backup write. An API
token remains local to its radio. See [backup operations](operations.md#backups).

## Nothing plays by itself

MPD starts with a paused queue. The daemon also checks for playback restored by a
recent MPD restart without a matching user action. A daemon restart leaves a
long-running MPD alone.

## HTTP API

The web interface and the token-protected integration share a playback router.
Settings and updates stay behind the browser session. See the
[route and response reference](reference.md#http-api).
