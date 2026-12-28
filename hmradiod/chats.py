"""Who may command the radio from Telegram, besides the Reports chat.

A private chat that writes to the bot and is not known is listed `waiting`; the admin approves it
in Settings › Telegram, and from then on it commands the radio like the Reports chat. Revoke
forgets it, waiting or approved: a chat that writes again waits again. There are no levels: an
approved chat may do everything the commands do.

At most MAX_WAITING chats wait, the oldest first out, so strangers writing to a bot whose name got
around cannot fill the list. Groups are never listed: whoever added the bot to one would decide
who commands the radio; a group is obeyed only as the Reports chat, which the admin typed in.

The list is one JSON value in the settings table (a household has a handful of chats), behind a lock
because the bot loop and the web routes both change it.
"""
import threading
import time

KEY = "telegram:chats"
MAX_WAITING = 20


class Chats:
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()

    def _all(self) -> dict:
        v = self.store.get(KEY, {})
        return dict(v) if isinstance(v, dict) else {}

    def rows(self) -> list[dict]:
        """Waiting first (newest first), then approved (newest first)."""
        rows = [{"id": int(k), **v} for k, v in self._all().items()]
        return sorted(rows, key=lambda r: (r["state"] != "waiting", -(r.get("approved") or r.get("seen") or 0)))

    def waiting(self) -> list[dict]:
        return [r for r in self.rows() if r["state"] == "waiting"]

    def state(self, chat_id) -> str | None:
        r = self._all().get(str(chat_id))
        return r["state"] if r else None

    def note(self, chat_id, name: str, now: float | None = None) -> bool:
        """A private chat that is not approved wrote. True when it is newly waiting."""
        now = time.time() if now is None else now
        with self.lock:
            rows = self._all()
            k = str(chat_id)
            r = rows.get(k)
            if r and r["state"] == "approved":
                return False
            new = r is None
            rows[k] = {"name": (name or k)[:80], "state": "waiting", "seen": now}
            waiting = sorted((x for x in rows if rows[x]["state"] == "waiting"), key=lambda x: rows[x]["seen"], reverse=True)
            for old in waiting[MAX_WAITING:]:
                del rows[old]
            self.store.put(KEY, rows)
            return new and k in rows

    def approve(self, chat_id, now: float | None = None) -> bool:
        with self.lock:
            rows = self._all()
            r = rows.get(str(chat_id))
            if not r:
                return False
            if r["state"] != "approved":
                r.update(state="approved", approved=time.time() if now is None else now)
                self.store.put(KEY, rows)
            return True

    def revoke(self, chat_id) -> bool:
        with self.lock:
            rows = self._all()
            if rows.pop(str(chat_id), None) is None:
                return False
            self.store.put(KEY, rows)
            return True
