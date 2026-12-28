"""SQLite store: settings, stations, sessions, the play history."""
import json
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stations (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL,
  favicon TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS api_tokens (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
  created REAL NOT NULL, last_used REAL);
CREATE TABLE IF NOT EXISTS history (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, event TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '', artist TEXT NOT NULL DEFAULT '', station TEXT NOT NULL DEFAULT '',
  cause TEXT NOT NULL DEFAULT '');
"""
HISTORY_KEEP = 500


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(SCHEMA)

    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def x(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            return cur.lastrowid

    def ping(self) -> bool:
        return self.q("SELECT 1 AS ok")[0]["ok"] == 1

    # settings
    def get(self, key, default=None):
        rows = self.q("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def put(self, key, value):
        self.x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps(value)))

    # stations
    def stations(self):
        return self.q("SELECT id,name,url,favicon FROM stations ORDER BY position,id")

    def station(self, sid):
        rows = self.q("SELECT id,name,url,favicon FROM stations WHERE id=?", (sid,))
        return rows[0] if rows else None

    def add_station(self, name, url, favicon=""):
        pos = self.q("SELECT COALESCE(MAX(position),-1)+1 AS p FROM stations")[0]["p"]
        return self.x("INSERT INTO stations(name,url,favicon,position) VALUES(?,?,?,?)", (name, url, favicon, pos))

    def delete_station(self, sid):
        self.x("DELETE FROM stations WHERE id=?", (sid,))

    def order_stations(self, ids):
        with self.lock:
            self.db.execute("BEGIN")
            for pos, sid in enumerate(ids):
                self.db.execute("UPDATE stations SET position=? WHERE id=?", (pos, sid))
            self.db.execute("COMMIT")

    # history: what played, and what made it play or stop
    def add_history(self, ts, event, source="", title="", artist="", station="", cause=""):
        rid = self.x("INSERT INTO history(ts,event,source,title,artist,station,cause) VALUES(?,?,?,?,?,?,?)",
                     (ts, event, source or "", title or "", artist or "", station or "", cause or ""))
        if rid % 50 == 0:
            self.x("DELETE FROM history WHERE id <= ?", (rid - HISTORY_KEEP,))
        return rid

    def update_history(self, rid, **fields):
        cols = [k for k in fields if k in ("title", "artist", "station")]
        if cols:
            self.x(f"UPDATE history SET {', '.join(c + '=?' for c in cols)} WHERE id=?", (*[fields[c] for c in cols], rid))

    def history(self, limit=100):
        return self.q("SELECT ts,event,source,title,artist,station,cause FROM history ORDER BY id DESC LIMIT ?",
                      (max(1, min(int(limit), HISTORY_KEEP)),))
