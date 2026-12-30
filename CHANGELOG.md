# Changes

## Documentation (0.25.9)

- Explain how the radio plays, updates and reports and move route details to a reference.

## Documentation (0.25.8)

- Check standalone installation requirements and playback options.

## Fictional radio examples in the README (0.25.7)

- The Now playing screenshot uses invented track and album details with original artwork.

## Install from GitHub (0.25.6)

- The install command, the package source and the Home Assistant download point to the public addresses.

## Updates come from GitHub (0.25.5)

- A radio that takes this release gets every later update from the public archive on GitHub Pages.

## The Home Assistant tests run on every machine (0.25.4)

- The tests no longer depend on the order in which the test tools were installed. The radio itself is unchanged.

## What others can do (0.25.3)

- `CONTRIBUTING.md` says what anyone can do with the project and how a change gets in.

## Neutral documentation (0.25.2)

- The documentation says in neutral words what the app is and does.

## The AI declaration (0.25.1)

- `AI-DECLARATION.md` says what a human does and what AI does: requirements, development, testing.

## Ready for a public package archive (0.25.0)

- The package archive can be plain signed files on any web server, GitHub Pages for one.
- Address and key of the archive are in one directory, so an update can move a radio to another archive.
- `THIRD-PARTY.md` lists the players, packages and drawings of others with their licences.

## No e-paper tags (0.24.0)

- The e-paper tags are gone: their firmware, wiring, flash tool, previews and the Display settings.
- Their firmware allowed only non-commercial use. All of the code here is MIT now.
- An update removes the Display settings, with the weather place and calendar address, and frees the Pi's serial port.
- The Spotify and AirPlay 2 packages name the licence and source of the players inside.
- A backup from an older version still restores; its Display settings are skipped.

## Guides for newcomers (0.23.1)

- A start guide from an empty card to sound, with the parts list and a note on the package server.
- The user guide is split into tasks; the owner's tasks are in the admin guide; a troubleshooting page.
- A screenshot, a security policy, contributing notes and an MIT licence for everything but the tag firmware.
- The tag firmware notes moved into the development guide; a finished plan was removed.

## Quiet on holidays (0.23.0)

- Alarm › Not on holidays: the alarm skips the days of a holiday calendar and rings after them.
- Settings › Alarm takes one or more ICS addresses; the days read stay known without a network.
- The alarm card names the holiday and its last day; Next shows the date when it is far off.
- Telegram and the assistant can switch it too; an alarm that rings once always rings.
- Home Assistant: the alarm's switch, time, days, volume, station, holiday switch and next ring.

## Faster restart (0.22.1)

- An open page no longer holds up a restart; an update used to stop the radio service for 90 seconds.
- The word "null" no longer shows under Updates, in the attention list, on albums and on charts.

## USB keypad (0.22.0)

- A USB keypad with media keys and a knob: previous, play/pause, next, volume, mute.
- Works when plugged in; Settings › Buttons changes what each key does.
- Mute as an action, for GPIO buttons too; a second press or turning up brings the volume back.
- Fast turns of a knob no longer lose steps.

## More like this (0.21.0)

- Under Now playing: library tracks by the same artist and genre, and similar stations.
- A suggested station plays without being saved; Add keeps it.
- Also in the API as `/api/v1/recommendations` and `/api/v1/stations/play`.

## Telegram waiting list (0.20.0)

- A private chat that writes to the bot waits for the admin's approval.
- Settings › Telegram chats: Approve, Remove, Revoke; a revoked chat waits again.
- A waiting chat shows in the attention light and is told in the Reports chat.
- Commands work without a Reports chat; groups are obeyed only as the Reports chat.

## Home Assistant integration (0.19.0)

- The HMRadio integration: the radio as one media player in Home Assistant.
- Set up with the radio's address and an API token; asks again if revoked.
- Stations as sources and in the media browser; changes arrive at once.
- Published as a zip on the forge; MQTT discovery stays as the alternative.

## MCP server (0.18.0)

- AI assistants control the radio over MCP at `/mcp`, with an API token.
- Same commands as the Telegram chat, plus the station list and the history.
- Settings › API shows the MCP address.

