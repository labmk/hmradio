# Operations

## Installing a radio

The full path from an empty card, with the parts list, is `start.md`. In short:

1. Raspberry Pi Imager: Raspberry Pi OS Lite (64-bit, trixie); set hostname `hmradio`, Wi-Fi and SSH there.
   The card needs 16 GB at least; 32 GB leaves room for music.
2. On the Pi: `curl -fsSL https://github.com/labmk/hmradio/releases/latest/download/install.sh | sudo sh`, then reboot.
   The first reboot shrinks the system partition and makes the data partition; it takes a minute longer.
3. Open `http://hmradio/`, or `http://hmradio.local/` where the router does not resolve the name.
   Avahi announces the page under the hostname alone (`_http._tcp`). Set the passphrase in Settings,
   then speakers and buttons.
4. Settings › Speaker test: Left and Right each say their side; swapped means swap the wires.
5. Settings › Health should show the system partition as Read-only.

## Speakers

- Settings › Sound › Speakers: the 3.5 mm jack, a HiFiBerry MiniAmp, or HDMI.
- The MiniAmp gives 2 × 3 W, for two 4 Ω speakers of about 3 W each; set Maximum volume to taste.
- Choosing the MiniAmp adds the `hifiberry-dac` overlay to `config.txt`; the radio asks for one reboot.
  Until then nothing plays and Health says the card is missing.
- The MiniAmp uses GPIO 18, 19 and 21 for sound; buttons go on other pins.
- The onboard audio stays on, so switching back to the jack needs no reboot.

## USB keypad

- Any USB keypad that sends the standard media keys works once plugged into a USB-A port.
  It needs a cable that carries data; `lsusb` on the radio lists the keypad when it does.
