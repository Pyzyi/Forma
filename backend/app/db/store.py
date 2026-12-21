"""Typed data access with transparent encryption.

Every health-related value is encrypted before it touches the database. Only
technical keys (dates, timestamps, ids, source names) stay in plaintext so that
rows can be found without decrypting the whole table.
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import Any

from ..core.crypto import DecryptionError, KeyRing
from .database import Database

SECRET_NAMES = frozenset({"garmin_api_key", "hevy_api_key", "openrouter_api_key"})


def now() -> int:
    return int(time.time())


@dataclass(frozen=True)
class ProfileField:
    value: Any
    source: str
    locked: bool
    updated_at: int


@dataclass(frozen=True)
class Activity:
    id: str
    source: str
    start_ts: int
    payload: dict[str, Any]
    linked_id: str | None


class Store:
    def __init__(self, db: Database, keys: KeyRing) -> None:
        self.db = db
        self.keys = keys

    # -- meta / settings -------------------------------------------------
    def get_meta(self, key: str) -> str | None:
        row = self.db.conn().execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    # -- key verification ---------------------------------------------------
    _KEY_CHECK = b"forma-key-check-v1"

    def verify_master_key(self) -> None:
        """Refuse to start with a key that does not belong to this database.

        Without this check a lost or swapped key file would silently produce a
        new key, and every encrypted row would then fail to decrypt.
        """
        stored = self.get_meta("key_check")
        if stored is None:
            self.write_key_check()
            return
        try:
            ok = self.keys.secrets.decrypt(base64.b64decode(stored), "meta:key_check") == self._KEY_CHECK
        except (DecryptionError, ValueError):
            ok = False
        if not ok:
            raise RuntimeError(
                "Der Master-Schlüssel passt nicht zur Datenbank. Bitte die richtige Schlüsseldatei (/keys) wiederherstellen; "
                "Forma startet nicht, um keine Daten zu überschreiben."
            )

    def write_key_check(self) -> None:
        blob = self.keys.secrets.encrypt(self._KEY_CHECK, "meta:key_check")
        self.set_meta("key_check", base64.b64encode(blob).decode())

    def set_meta(self, key: str, value: str) -> None:
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def get_settings(self) -> dict[str, Any]:
        rows = self.db.conn().execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: json.loads(r["value"]) for r in rows}

    def set_settings(self, values: dict[str, Any]) -> None:
        with self.db.tx() as c:
            for key, value in values.items():
                c.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, json.dumps(value)),
                )

    # -- secrets ---------------------------------------------------------
    def set_secret(self, name: str, value: str) -> None:
        if name not in SECRET_NAMES:
            raise ValueError("unknown secret")
        blob = self.keys.secrets.encrypt_str(value, f"secret:{name}")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO secrets(name, value_enc, updated_at) VALUES(?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET value_enc = excluded.value_enc, "
                "updated_at = excluded.updated_at",
                (name, blob, now()),
            )

    def get_secret(self, name: str) -> str | None:
        row = self.db.conn().execute("SELECT value_enc FROM secrets WHERE name = ?", (name,)).fetchone()
        if row is None:
            return None
        return self.keys.secrets.decrypt_str(row["value_enc"], f"secret:{name}")

    def has_secret(self, name: str) -> bool:
        row = self.db.conn().execute("SELECT 1 FROM secrets WHERE name = ?", (name,)).fetchone()
        return row is not None

    def delete_secret(self, name: str) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM secrets WHERE name = ?", (name,))

    # -- profile ---------------------------------------------------------
    def get_profile(self) -> dict[str, ProfileField]:
        rows = self.db.conn().execute("SELECT field, value_enc, source, locked, updated_at FROM profile").fetchall()
        return {
            r["field"]: ProfileField(
                value=self.keys.data.decrypt_json(r["value_enc"], f"profile:{r['field']}"),
                source=r["source"],
                locked=bool(r["locked"]),
                updated_at=r["updated_at"],
            )
            for r in rows
        }

    def set_profile_field(self, field: str, value: Any, source: str, locked: bool) -> None:
        blob = self.keys.data.encrypt_json(value, f"profile:{field}")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO profile(field, value_enc, source, locked, updated_at) "
                "VALUES(?, ?, ?, ?, ?) ON CONFLICT(field) DO UPDATE SET "
                "value_enc = excluded.value_enc, source = excluded.source, "
                "locked = excluded.locked, updated_at = excluded.updated_at",
                (field, blob, source, int(locked), now()),
            )

    def delete_profile_field(self, field: str) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM profile WHERE field = ?", (field,))

    # -- daily metrics ---------------------------------------------------
    def upsert_daily(self, day: str, payload: dict[str, Any]) -> None:
        blob = self.keys.data.encrypt_json(payload, f"daily:{day}")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO daily_metrics(day, payload_enc, synced_at) VALUES(?, ?, ?) "
                "ON CONFLICT(day) DO UPDATE SET payload_enc = excluded.payload_enc, "
                "synced_at = excluded.synced_at",
                (day, blob, now()),
            )

    def get_daily_range(self, start: str, end: str) -> dict[str, dict[str, Any]]:
        rows = (
            self.db.conn()
            .execute(
                "SELECT day, payload_enc FROM daily_metrics WHERE day BETWEEN ? AND ? ORDER BY day",
                (start, end),
            )
            .fetchall()
        )
        return {r["day"]: self.keys.data.decrypt_json(r["payload_enc"], f"daily:{r['day']}") for r in rows}

    # -- activities ------------------------------------------------------
    def upsert_activity(self, activity_id: str, source: str, start_ts: int, payload: dict[str, Any]) -> None:
        blob = self.keys.data.encrypt_json(payload, f"activity:{activity_id}")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO activities(id, source, start_ts, payload_enc, updated_at) "
                "VALUES(?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "start_ts = excluded.start_ts, payload_enc = excluded.payload_enc, "
                "updated_at = excluded.updated_at",
                (activity_id, source, start_ts, blob, now()),
            )

    def delete_activity(self, activity_id: str) -> None:
        with self.db.tx() as c:
            c.execute("UPDATE activities SET linked_id = NULL WHERE linked_id = ?", (activity_id,))
            c.execute("DELETE FROM activities WHERE id = ?", (activity_id,))

    def set_activity_link(self, activity_id: str, linked_id: str | None) -> None:
        with self.db.tx() as c:
            c.execute("UPDATE activities SET linked_id = ? WHERE id = ?", (linked_id, activity_id))

    def get_activities(self, start_ts: int, end_ts: int, source: str | None = None) -> list[Activity]:
        sql = "SELECT id, source, start_ts, payload_enc, linked_id FROM activities WHERE start_ts BETWEEN ? AND ?"
        params: tuple[Any, ...] = (start_ts, end_ts)
        if source is not None:
            sql += " AND source = ?"
            params = (*params, source)
        rows = self.db.conn().execute(sql + " ORDER BY start_ts DESC", params).fetchall()
        return [self._activity(r) for r in rows]

    def get_activity(self, activity_id: str) -> Activity | None:
        row = (
            self.db.conn()
            .execute(
                "SELECT id, source, start_ts, payload_enc, linked_id FROM activities WHERE id = ?",
                (activity_id,),
            )
            .fetchone()
        )
        return self._activity(row) if row else None

    def _activity(self, r: Any) -> Activity:
        return Activity(
            id=r["id"],
            source=r["source"],
            start_ts=r["start_ts"],
            payload=self.keys.data.decrypt_json(r["payload_enc"], f"activity:{r['id']}"),
            linked_id=r["linked_id"],
        )

    # -- body measurements -----------------------------------------------
    def upsert_body(self, measurement_id: str, day: str, source: str, payload: dict[str, Any]) -> None:
        blob = self.keys.data.encrypt_json(payload, f"body:{measurement_id}")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO body_measurements(id, day, source, payload_enc) VALUES(?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET day = excluded.day, payload_enc = excluded.payload_enc",
                (measurement_id, day, source, blob),
            )

    def get_body_range(self, start: str, end: str) -> list[dict[str, Any]]:
        rows = (
            self.db.conn()
            .execute(
                "SELECT id, day, source, payload_enc FROM body_measurements WHERE day BETWEEN ? AND ? ORDER BY day",
                (start, end),
            )
            .fetchall()
        )
        result = []
        for r in rows:
            item = self.keys.data.decrypt_json(r["payload_enc"], f"body:{r['id']}")
            item.update(day=r["day"], source=r["source"])
            result.append(item)
        return result

    # -- exercise templates ----------------------------------------------
    def upsert_templates(self, templates: list[dict[str, Any]]) -> None:
        with self.db.tx() as c:
            for t in templates:
                blob = self.keys.data.encrypt_json(t, f"template:{t['id']}")
                c.execute(
                    "INSERT INTO exercise_templates(id, payload_enc) VALUES(?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET payload_enc = excluded.payload_enc",
                    (t["id"], blob),
                )

    def get_templates(self) -> dict[str, dict[str, Any]]:
        rows = self.db.conn().execute("SELECT id, payload_enc FROM exercise_templates").fetchall()
        return {r["id"]: self.keys.data.decrypt_json(r["payload_enc"], f"template:{r['id']}") for r in rows}

    # -- coach -----------------------------------------------------------
    def add_coach_message(self, role: str, content: str) -> int:
        ts = now()
        with self.db.tx() as c:
            cur = c.execute(
                "INSERT INTO coach_messages(role, content_enc, created_at) VALUES(?, ?, ?)",
                (role, b"", ts),
            )
            msg_id = int(cur.lastrowid or 0)
            blob = self.keys.data.encrypt_str(content, f"coach:{msg_id}")
            c.execute("UPDATE coach_messages SET content_enc = ? WHERE id = ?", (blob, msg_id))
        return msg_id

    def get_coach_messages(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = (
            self.db.conn()
            .execute(
                "SELECT id, role, content_enc, created_at FROM coach_messages ORDER BY id DESC LIMIT ?",
                (limit,),
            )
            .fetchall()
        )
        return [
            {
                "id": r["id"],
                "role": r["role"],
                "content": self.keys.data.decrypt_str(r["content_enc"], f"coach:{r['id']}"),
                "created_at": r["created_at"],
            }
            for r in reversed(rows)
        ]

    def clear_coach_messages(self) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM coach_messages")

    def set_brief(self, day: str, content: dict[str, Any], model: str) -> None:
        blob = self.keys.data.encrypt_json(content, f"brief:{day}")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO coach_briefs(day, content_enc, model, created_at) VALUES(?, ?, ?, ?) "
                "ON CONFLICT(day) DO UPDATE SET content_enc = excluded.content_enc, "
                "model = excluded.model, created_at = excluded.created_at",
                (day, blob, model, now()),
            )

    def get_brief(self, day: str) -> dict[str, Any] | None:
        row = self.db.conn().execute("SELECT content_enc, model, created_at FROM coach_briefs WHERE day = ?", (day,)).fetchone()
        if row is None:
            return None
        return {
            "content": self.keys.data.decrypt_json(row["content_enc"], f"brief:{day}"),
            "model": row["model"],
            "created_at": row["created_at"],
        }

    def get_all_briefs(self) -> list[dict[str, Any]]:
        rows = self.db.conn().execute("SELECT day, content_enc, model, created_at FROM coach_briefs ORDER BY day").fetchall()
        return [
            {
                "day": r["day"],
                "content": self.keys.data.decrypt_json(r["content_enc"], f"brief:{r['day']}"),
                "model": r["model"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # -- sync state ------------------------------------------------------
    def get_all_sync_state(self) -> dict[str, dict[str, Any]]:
        rows = self.db.conn().execute("SELECT source, last_success, last_attempt, last_error, cursor FROM sync_state").fetchall()
        return {r["source"]: {k: r[k] for k in ("last_success", "last_attempt", "last_error", "cursor")} for r in rows}

    def get_sync_state(self, source: str) -> dict[str, Any]:
        row = (
            self.db.conn()
            .execute(
                "SELECT last_success, last_attempt, last_error, cursor FROM sync_state WHERE source = ?",
                (source,),
            )
            .fetchone()
        )
        if row is None:
            return {"last_success": None, "last_attempt": None, "last_error": None, "cursor": None}
        return dict(row)

    def update_sync_state(self, source: str, **fields: Any) -> None:
        allowed = {"last_success", "last_attempt", "last_error", "cursor"}
        if not set(fields) <= allowed:
            raise ValueError("unknown sync_state field")
        current = self.get_sync_state(source)
        current.update(fields)
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO sync_state(source, last_success, last_attempt, last_error, cursor) "
                "VALUES(?, ?, ?, ?, ?) ON CONFLICT(source) DO UPDATE SET "
                "last_success = excluded.last_success, last_attempt = excluded.last_attempt, "
                "last_error = excluded.last_error, cursor = excluded.cursor",
                (source, current["last_success"], current["last_attempt"], current["last_error"], current["cursor"]),
            )

    def reset_sync_state(self, source: str) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM sync_state WHERE source = ?", (source,))

    # -- audit -----------------------------------------------------------
    def audit(self, event: str, detail: str = "") -> None:
        """Record a security-relevant event. Never pass health data or secrets."""
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO audit_log(ts, event, detail) VALUES(?, ?, ?)",
                (now(), event[:64], detail[:256]),
            )
            # Keep the log bounded (storage limitation, Art. 5(1)(e) GDPR).
            c.execute("DELETE FROM audit_log WHERE id NOT IN (SELECT id FROM audit_log ORDER BY id DESC LIMIT 2000)")

    def get_audit(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = self.db.conn().execute("SELECT ts, event, detail FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # -- retention / erasure ----------------------------------------------
    def purge_before(self, day: str, ts: int) -> int:
        with self.db.tx() as c:
            n = c.execute("DELETE FROM daily_metrics WHERE day < ?", (day,)).rowcount
            n += c.execute("DELETE FROM activities WHERE start_ts < ?", (ts,)).rowcount
            n += c.execute("DELETE FROM body_measurements WHERE day < ?", (day,)).rowcount
            n += c.execute("DELETE FROM coach_briefs WHERE day < ?", (day,)).rowcount
            n += c.execute("DELETE FROM coach_messages WHERE created_at < ?", (ts,)).rowcount
        return n

    def erase_health_data(self, profile_fields: tuple[str, ...] = ()) -> None:
        """Delete measurements, training, coach history and the given profile
        fields (both synced and manual values). Account, connections and
        preferences stay."""
        with self.db.tx() as c:
            for field in profile_fields:
                c.execute("DELETE FROM profile WHERE field IN (?, ?)", (f"sync:{field}", f"manual:{field}"))
            for table in (
                "daily_metrics",
                "activities",
                "body_measurements",
                "exercise_templates",
                "coach_messages",
                "coach_briefs",
                "sync_state",
            ):
                c.execute(f"DELETE FROM {table}")  # noqa: S608  # nosec B608 - constant table names

    def erase_everything(self) -> None:
        with self.db.tx() as c:
            for table in (
                "daily_metrics",
                "activities",
                "body_measurements",
                "exercise_templates",
                "coach_messages",
                "coach_briefs",
                "sync_state",
                "profile",
                "secrets",
                "settings",
                "sessions",
                "app_user",
                "meta",
                "audit_log",
            ):
                c.execute(f"DELETE FROM {table}")  # noqa: S608  # nosec B608 - constant table names
        self.db.vacuum()
