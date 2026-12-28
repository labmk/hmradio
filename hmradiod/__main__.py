import logging
import os
import re

import uvicorn

from .app import create_app


TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]{20,}")


class Redacting(logging.Formatter):
    """Every log line passes here: a Telegram URL carries the bot token in its path."""
    def format(self, record):
        return TOKEN_RE.sub("bot<token>", super().format(record))


def setup_logging():
    logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s %(message)s", force=True)
    for h in logging.getLogger().handlers:
        h.setFormatter(Redacting(h.formatter._fmt if h.formatter else None))


def main():
    setup_logging()
    # httpx logs every request URL at INFO, and a Telegram URL carries the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    # An open page holds its event socket for ever; without a limit a stop waits for it until
    # systemd kills the service, so every update left the radio without its daemon for 90 seconds.
    uvicorn.run(create_app(), host=os.environ.get("HMRADIO_HOST", "0.0.0.0"),
                port=int(os.environ.get("HMRADIO_PORT", "80")), log_level="warning", proxy_headers=False,
                timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
