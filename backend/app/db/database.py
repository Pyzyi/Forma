"""SQLite access with versioned migrations.

SQLite keeps the footprint tiny (no extra service on the NAS). All queries use
bound parameters; there is no string-built SQL anywhere in the code base.
"""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path

log = logging.getLogger(__name__)

MIGRATIONS: list[str] = [
    # 1 – initial schema
    """
    CREATE TABLE meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE app_user (
        id                  INTEGER PRIMARY KEY CHECK (id = 1),
        password_hash       TEXT    NOT NULL,
        created_at          INTEGER NOT NULL,
        password_changed_at INTEGER NOT NULL
    );
    CREATE TABLE sessions (
        token_hash  BLOB    PRIMARY KEY,
        csrf_token  TEXT    NOT NULL,
        created_at  INTEGER NOT NULL,
        last_seen   INTEGER NOT NULL,
        client_hint TEXT    NOT NULL DEFAULT ''
    );
    CREATE TABLE secrets (
        name       TEXT    PRIMARY KEY,
        value_enc  BLOB    NOT NULL,
        updated_at INTEGER NOT NULL
    );
    CREATE TABLE settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE profile (
        field      TEXT    PRIMARY KEY,
        value_enc  BLOB    NOT NULL,
        source     TEXT    NOT NULL,
        locked     INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL
    );
    CREATE TABLE daily_metrics (
        day         TEXT    PRIMARY KEY,
        payload_enc BLOB    NOT NULL,
        synced_at   INTEGER NOT NULL
    );
    CREATE TABLE activities (
        id          TEXT    PRIMARY KEY,
        source      TEXT    NOT NULL,
        start_ts    INTEGER NOT NULL,
        payload_enc BLOB    NOT NULL,
        linked_id   TEXT,
        updated_at  INTEGER NOT NULL
    );
    CREATE INDEX ix_activities_start ON activities(start_ts);
    CREATE TABLE body_measurements (
        id          TEXT    PRIMARY KEY,
        day         TEXT    NOT NULL,
        source      TEXT    NOT NULL,
        payload_enc BLOB    NOT NULL
    );
    CREATE INDEX ix_body_day ON body_measurements(day);
    CREATE TABLE exercise_templates (
        id          TEXT PRIMARY KEY,
        payload_enc BLOB NOT NULL
    );
    CREATE TABLE coach_messages (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        role        TEXT    NOT NULL CHECK (role IN ('user', 'assistant')),
        content_enc BLOB    NOT NULL,
        created_at  INTEGER NOT NULL
    );
    CREATE TABLE coach_briefs (
        day         TEXT    PRIMARY KEY,
        content_enc BLOB    NOT NULL,
        model       TEXT    NOT NULL,
        created_at  INTEGER NOT NULL
    );
    CREATE TABLE sync_state (
        source       TEXT PRIMARY KEY,
        last_success INTEGER,
        last_attempt INTEGER,
        last_error   TEXT,
        cursor       TEXT
    );
    CREATE TABLE audit_log (
        id     INTEGER PRIMARY KEY AUTOINCREMENT,
        ts     INTEGER NOT NULL,
        event  TEXT    NOT NULL,
        detail TEXT    NOT NULL DEFAULT ''
    );
    CREATE INDEX ix_audit_ts ON audit_log(ts);
    """,
    # 2: browsers of the owner that logged in successfully before. Only the
    # SHA-256 of the random device token is stored; it exempts the device from
    # the global brute-force ceilings but grants no access by itself.
    """
    CREATE TABLE trusted_devices (
        token_hash BLOB    PRIMARY KEY,
        created_at INTEGER NOT NULL,
        last_seen  INTEGER NOT NULL
    );
    -- Login tokens of the former unofficial Garmin client; the official
    -- Personal API replaced it and nothing reads them any more.
    DELETE FROM secrets WHERE name = 'garmin_tokens';
    """,
    # 3: course of a day (heart rate, Body Battery, HRV, step counts), one
    # encrypted record per day, and what the AI coach cost per day.
    """
    CREATE TABLE intraday (
        day         TEXT    PRIMARY KEY,
        payload_enc BLOB    NOT NULL,
        updated_at  INTEGER NOT NULL,
        complete    INTEGER NOT NULL DEFAULT 0,  -- nothing more to fetch for this day
        attempts    INTEGER NOT NULL DEFAULT 0   -- fetches that failed in part
    );
    CREATE TABLE ai_costs (
        day      TEXT    NOT NULL,
        kind     TEXT    NOT NULL,
        requests INTEGER NOT NULL,
        usd      REAL    NOT NULL,
        PRIMARY KEY (day, kind)
    );
    """,
    # 4: training routines from Hevy and the plan built from them (one row).
    """
    CREATE TABLE routines (
        id          TEXT    PRIMARY KEY,
        position    INTEGER NOT NULL,
        payload_enc BLOB    NOT NULL
    );
    CREATE TABLE training_plan (
        id          INTEGER PRIMARY KEY CHECK (id = 1),
        payload_enc BLOB    NOT NULL,
        updated_at  INTEGER NOT NULL
    );
    """,
    # 5: laboratory reports; the PDF is only stored if the user wants to keep it.
    """
    CREATE TABLE lab_reports (
        id          TEXT    PRIMARY KEY,
        day         TEXT    NOT NULL,
        payload_enc BLOB    NOT NULL
    );
    CREATE INDEX ix_lab_day ON lab_reports(day);
    CREATE TABLE lab_files (
        report_id   TEXT    PRIMARY KEY REFERENCES lab_reports(id) ON DELETE CASCADE,
        size        INTEGER NOT NULL,
        file_enc    BLOB    NOT NULL
    );
    """,
    # 6: imported food diary, one encrypted record per day. Garmin's daily summaries
    # now also yield the calories eaten: fetch the history once more.
    """
    CREATE TABLE nutrition_days (
        day         TEXT    PRIMARY KEY,
        payload_enc BLOB    NOT NULL
    );
    UPDATE sync_state SET cursor = NULL WHERE source = 'garmin';
    """,
]


class Database:
    """Thin wrapper that hands out configured connections.

    One connection per thread is cached; SQLite in WAL mode handles the
    concurrent readers of a single-user app without any pool.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._local = threading.local()
        self._write_lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15, check_same_thread=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA foreign_keys = ON")
        # Overwrite deleted content so erased health data does not linger in free pages.
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute("PRAGMA temp_store = MEMORY")
        return conn

    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._connect()
            self._local.conn = conn
        return conn

    @contextlib.contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """Serialised write transaction (commit on success, rollback on error)."""
        conn = self.conn()
        with self._write_lock:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.rollback()
                raise
            conn.commit()

    def migrate(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not self.path.exists():
            # Create the file with owner-only permissions before SQLite opens it.
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT, 0o600)
            os.close(fd)
        conn = self.conn()
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for index, script in enumerate(MIGRATIONS[version:], start=version + 1):
            with self._write_lock:
                conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {index};\nCOMMIT;")

    def checkpoint(self) -> None:
        """Move the write-ahead log into the database file and empty it.

        After deletions, so the old content disappears from both files
        (``secure_delete`` overwrites the freed pages); before shutdown, so the
        database file is complete on its own.
        """
        with self._write_lock:
            self._checkpoint()

    def _checkpoint(self) -> None:
        busy = self.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        if busy:
            log.warning("WAL checkpoint incomplete (database busy); the next one catches up")

    def vacuum(self) -> None:
        with self._write_lock:
            self.conn().execute("VACUUM")
            # Erased rows would otherwise survive as old frames in the -wal file.
            self._checkpoint()
