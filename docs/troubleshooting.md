# When something does not work

Symptom, cause, fix. The first place to look is **Settings › Health**.

## The page does not open

- Cause: the network does not resolve the name `hmradio`.
- Fix: open `http://hmradio.local/`, or use the Pi's IP address from your router.

## The install script stops with "needs 64-bit" or "needs Raspberry Pi OS trixie"

- Cause: the card holds a 32-bit system or another Debian release.
- Fix: write the card again with Raspberry Pi OS Lite (64-bit), trixie.

## The install script cannot download

- Cause: the package archive cannot be reached.
- Fix: check the Pi's Internet access, or build the packages yourself (`development.md`).

## Nothing plays after choosing the MiniAmp

- Cause: the card needs one reboot after the overlay is added. Health says the card is missing.
- Fix: reboot the Pi.

## `apt` fails with a dpkg lock error

- Cause: the system is read-only.
- Fix: `sudo hmradio-rootfs open admin`, run `apt`, then `sudo hmradio-rootfs close admin`.
  The radio's own updates need none of this.

## The nightly backup is refused

- Cause: an NFS share with root squashing does not let the radio write.
- Fix: use a CIFS share, or `no_root_squash`.

## The Telegram bot does not answer

- Cause: the bot has a webhook set, or another program polls it.
- Fix: remove the webhook and stop the other program. The bot's last Telegram error is in `GET /api/health`.
