# Start: from an empty SD card to sound

This page takes you from an empty SD card to music from the radio. Buttons and extras
come after (see the last section).

**Where the packages come from.** The install script, the packages and the nightly updates come from
one signed package archive, the one the author runs for this project. Nobody promises that it stays
up. A radio keeps playing without it, it only gets no updates. You can also build the packages
yourself (`development.md`).

## What you need

For sound only:

- A Raspberry Pi that runs 64-bit Raspberry Pi OS. The repo names the Pi 4 and the Pi 5; no other
  model is mentioned, so other models are not checked.
- A microSD card of at least 16 GB. 32 GB leaves room for music.
- A power supply for the Pi. The radio reports under-voltage, so use a good one.
- A network: Wi-Fi or a cable, with Internet access.
- A way to play sound. Pick one:
  - the 3.5 mm jack of the Pi, with powered speakers;
  - a HiFiBerry MiniAmp with two 4 Ω speakers of about 3 W each;
  - HDMI.
- A computer with Raspberry Pi Imager, and a card reader.

Optional:

- A USB keypad with media keys, for example a three-key pad with a knob (USB id `1189:8890`).
- Push buttons and a rotary knob on the Pi's GPIO pins (GPIO 17 for a button; 5, 6, 13 are kept free for the knob and its press).

## Install the system

1. Open Raspberry Pi Imager. Choose **Raspberry Pi OS Lite (64-bit)**, the Debian trixie version.
2. In the settings of the Imager, set the hostname to `hmradio`. Enter your Wi-Fi and switch on SSH.
3. Write the card. Put it in the Pi and switch the Pi on.
4. Wait a minute or two. On your computer, connect: `ssh <user>@hmradio.local`
   (the user name is the one you set in the Imager).

You are logged in on the Pi.

## Install HMRadio

1. On the Pi, run:

       curl -fsSL https://github.com/labmk/hmradio/releases/latest/download/install.sh | sudo sh

   The script checks that the system is 64-bit trixie, adds the package source and installs the radio.
   At the end it prints "HMRadio installed".
2. Restart the Pi: `sudo reboot`.
   The first start takes a minute longer: it shrinks the system partition and makes the data partition.

## Open the radio and set a passphrase

1. In a browser on the same network, open `http://hmradio/`.
   If that does not load, open `http://hmradio.local/`.
2. Open **Settings**. The first time, it asks you to set a passphrase. Enter one and keep it.

You see the Settings page.

## Choose the speakers and hear it

1. In **Settings › Sound › Speakers**, choose the 3.5 mm jack, the HiFiBerry MiniAmp, or HDMI.
2. For the MiniAmp, the radio asks for one reboot. Until then nothing plays.
3. Open **Speaker test**. Left and right each say their side. If they are swapped, swap the wires.
4. Open **Radio**, add a station (search for it), and tap it.

Sound comes out of the speakers. Check **Settings › Health**: it shows the system partition as Read-only.

## Next

- Use it: `user.md`.
- Add a keypad or buttons: `operations.md`.
- Reports, Telegram, Home Assistant, backup: `admin.md`.
- If a step failed: `troubleshooting.md`.
