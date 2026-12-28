"""Device passphrase, sessions and API tokens. Playback is open on the LAN; settings need a session."""
import hashlib
import hmac
import os
import secrets
import time

COOKIE = "hmradio_session"
TTL = 30 * 86400


def _hash(passphrase: str, salt: bytes) -> str:
    return hashlib.scrypt(passphrase.encode(), salt=salt, n=2**14, r=8, p=1).hex()


class Auth:
    def __init__(self, store):
        self.store = store

    def configured(self) -> bool:
        return self.store.get("auth") is not None

    def setup(self, passphrase: str):
        if self.configured():
            raise PermissionError("already set")
        if len(passphrase) < 6:
            raise ValueError("at least 6 characters")
        salt = os.urandom(16)
        self.store.put("auth", {"salt": salt.hex(), "hash": _hash(passphrase, salt)})

    def login(self, passphrase: str) -> str | None:
        a = self.store.get("auth")
        if not a or not hmac.compare_digest(_hash(passphrase, bytes.fromhex(a["salt"])), a["hash"]):
            return None
        token = secrets.token_urlsafe(32)
        now = time.time()
        self.store.x("DELETE FROM sessions WHERE expires < ?", (now,))
        self.store.x("INSERT INTO sessions VALUES(?,?)", (hashlib.sha256(token.encode()).hexdigest(), now + TTL))
        return token

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        rows = self.store.q("SELECT expires FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
        return bool(rows) and rows[0]["expires"] > time.time()

    def logout(self, token: str | None):
        if token:
            self.store.x("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))


TOKEN_PREFIX = "hmr_"
LAST_USED_STEP = 60  # s: a token's last use is written at most this often


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Tokens:
    """API tokens for /api/v1 and /mcp: one per program, named, shown once, kept as a hash."""

    def __init__(self, store):
        self.store = store

    def create(self, name: str) -> dict:
        name = " ".join(name.split())[:60]
        if not name:
            raise ValueError("Name the program that will use the token.")
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        tid = self.store.x("INSERT INTO api_tokens(name, token_hash, created) VALUES(?,?,?)",
                           (name, _digest(token), time.time()))
        return {**self.get(tid), "token": token}

    def get(self, tid: int) -> dict | None:
        rows = self.store.q("SELECT id, name, created, last_used FROM api_tokens WHERE id=?", (tid,))
        return rows[0] if rows else None

    def list(self) -> list[dict]:
        return self.store.q("SELECT id, name, created, last_used FROM api_tokens ORDER BY created")

    def revoke(self, tid: int) -> bool:
        if not self.get(tid):
            return False
        self.store.x("DELETE FROM api_tokens WHERE id=?", (tid,))
        return True

    def check(self, token: str | None) -> bool:
        if not token or not token.startswith(TOKEN_PREFIX):
            return False
        rows = self.store.q("SELECT id, last_used FROM api_tokens WHERE token_hash=?", (_digest(token),))
        if not rows:
            return False
        now = time.time()
        if (rows[0]["last_used"] or 0) < now - LAST_USED_STEP:
            self.store.x("UPDATE api_tokens SET last_used=? WHERE id=?", (now, rows[0]["id"]))
        return True
