# Using HMRadio

Everyday tasks. Tasks for the person who looks after the radio (reports, Telegram, API, backup,
Home Assistant) are in `admin.md`. The first set-up is in `start.md`.

A **station** is a web radio stream you saved. The **library** is the music stored on the radio or
on its network share.

## Open the radio

1. On a phone or computer on the same network, open `http://hmradio/`.
   If that does not load, open `http://hmradio.local/`.
2. To keep it like an app, add the page to the home screen.

You see the radio's pages: Now playing, Radio, Library, Podcasts, Settings.

## See what plays and control it

Open **Now playing**. It shows what plays and from which source. It has play, pause, skip and volume.

- **History** (under Now playing) lists what played and when.
- It also says what started or stopped it: you on the web page, a button, Telegram, the assistant,
  the alarm, the Spotify app, an AirPlay device, or the next track.

## Find more music like what plays

1. Under Now playing, open **More like this**.
2. Tap a track or station to play it. **Play all** plays the whole list.
3. To keep a station, press **Add**. **Refresh** looks again.

The list has tracks from your library by the same artist and in the same genre. It also has
stations you have not saved that play the same kind of music.
A song from Spotify or AirPlay needs an artist your library also has. Podcasts have none.

## Play a web radio station

1. Open **Radio**.
2. To add a station, search for it or type its stream address.
3. Tap a station to play it.

## Play music from the library

1. Open **Library**.
2. Browse by artist, album or folder.
3. Tap a track, album or folder to play it.

## Play free music

Open **Library**, then **Free**. You can search free catalogues and play from them.

- The Internet Archive and the Free Music Archive need nothing set up. A search finds albums
  and recordings. Open one and play a track or all of it.
- Jamendo needs a client id. SoundCloud needs a client id and a secret. Enter them in **Settings › Free music**.
- SoundCloud lists only tracks that the uploader lets others stream. A Go+ track plays as a
  30 second preview and says so.
- The radio remembers the catalogue and the search while you look around.

## Listen to podcasts

1. Open **Podcasts**.
2. Find a show by name, or add it by its feed address.
3. Open the show. Its episodes are listed newest first. Tap one to play it.

- An episode starts where you left it. One heard to the end says **Played** and starts from the top.
- Episodes that came out since you last opened a show are marked **New**, with the count on the show.
- Next and previous skip 30 seconds ahead and 15 back.
- The radio looks for new episodes every six hours.

## Play from Spotify or AirPlay

1. In the Spotify app or the AirPlay menu, pick the radio as the speaker.
2. Play.

AirPlay 2: the radio also appears in the Home app and plays with other AirPlay 2 speakers.

## Set the alarm

There is one alarm and no snooze. Find it under **Now playing**.

1. Switch the alarm on.
2. Enter a 24-hour time, like 6:55 or 0655.
3. Choose the days it rings (Monday first). If you choose no day, it rings once and then switches itself off.
4. Choose the station it plays and its volume.

The alarm starts quietly at 10 and gets louder by 10 every minute, up to its volume.
Touching the volume or pausing stops the rise.

## Set a sound for when the internet is down

If no station starts after three tries, the alarm plays one track on repeat, or a beeping tone.

1. Put the song you want into the music library.
2. In the alarm card, under "Without internet", type its name and pick it.

## Keep the alarm quiet on holidays

1. In **Settings › Alarm**, enter the ICS address of a holiday calendar.
   For more than one calendar, put a space between the addresses.
2. In the alarm card, switch on **Not on holidays**.

The card then names the holiday, its last day and the next ring.

- Every event in these calendars counts as a day off. Use calendars that hold holidays only.
- hmbi offers a calendar with the school holidays and the days off you add there.
- An alarm that is set to ring once rings on a holiday too.

## Control the radio with a USB keypad

1. Plug a keypad with media keys into a USB port of the radio.
2. Use the keys. Previous and next change the station or the track. The middle key plays and pauses.
3. The knob sets the volume. Pressed, it mutes; press again or turn up to bring the sound back.

- **Settings › Buttons** changes what each key does.
- With AirPlay, play/pause stops the playback and previous and next do nothing.

## Control the radio from Telegram

Telegram works after the administrator has approved your chat (see `admin.md`). Send `/help` to list the commands.

- `/now`, `/play`, `/play <station>`, `/music <artist or album>`, `/pause`, `/next`, `/vol 30`.
- `/podcast <name>` plays the newest episode of a show.
- `/alarm` shows the alarm with buttons for on/off, the days and once. **Done** closes the menu
  and shows when it rings next.

## Set the alarm from Telegram

Send one of these, with or without the slash:

- `/alarm 6:55`, `/alarm 0655 mon-fri`, `/alarm 6 55 once`, `/alarm off`.
- `alarm 6:55 weekdays`, `wake me up at 7:00 sat sun`.

Use 24-hour time. `am` and `pm` are refused.
Days are `mon` to `sun` (or `mo`, `monday`), ranges like `mon-fri`, `weekdays`, `weekend`,
`daily` and `once`.
The radio answers with the alarm as it stored it, for example `Alarm on: 06:55, Mon–Fri`.

## Talk to the radio in your own words

If the administrator set up an assistant, anything that is not a command goes to it.
For example: "play something calm", "wake me at quarter to seven on workdays".

## Read the light at the top right

You see the light when you are signed in.

- Green: all is well.
- Yellow or red, with a number: that many things need you. The cause can be a problem the health
  check found, an update that is ready, or Telegram failing.
- Red also means the radio stops answering.

Tap the light for the list. **Update now** is there where an update waits.
Signed out, the plain wifi light shows only the connection.

## Reload the page after an update

If the radio was updated while the page stayed open, a bar at the bottom offers **Reload**.
The page never reloads by itself.

## Search the settings

**Settings** is behind the radio's passphrase. The search field at the top finds a setting by
any word of its name, for example "alarm".

Settings has: name, speakers (jack, HiFiBerry MiniAmp or HDMI), buttons, music share,
updates and reports.

## Check the speakers

1. Open **Settings**, then **Speaker test**.
2. Left, right or both say their side.

If left and right are swapped, swap the speaker wires.

## Switch the board lights on

The Pi's red power light and green activity light are off. To switch them on, use **Settings › General**.

## Check how the radio is doing

- **Settings › Health** shows what the radio's regular checks found and whether the system is protected.
  It has buttons to check now and to send a test message to Telegram.
- **Settings › Health › Status** shows the alerts that are on and the current values: CPU, memory,
  disks, temperature, network, volume, play time per source, songs, assistant requests and
  tokens, Telegram messages. View any of them over 24 hours, 7 days or a year. Touch the chart for the numbers at that time.

## Update the radio

The radio updates itself once a night, inside the update window you set (default 03:00 to 05:00).

- It reboots then if an update needs it, never while playing.
- **Update now** starts one at once.
- The Updates card shows the last run and why it failed.
