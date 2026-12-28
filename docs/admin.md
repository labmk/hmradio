# Looking after HMRadio

Tasks for the person who owns the radio. Everyday use is in `user.md`. Install and wiring are in
`start.md` and `operations.md`. Everything here is done in **Settings**, which is behind the
radio's passphrase.

## Send reports to Telegram

1. In Telegram, make a bot with BotFather. Add the bot to a chat or channel, and allow it to post.
2. In **Settings › Reports**, enter the bot token and the chat id (or `@channel`).
3. Press **Send test message**. The message arrives in the chat.

The radio then tells that chat when a problem starts, reminds once a day while it lasts, and says
when it is resolved. It also sends notices (started, updated) unless you turn them off.

## Let other people use Telegram

Someone who wants to command the radio writes the bot any message in a private chat.

1. They are told to wait. The Reports chat and the light top right tell you.
2. In **Settings › Telegram chats**, the chat appears with **Approve**. Press it.

- An approved chat has every command.
- **Revoke** shuts it out at once. If it writes again, it waits again.
- **Remove** drops a waiting chat.
- Groups are obeyed only when they are the Reports chat.

## Set up the assistant

With a provider and a key set, anything that is not a command goes to the assistant.

1. In **Settings › Assistant**, choose the provider and enter the key.
2. Press **Test**, next to the key. It shows the model in use.
3. Under the key, **Model** is a drop-down of the models the key may use, cheapest first.
   Pick one, "Automatic", or "Other" to type a name.

- The list is read when Settings opens, and again when the provider, address or key changes.
- With the model left empty, the radio uses the newest model of the provider's cheapest tier.
  It switches by itself when the provider retires it.
- Ollama on another machine: provider Ollama, address `http://<host>:11434/v1`.
- A failed model call answers in the chat. The bot's last Telegram error is in `GET /api/health`.

## Choose when the alerts fire

The radio warns when the CPU or memory stays over its limit for five minutes, a disk gets fuller
than its limit, or the assistant uses more tokens in a day than allowed.

- Set the limits in **Settings › Alerts**.
- Each warning names the likely cause and what to do.
- It goes to Telegram and to the light top right. Telegram hears again when it is over.

## Let a program control the radio (API)

1. In **Settings › API**, name the program and press **New token**.
2. Copy the token at once. It is shown only then.

- Each token is listed with its last use and can be revoked.
- The address is the radio's own plus `/api/v1`. "Description" opens the list of what a program
  may do: playback, stations, library, queue, history, the alarm, podcasts.
- Settings, updates and backups stay behind the passphrase.
- Tokens are not in a backup.

## Let an AI assistant control the radio (MCP)

An assistant that speaks MCP, such as Claude, uses the same commands as the Telegram chat.
It can play a station or music, play podcasts, set the volume and the alarm, and say what plays.

1. Make a token for it in **Settings › API**.
2. Give it the address the card shows (`http://<radio>/mcp`) and the header `Authorization: Bearer <token>`.
3. In Claude Code:
   `claude mcp add --transport http radio http://<radio>/mcp --header "Authorization: Bearer <token>"`

## Use the radio in Home Assistant

The HMRadio integration shows the radio as one media player.

- It has what plays with its cover, play/pause, next, previous, stop, the volume, and the stations
  as sources and in the media browser.
- It has the alarm: on or off, its time, each weekday, the volume, the station, Not on holidays,
  and when it rings next.
- It needs a token from **Settings › API**. `operations.md` shows how to install it.
- Without it, **Settings › Home Assistant** publishes the radio over MQTT: the same controls as
  separate entities, plus the alarm switch with its next ring.

## Download a backup

1. Open **Settings**, then **Backup**, and press **Download backup**.
   The file holds the settings, the stations, the alarm and the podcasts you follow.
2. To add passwords and keys, switch on **Include passwords and keys** first.
   To add the play history, switch on **Include the play history**.

With a music share set, the radio also puts a copy without passwords into `HMRadio backups` on
the share each night. The newest 14 are kept. The card says when the last one went there.

## Restore a backup

1. On this radio or a new one, open **Settings › Backup**.
2. Choose **Restore** and select the file.

Restore replaces the stations and the alarm. Passwords and keys that the file does not hold stay as they are.
