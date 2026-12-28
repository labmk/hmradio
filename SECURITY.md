# Security

## Report a problem

Use GitHub's private form: open the **Security** tab of this repository and choose
**Report a vulnerability**. Do not open a public issue for a security problem.

## Versions

Only the newest version gets fixes. The radio updates itself, so the newest version is the one
a radio runs after its next night update.

## What it protects

- Settings, updates and backups need the radio's passphrase.
- Other programs use `/api/v1` with a token. Tokens can be revoked and are not in a backup.
- Privileged actions (mount a share, update, reboot) run through one root helper that a
  sudo rule limits to fixed verbs.
- The radio keeps few secrets: the Spotify Connect cache, an optional share password, the Telegram
  bot token and the assistant key. A backup holds them only when you ask for it.
- Only Telegram chats the administrator approved can command the radio.

## What is accepted

- Playback is open to everyone on the local network, like any network speaker.
- The web page uses plain HTTP, so the passphrase and tokens cross the local network unencrypted.
  Do not expose the radio to the Internet.
- Anyone with physical access to the Pi or its card can read what is on it.