## API (0.17.0)

- Settings › API: a token per program, shown once, last use listed, revocable.
- `/api/v1`: playback, stations, library, queue, history, alarm, podcasts behind the token.
- Live state over `WS /api/v1/events`; a description at `/api/v1/openapi.json`.
- Play history records `api` for changes made through it.

## Board lights (0.16.0)

- Settings › General › Board lights: the Pi's power and activity lights, off by default.
- Applied at every start, since the Pi lights them again on boot.

## CI once per change (0.15.1)

- CI runs on a pull request and on main, no longer twice per branch push.

## Status and alerts (0.15.0)

- Status screen: system and app values now, charts over 24 hours, 7 days, a year.
- Samples each minute, raw for a week, hourly min, average and max for good.
- Alerts for CPU, memory, disk and assistant tokens, limits under Settings › Alerts.
- Each alert names its cause and fix; Telegram and the light top right.

## Free catalogues (0.14.0)

- Library › Free: search and play the Internet Archive and the Free Music Archive.
- Jamendo and SoundCloud with their keys under Settings › Free music.
- SoundCloud lists streamable tracks only; Go+ tracks are marked as previews.
- The catalogue and the search are kept while you browse.

## Home Assistant (0.13.0)

- The radio appears in Home Assistant through MQTT discovery, as one device.
- State, title, artist, cover, volume, transport buttons, station picker, alarm.
- Operations has the universal media player that joins them into one.
- A wrong broker password shows in Needs attention.

## Album art on the tags (0.12.0)

- A tag preset "Album art": the cover of what plays, with the title under it.
- Library covers, Spotify and AirPlay art, station logos, podcast images.
- Dithered to the tags' black, white and red; the other tag keeps its own.

## Podcasts (0.11.0)

- A Podcasts tab: follow by search or feed address, episodes per show.
- An episode resumes where it was left; one heard to the end says Played.
- New episodes are counted on the show until it is opened.
- `/podcast <name>` and the assistant play the newest episode.
- The followed podcasts are part of the backup.

## Backup and restore (0.10.0)

- Settings › Backup downloads one file: settings, stations, alarm, tag pictures.
- Passwords and keys, and the play history, only when switched on.
- Restore takes the file on this or a fresh radio; a bad file changes nothing.
- A nightly copy without secrets goes to the music share, newest 14 kept.
- A failed nightly copy shows in Needs attention.

## The tags' serial port (0.09.1)

- The UART on GPIO 14 and 15 is turned on; the kernel console leaves it.
- One reboot applies it, inside the update window.
- Operations has the tag wiring as a pin table, clear of the MiniAmp.

## Model drop-down (0.09.0)

- Settings › Assistant › Model is a drop-down of the models the key may use.
- The list loads on opening and follows the provider, address and key.
- Automatic names the model it picks; Other takes a name the list lacks.

## Updates that get through, an update window (0.08.0)

- An update no longer dies halfway when it restarts the radio's own service.
- Updates work on the read-only system partition; the dpkg lock no longer fails.
- Update window in Settings, as in HMC; the nightly update runs inside it.
- A reboot an update needs waits for the window and for silence.
- New dependencies install with the radio's packages.
- The Updates card shows the window, a running update and a failure's reason.
- A failed update goes to Telegram and the attention light.

## AirPlay 2, one attention light, new eyes (0.07.0)

- AirPlay 2: Shairport Sync and NQPTP built for the radio, replacing classic AirPlay.
- One light top right: connection, updates and problems; tap for the list.
- An old page offers Reload when the radio runs a newer version.
- Saving settings keeps the page; nothing reloads.
- Eyes drawn from new pictures, dithered for the tags.
- Assistant: models with a lower reasoning effort work; the effort is learned per model.
- The key's Test shows the model in use and a list to pick from, cheapest first.
- Automatic model choice takes the cheapest tier.

## History, a gentler alarm, settings search (0.06.0)

