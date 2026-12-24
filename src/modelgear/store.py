"""Saves routing state and decisions in SQLite. Never stores what people or models wrote."""

from __future__ import annotations

import json
import logging
import queue
import sqlite3
import threading
import time
from pathlib import Path

log = logging.getLogger("modelgear")

KEEP_DAYS = 30
SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY, updated REAL NOT NULL, state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, session TEXT, agent TEXT, kind TEXT,
    requested TEXT, sent TEXT, tier TEXT, reason TEXT, category TEXT, confidence REAL,
    status INTEGER, refused INTEGER, complete INTEGER, seconds REAL,
    input INTEGER, cache_write INTEGER, cache_read INTEGER, output INTEGER, provider TEXT
);
CREATE TABLE IF NOT EXISTS corrections (
    id TEXT PRIMARY KEY, at REAL NOT NULL, tier TEXT NOT NULL, was TEXT NOT NULL,
    category TEXT, embedding TEXT NOT NULL, vector BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS helper_runs (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, helper TEXT NOT NULL, edits INTEGER NOT NULL,
    status TEXT NOT NULL, seconds REAL, tokens INTEGER
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)
    db = sqlite3.connect(path, timeout=10, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.executescript(SCHEMA)
    have = {row["name"] for row in db.execute("PRAGMA table_info(requests)")}
    for name, kind in (("provider", "TEXT"), ("first", "REAL"), ("thinking", "INTEGER")):
        if name not in have:
            db.execute(f"ALTER TABLE requests ADD COLUMN {name} {kind}")
    return db


class Store:
    """Reads everything once at startup, then writes from its own thread.

    Requests never wait for the disk, and a broken database never breaks routing.
    """

    def __init__(self, path: Path) -> None:
        self.conversations: dict[str, dict] = {}
        self.corrections: list[sqlite3.Row] = []  # fingerprints of tasks the user corrected
        self.next_id = 1
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        try:
            db = connect(path)
            old = time.time() - KEEP_DAYS * 86400
            db.execute("DELETE FROM conversations WHERE updated < ?", (old,))
            db.execute("DELETE FROM requests WHERE at < ?", (old,))
            db.execute("DELETE FROM helper_runs WHERE at < ?", (old,))
            db.commit()
            for row in db.execute("SELECT id, state FROM conversations"):
                self.conversations[row["id"]] = json.loads(row["state"])
            self.corrections = db.execute("SELECT * FROM corrections ORDER BY at").fetchall()
            self.next_id = db.execute("SELECT coalesce(max(id), 0) + 1 FROM requests").fetchone()[0]
        except (sqlite3.Error, OSError, ValueError) as error:
            log.warning("history is off, %s cannot be used: %s", path, error)
            return
        self._thread = threading.Thread(target=self._write, args=(db,), daemon=True)
        self._thread.start()

    def new_id(self) -> int:
        self.next_id += 1
        return self.next_id - 1

    def save_conversation(self, key: str, state: dict) -> None:
        self._put(
            "INSERT OR REPLACE INTO conversations VALUES (?, ?, ?)",
            (key, time.time(), json.dumps(state)),
        )

    def save_request(self, row: dict) -> None:
        names = ", ".join(row)
        marks = ", ".join("?" * len(row))
        self._put(f"INSERT INTO requests ({names}) VALUES ({marks})", tuple(row.values()))  # noqa: S608 - fixed column names

    def save_correction(self, row: dict) -> None:
        names = ", ".join(row)
        marks = ", ".join("?" * len(row))
        sql = f"INSERT OR REPLACE INTO corrections ({names}) VALUES ({marks})"  # noqa: S608 - fixed column names
        self._put(sql, tuple(row.values()))

    def delete_correction(self, id: str) -> None:
        self._put("DELETE FROM corrections WHERE id = ?", (id,))

    def close(self) -> None:
        if self._thread:
            self._queue.put(None)
            self._thread.join(5)
            self._thread = None

    def _put(self, sql: str, values: tuple) -> None:
        if self._thread:
            self._queue.put((sql, values))

    def _write(self, db: sqlite3.Connection) -> None:
        while item := self._queue.get():
            try:
                with db:
                    db.execute(*item)
            except sqlite3.Error as error:
                log.warning("could not save history: %s", error)
        db.close()


def recent(path: Path, *, limit: int = 15, id: int | None = None) -> list[sqlite3.Row]:
    if not path.exists():
        return []
    db = connect(path)
    try:
        if id is not None:
            return db.execute("SELECT * FROM requests WHERE id = ?", (id,)).fetchall()
        rows = db.execute("SELECT * FROM requests ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return rows[::-1]
    finally:
        db.close()


def totals(path: Path, since: float) -> list[dict]:
    """How much each model handled, for the overview."""
    if not path.exists():
        return []
    db = connect(path)
    try:
        rows = db.execute(
            "SELECT tier, provider, sent, count(*) AS requests, sum(status != 200) AS failed,"
            " sum(input + cache_write + cache_read) AS input, sum(cache_read) AS cached,"
            " sum(output) AS output,"
            " avg(CASE WHEN status = 200 THEN seconds END) AS seconds"
            " FROM requests WHERE at > ? AND kind IS NOT 'keep-warm'"
            " GROUP BY tier, provider, sent ORDER BY requests DESC",
            (since,),
        )
        return [dict(row) for row in rows]
    finally:
        db.close()


def helper_runs(path: Path, limit: int = 20) -> list[dict]:
    """Recent tasks handed to helpers, newest first."""
    if not path.exists():
        return []
    db = connect(path)
    try:
        rows = db.execute("SELECT * FROM helper_runs ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]
    finally:
        db.close()