- The three-key pads with a knob (`1189:8890`) can arrive with every key sending the same letter.
  Program them once with [ch57x-keyboard-tool](https://github.com/kriomant/ch57x-keyboard-tool)
  1.7.0, `sudo ./ch57x-keyboard-tool upload map.yaml`; the keypad keeps it:

```yaml
orientation: normal
rows: 1
columns: 3
knobs: 1
layers:
  - buttons:
      - ["prev", "play", "next"]
    knobs:
      - {ccw: "volumedown", press: "mute", cw: "volumeup"}
```

## Read-only system

- Partitions: boot, system (5 GiB, read-only), 6 GiB left free for a second system slot, data
  (`hmdata`, the rest, on `/persist`). Settings, stations, music, logs, Wi-Fi and the apt cache are
  on the data partition.
- `sudo hmradio-rootfs status` shows protection, mounts and what holds the system writable.
- Changing the system by hand: `sudo hmradio-rootfs open shell`, work, `sudo hmradio-rootfs close shell`.
  `apt` needs none of this: it opens the system around dpkg itself.
- Wi-Fi and network changes (`nmcli`, written to `/etc/netplan`) need the system open:
  `open shell`, change, `close shell`; netplan is read at boot before any bind.
- Swap is zram only (`/etc/rpi/swap.conf.d/50-hmradio.conf`); the first-boot repartition removes `/var/swap`.
- `sudo hmradio-rootfs protect off` keeps the system writable across reboots; `protect on` returns it.
- After an update the system turns read-only again once apt has exited (retried after 20 s,
  2 min, 10 min); if a replaced program keeps it busy, the 04:30 reboot does it. The health check
  stays quiet meanwhile.
- No data partition (card too small, repartition refused): the system stays writable and Health
  shows the reason from `/etc/hmradio/repart.log`.

## Checks and Telegram

- `hmradio-check.timer` runs the checks three minutes after boot and every ten minutes:
  read-only state, free space, ext4 errors, under-voltage and heat, CPU temperature, failed units,
  players running, the web service, automatic updates, half-installed packages, clock.
- Reports need a Telegram bot (BotFather) added to the chat or channel, posting allowed; enter its
  token and the chat id (or `@channel`) in Settings › Reports, then Send test message.
- The same chat commands the radio (Settings › Reports › Take commands). The bot must not have a
  webhook set and no other program may poll it. The Reports chat and the private chats approved
  in Settings › Telegram chats are obeyed; anyone else who writes waits there for approval.
- Assistant: set it up as `admin.md` describes; a failed model call answers in the chat.
- Messages that cannot be sent wait (up to 50) and go out with the next check.
- State: `/var/lib/hmradio/health.json`; a run by hand: `sudo systemctl start hmradio-check`.

## Backups

- The nightly copy needs a share user that may write: the radio creates `HMRadio backups` in the
  share's root. NFS with root squashing refuses it; use a CIFS share or `no_root_squash`.
- A new radio: install, set the passphrase, Settings › Backup › Restore with the newest file.
  A nightly copy holds no passwords or keys: type the share password, the Telegram token and the
  API key again, or restore a file downloaded with "Include passwords and keys".

## Home Assistant

Two ways; use one, not both, or the radio appears twice.

### The HMRadio integration (one media player)

- On the radio: Settings › API, program `Home Assistant`, New token, copy it.
- Into Home Assistant (Terminal add-on, or any shell on the HA host):
  `cd /config/custom_components && curl -fsSLo /tmp/hmradio.zip https://github.com/labmk/hmradio/releases/latest/download/hmradio.zip && unzip -o /tmp/hmradio.zip && rm /tmp/hmradio.zip`,
  then restart Home Assistant. The same command updates it.
- Settings › Devices & services › Add integration › HMRadio: the radio's address and the token.
- Entities: `media_player.<radio>`, and for the alarm `switch.<radio>_alarm`,
  `switch.<radio>_alarm_not_on_holidays`, `time.<radio>_alarm_time`, `sensor.<radio>_next_alarm`; the
  weekdays, volume and station are under the device's configuration.
- A revoked token shows as Reconfigure / Repair in Home Assistant; enter a new one.
- Changes reach Home Assistant at once over the radio's event socket; it also asks every minute.

### MQTT discovery (separate entities)

- Needs the MQTT integration in Home Assistant and a broker (the Mosquitto add-on, for one).
  Settings › Home Assistant: on, the broker as `host` or `host:port`, an MQTT user and password.
- The radio announces one device, named after the radio, by MQTT discovery (`homeassistant/…`,
  retained) and keeps `hmradio/<name>/status` online, with a last will that says offline.
- A wrong password or an unreachable broker is a yellow Needs attention item.
- Home Assistant's MQTT has no media player of its own; this joins the pieces into one
  (`kitchen` is the radio's name in lower case, spaces as `_`):

```yaml
media_player:
  - platform: universal
    name: Kitchen radio
    children: []
    attributes:
      state: sensor.kitchen_state
      media_title: sensor.kitchen_title
      media_artist: sensor.kitchen_artist
      source: select.kitchen_station
      source_list: select.kitchen_station|options
      volume_level: sensor.kitchen_volume_level
      entity_picture: image.kitchen_cover|entity_picture
    commands:
      media_play_pause: {action: button.press, target: {entity_id: button.kitchen_play_pause}}
      media_play: {action: button.press, target: {entity_id: button.kitchen_play_pause}}
      media_pause: {action: button.press, target: {entity_id: button.kitchen_play_pause}}
      media_next_track: {action: button.press, target: {entity_id: button.kitchen_next}}
      media_previous_track: {action: button.press, target: {entity_id: button.kitchen_previous}}
      media_stop: {action: button.press, target: {entity_id: button.kitchen_stop}}
      select_source: {action: select.select_option, target: {entity_id: select.kitchen_station}, data: {option: "{{ source }}"}}
      volume_set: {action: number.set_value, target: {entity_id: number.kitchen_volume}, data: {value: "{{ (volume_level * 100) | int }}"}}
```

## Running

- Updates: once a night inside the update window (Settings, Updates; default 03:00-05:00) through
  `hmradio-update.service`; `journalctl -u hmradio-update` has the run, `/var/lib/hmradio/update.json`
  its outcome. A needed reboot also waits for the window and for nothing playing.
- By hand: `sudo systemctl start hmradio-update`. A bare `apt` fails on the read-only root at the
  dpkg lock; open the root first with `sudo hmradio-rootfs open admin` and close it with
  `sudo hmradio-rootfs close admin`.
- Players' configs (`/etc/shairport-sync.conf`, the Spotify `config.yml`) are rewritten from their
  templates on every upgrade, keeping the radio's name.
- AirPlay 2: `hmradio-airplay2` runs `/usr/lib/hmradio/airplay2/shairport-sync` through the drop-in
  `shairport-sync.service.d/hmradio-airplay2.conf`, with `hmradio-nqptp` on UDP 319/320. To go back
  to classic AirPlay remove the package (`apt-get remove hmradio-airplay2 hmradio-spotify`).
- Logs: `journalctl -u hmradiod`, `-u mpd`, `-u hmradio-spotify`, `-u shairport-sync`, `-u hmradio-nqptp`, `-u hmradio-check`;
  the journal is kept on the data partition, 64 MB at most.