- Nothing starts playing by itself after a restart or an update.
- History under Now playing: what played and who started or stopped it.
- The alarm starts at volume 10 and rises by 10 a minute.
- After three failed station tries the alarm loops a library track or a beep.
- Telegram alarm menu has a Done button.
- Eyes: angular brows, a red shadow in the crease.
- Settings search; the API key has a Test button.
- The assistant picks the provider's current small model; a retired one is replaced.
- AirPlay shows the sending device and drops the previous source's title.
- Spotify Connect announces itself through Avahi.
- The daemon stops at once instead of being killed after 90 s.

## A preset for each tag (0.05.0)

- Left and right tags are set separately, each with its own preview.
- Presets: left eye, right eye, date and time, weather, calendar, what's playing.
- A switch per tag shows the playback while something plays.
- Weather from Open-Meteo by town, calendar from an ICS address.
- Only a tag whose picture changed is redrawn; the clock on the minute.

## An alarm that always sounds (0.04.1)

- The alarm rings on the minute, not up to 15 s late.
- A silent station makes the alarm try the others, then a tone.
- The bot token no longer appears in the radio's log.

## Alarm and Telegram commands (0.04.0)

- One alarm under Now playing: 24-hour time, days Monday first, once.
- Times accepted as 6:55, 06:55, 0655 or 6 55; am/pm refused.
- The alarm survives reboots and never rings twice for one minute.
- The Telegram chat commands playback and the alarm, with alarm buttons.
- Free text goes to an assistant: OpenAI gpt-5-mini by default, or Ollama.
- The radio repeats the alarm as stored, whatever the request said.

## Speaker change without dead ends (0.03.1)

- Playback recovers by itself after a speaker change restarts the player.
- A new sound card starts at the radio's last volume, not at full scale.
- Saving a speaker change offers to reboot right away.
- Health reports when the chosen speakers' card is missing.
- Page updates reach the browser on the next load, no stale buttons.
- 8 px between all buttons: tabs, section buttons and stacked lists.

## Speakers and a speaker test (0.03.0)

- Settings › Speakers: 3.5 mm jack, HiFiBerry MiniAmp or HDMI; the MiniAmp asks for one reboot.
- Speaker test: left, right or both say their side, over whatever is playing.
- The network announces the radio by its hostname alone.
- Saving settings shows what still needs doing, such as a reboot.

## Plan: bot, alarms, free text (0.02.5)

- Plan for commanding the radio from Telegram, alarms on the radio, and free text through a model.

## Read-only again right after updates (0.02.4)

- After apt finishes the system is read-only again within seconds, not at the night reboot.
- Health no longer reports the system as writable during that short wait.

## First-boot repartition on a real card (0.02.3)

- The new data partition is announced to the kernel alone; a busy boot partition no longer stops it.
- cloud-init is turned off after its first boot; the network stays as Imager set it.

## Initramfs hook fix (0.02.2)

- The repartition tools go into the initramfs at their own paths; update-initramfs no longer fails.
- The zram writeback timer is off: swap has no backing file to write to.

## First radio: swap, cloud-init, LAN announcement (0.02.1)

- Swap is compressed RAM only; the old swap file goes with the first-boot repartition.
- cloud-init state from Raspberry Pi Imager is kept on the data partition.
- The radio announces its web page on the LAN (zeroconf), besides `<hostname>.local`.

## Read-only system, health checks, Telegram reports (0.02.0)

- The system partition stays read-only; settings, music and logs live on a data partition.
- Updates and settings changes open the system only while they write.
- The first reboot after install makes the data partition and keeps room for A/B updates.
- Checks every ten minutes: power, heat, space, card errors, services, updates, clock, tags.
- Problems, reminders and resolutions go to a Telegram chat; notices for start and update.
- Settings shows Health: current issues, protection, check now, test message.

## The radio: players, web UI, wired tags (0.01.0)

- Spotify Connect, AirPlay, web radio and the music library; one source plays at a time.
- Phone web UI installable as an app: now playing, stations with search, library, settings.
- Own firmware for two Solum 2.6" tags wired to the Pi, with a flasher and a test pattern.
- Buttons and a rotary knob on GPIO, set up in Settings.
- Music from the SD card or a network share; updates itself every night.

## Scaffold (0.00.1)

- Repository with its docs structure, the radio plan and a docs check in CI.

