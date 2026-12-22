"""Typed data access with transparent encryption.

Every health-related value is encrypted before it touches the database. Only
technical keys (dates, timestamps, ids, source names) stay in plaintext so that
rows can be found without decrypting the whole table.
"""

from __future__ import annotations

import base64
import json
import logging
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from ..core.crypto import DecryptionError, KeyRing
from .database import Database

log = logging.getLogger(__name__)

# (table, key column, encrypted column, associated-data prefix)
_ENCRYPTED = (
    ("profile", "field", "value_enc", "profile"),
    ("daily_metrics", "day", "payload_enc", "daily"),
    ("intraday", "day", "payload_enc", "intraday"),
    ("activities", "id", "payload_enc", "activity"),
    ("body_measurements", "id", "payload_enc", "body"),
    ("exercise_templates", "id", "payload_enc", "template"),
    ("routines", "id", "payload_enc", "routine"),
    ("training_plan", "id", "payload_enc", "plan"),
    ("lab_reports", "id", "payload_enc", "lab"),
    ("nutrition_days", "day", "payload_enc", "nutrition"),
    ("coach_messages", "id", "content_enc", "coach"),
    ("coach_briefs", "day", "content_enc", "brief"),
)

SECRET_NAMES = frozenset({"garmin_api_key", "hevy_api_key", "openrouter_api_key"})

# Audit-log retention (see Store.audit).
AUDIT_ROUTINE_EVENTS = (
    "sync.manual",
    "profile.updated",
    "settings.updated",
    "plan.updated",
    "plan.deleted",
    "retention.purge",
    "body.saved",
    "body.deleted",
    "labs.read",
    "labs.saved",
    "nutrition.imported",
)
AUDIT_KEEP_ROUTINE = 300
AUDIT_KEEP_FAILURES = 500
AUDIT_KEEP_SECURITY = 2000
AUDIT_KEEP_TOTAL = AUDIT_KEEP_ROUTINE + AUDIT_KEEP_FAILURES + AUDIT_KEEP_SECURITY
AUDIT_MAX_AGE_S = 365 * 86400
_AUDIT_ROUTINE = "event IN (SELECT value FROM json_each(?1))"
_AUDIT_FAILURE = "(event LIKE '%\\_failed' ESCAPE '\\' OR event LIKE '%\\_rejected' ESCAPE '\\')"
_AUDIT_CLASSES = (
    (_AUDIT_ROUTINE, AUDIT_KEEP_ROUTINE),
    (f"NOT {_AUDIT_ROUTINE} AND {_AUDIT_FAILURE}", AUDIT_KEEP_FAILURES),
    (f"NOT {_AUDIT_ROUTINE} AND NOT {_AUDIT_FAILURE}", AUDIT_KEEP_SECURITY),
)
# Constant SQL built once from the fixed fragments above (no user input).
_AUDIT_PRUNE = tuple(
    (f"DELETE FROM audit_log WHERE {w} AND id NOT IN (SELECT id FROM audit_log WHERE {w} ORDER BY id DESC LIMIT ?2)", keep)  # noqa: S608  # nosec B608
    for w, keep in _AUDIT_CLASSES
)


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
        self.db.checkpoint()

    # -- reading encrypted rows ---------------------------------------------
    def _open(self, rows: Iterable[Any], table: str, key: str, column: str, prefix: str) -> Iterator[tuple[Any, Any]]:
        """(row, decrypted value) pairs. A damaged row is reported and skipped,
        so it cannot take every view and the export down with it; the next sync
        that delivers this record replaces it."""
        for r in rows:
            try:
                yield r, self.keys.data.decrypt_json(r[column], f"{prefix}:{r[key]}")
            except (DecryptionError, ValueError):
                log.error("Unreadable record skipped: %s %s", table, r[key])

    def damaged_records(self) -> list[dict[str, str]]:
        """Every encrypted record that cannot be read (listed in the export)."""
        out = []
        for table, key, column, prefix in _ENCRYPTED:
            sql = f"SELECT {key}, {column} FROM {table}"  # noqa: S608  # nosec B608 - constant names
            rows = self.db.conn().execute(sql).fetchall()
            readable = {r[key] for r, _ in self._open(rows, table, key, column, prefix)}
            out += [{"table": table, "id": str(r[key])} for r in rows if r[key] not in readable]
        for r in self.db.conn().execute("SELECT report_id FROM lab_files").fetchall():  # one at a time: they are large
            try:
                self.get_lab_file(r["report_id"])
            except DecryptionError:
                out.append({"table": "lab_files", "id": r["report_id"]})
        return out

    # -- profile ---------------------------------------------------------
    def get_profile(self) -> dict[str, ProfileField]:
        rows = self.db.conn().execute("SELECT field, value_enc, source, locked, updated_at FROM profile").fetchall()
        return {
            r["field"]: ProfileField(
                value=value,
                source=r["source"],
                locked=bool(r["locked"]),
                updated_at=r["updated_at"],
            )
            for r, value in self._open(rows, "profile", "field", "value_enc", "profile")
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
            removed = c.execute("DELETE FROM profile WHERE field = ?", (field,)).rowcount
        if removed:
            self.db.checkpoint()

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
        return {r["day"]: value for r, value in self._open(rows, "daily_metrics", "day", "payload_enc", "daily")}

    # -- course of a day ---------------------------------------------------
    def upsert_intraday(self, day: str, payload: dict[str, Any], *, complete: bool = False, again: bool = False) -> None:
        """``again``: something is missing, the day is due at the next full sync."""
        blob = self.keys.data.encrypt_json(payload, f"intraday:{day}")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO intraday(day, payload_enc, updated_at, complete) VALUES(?, ?, ?, ?) "
                "ON CONFLICT(day) DO UPDATE SET payload_enc = excluded.payload_enc, updated_at = excluded.updated_at, "
                "complete = excluded.complete, attempts = CASE WHEN excluded.complete THEN 0 ELSE attempts END",
                (day, blob, 0 if again else now(), int(complete)),
            )

    def count_intraday_failures(self, days: list[str]) -> None:
        with self.db.tx() as c:
            c.executemany("UPDATE intraday SET attempts = attempts + 1, updated_at = ? WHERE day = ?", [(now(), d) for d in days])

    def intraday_status(self, start: str) -> dict[str, tuple[bool, int, int]]:
        """day → (complete, failed attempts, last update) from ``start`` on."""
        rows = self.db.conn().execute("SELECT day, complete, attempts, updated_at FROM intraday WHERE day >= ?", (start,)).fetchall()
        return {r["day"]: (bool(r["complete"]), r["attempts"], r["updated_at"]) for r in rows}

    def reopen_intraday(self) -> None:
        """Ask for every day again (new key: it may give access to more)."""
        with self.db.tx() as c:
            c.execute("UPDATE intraday SET complete = 0, attempts = 0, updated_at = 0")

    def get_intraday_range(self, start: str, end: str) -> dict[str, dict[str, Any]]:
        rows = (
            self.db.conn().execute("SELECT day, payload_enc FROM intraday WHERE day BETWEEN ? AND ? ORDER BY day", (start, end)).fetchall()
        )
        return {r["day"]: value for r, value in self._open(rows, "intraday", "day", "payload_enc", "intraday")}

    def get_intraday(self, day: str) -> dict[str, Any]:
        return self.get_intraday_range(day, day).get(day, {})

    # -- AI costs ------------------------------------------------------------
    def add_ai_cost(self, day: str, kind: str, usd: float) -> None:
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO ai_costs(day, kind, requests, usd) VALUES(?, ?, 1, ?) "
                "ON CONFLICT(day, kind) DO UPDATE SET requests = requests + 1, usd = usd + excluded.usd",
                (day, kind, usd),
            )

    def get_ai_costs(self, start: str) -> list[dict[str, Any]]:
        rows = (
            self.db.conn().execute("SELECT day, kind, requests, usd FROM ai_costs WHERE day >= ? ORDER BY day, kind", (start,)).fetchall()
        )
        return [dict(r) for r in rows]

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
        return self._activities(rows)

    def get_activity(self, activity_id: str) -> Activity | None:
        row = (
            self.db.conn()
            .execute(
                "SELECT id, source, start_ts, payload_enc, linked_id FROM activities WHERE id = ?",
                (activity_id,),
            )
            .fetchone()
        )
        return next(iter(self._activities([row])), None) if row else None

    def _activities(self, rows: Iterable[Any]) -> list[Activity]:
        return [
            Activity(id=r["id"], source=r["source"], start_ts=r["start_ts"], payload=payload, linked_id=r["linked_id"])
            for r, payload in self._open(rows, "activities", "id", "payload_enc", "activity")
        ]

    # -- body measurements -----------------------------------------------
    def upsert_body(self, measurement_id: str | None, day: str, source: str, payload: dict[str, Any]) -> None:
        """``measurement_id`` None: the source gave none, derive a stable one from the values."""
        if measurement_id is None:
            # Values added in 0.4.0 stay out, otherwise known weigh-ins would get a second id.
            basis = {k: v for k, v in payload.items() if k not in ("water_percent", "muscle_mass_kg", "visceral_fat")}
            measurement_id = f"{source}:{day}:h{self.keys.row_id(json.dumps([day, basis], sort_keys=True))}"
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
                "SELECT id, day, source, payload_enc FROM body_measurements WHERE day BETWEEN ? AND ? ORDER BY day, id",
                (start, end),
            )
            .fetchall()
        )
        result = []
        for r, item in self._open(rows, "body_measurements", "id", "payload_enc", "body"):
            item.update(day=r["day"], source=r["source"])
            if r["source"] == "manual":
                item["id"] = r["id"]
            result.append(item)
        return result

    def delete_manual_body(self, measurement_id: str) -> bool:
        """Only own entries: synced ones would come back with the next sync."""
        with self.db.tx() as c:
            gone = c.execute("DELETE FROM body_measurements WHERE id = ? AND source = 'manual'", (measurement_id,)).rowcount > 0
        if gone:
            self.db.checkpoint()
        return gone

    def has_manual_body(self, measurement_id: str) -> bool:
        sql = "SELECT 1 FROM body_measurements WHERE id = ? AND source = 'manual'"
        return self.db.conn().execute(sql, (measurement_id,)).fetchone() is not None

    def count_manual_body(self) -> int:
        return int(self.db.conn().execute("SELECT COUNT(*) FROM body_measurements WHERE source = 'manual'").fetchone()[0])

    # -- laboratory reports ----------------------------------------------
    def set_lab_report(self, report_id: str, day: str, payload: dict[str, Any]) -> None:
        blob = self.keys.data.encrypt_json(payload, f"lab:{report_id}")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO lab_reports(id, day, payload_enc) VALUES(?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET day = excluded.day, payload_enc = excluded.payload_enc",
                (report_id, day, blob),
            )

    def has_lab_report(self, report_id: str) -> bool:
        return self.db.conn().execute("SELECT 1 FROM lab_reports WHERE id = ?", (report_id,)).fetchone() is not None

    def count_lab_reports(self) -> int:
        return int(self.db.conn().execute("SELECT COUNT(*) FROM lab_reports").fetchone()[0])

    def get_lab_reports(self) -> list[dict[str, Any]]:
        """Oldest first; ``file_size`` is None unless the PDF was kept."""
        rows = (
            self.db.conn()
            .execute(
                "SELECT r.id, r.day, r.payload_enc, f.size FROM lab_reports r LEFT JOIN lab_files f ON f.report_id = r.id ORDER BY r.day, r.id"
            )
            .fetchall()
        )
        return [
            {"id": r["id"], "day": r["day"], "file_size": r["size"], **payload}
            for r, payload in self._open(rows, "lab_reports", "id", "payload_enc", "lab")
        ]

    def delete_lab_report(self, report_id: str) -> bool:
        with self.db.tx() as c:
            c.execute("DELETE FROM lab_files WHERE report_id = ?", (report_id,))
            n = c.execute("DELETE FROM lab_reports WHERE id = ?", (report_id,)).rowcount
        self.db.checkpoint()
        return n > 0

    def set_lab_file(self, report_id: str, pdf: bytes) -> None:
        blob = self.keys.data.encrypt(pdf, f"labfile:{report_id}")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO lab_files(report_id, size, file_enc) VALUES(?, ?, ?) "
                "ON CONFLICT(report_id) DO UPDATE SET size = excluded.size, file_enc = excluded.file_enc",
                (report_id, len(pdf), blob),
            )

    def lab_files_size(self, without: str) -> int:
        """Bytes of all kept PDFs except the one of report ``without``."""
        sql = "SELECT COALESCE(SUM(size), 0) FROM lab_files WHERE report_id != ?"
        return int(self.db.conn().execute(sql, (without,)).fetchone()[0])

    def get_lab_file(self, report_id: str) -> bytes | None:
        row = self.db.conn().execute("SELECT file_enc FROM lab_files WHERE report_id = ?", (report_id,)).fetchone()
        return self.keys.data.decrypt(row["file_enc"], f"labfile:{report_id}") if row else None

    def delete_lab_file(self, report_id: str) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM lab_files WHERE report_id = ?", (report_id,))
        self.db.checkpoint()

    # -- nutrition ----------------------------------------------------------
    def replace_nutrition(self, days: dict[str, dict[str, Any]], complete: bool = True) -> None:
        """An export is complete for its period: what it no longer contains is gone.
        Not so if some of its rows were unreadable; then only the given days change."""
        blobs = [(d, self.keys.data.encrypt_json(x, f"nutrition:{d}")) for d, x in days.items()]
        with self.db.tx() as c:
            if complete:
                c.execute("DELETE FROM nutrition_days WHERE day BETWEEN ? AND ?", (min(days), max(days)))
            c.executemany("INSERT OR REPLACE INTO nutrition_days(day, payload_enc) VALUES(?, ?)", blobs)
        self.db.checkpoint()

    def get_nutrition_range(self, start: str, end: str) -> dict[str, dict[str, Any]]:
        rows = self.db.conn().execute("SELECT day, payload_enc FROM nutrition_days WHERE day BETWEEN ? AND ? ORDER BY day", (start, end))
        return {r["day"]: x for r, x in self._open(rows.fetchall(), "nutrition_days", "day", "payload_enc", "nutrition")}

    def nutrition_span(self) -> dict[str, Any] | None:
        row = self.db.conn().execute("SELECT MIN(day) AS first, MAX(day) AS last, COUNT(*) AS days FROM nutrition_days").fetchone()
        return dict(row) if row["days"] else None

    def delete_nutrition(self) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM nutrition_days")
        self.db.checkpoint()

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
        return {r["id"]: value for r, value in self._open(rows, "exercise_templates", "id", "payload_enc", "template")}

    # -- routines and training plan ----------------------------------------
    def replace_routines(self, routines: list[dict[str, Any]]) -> None:
        """Store exactly these routines, in this order; anything else is gone in Hevy."""
        stored = self.db.conn().execute("SELECT COUNT(*) FROM routines").fetchone()[0]
        if stored == len(routines) and self.get_routines() == routines:
            return  # nothing to rewrite (the usual case, every few minutes)
        with self.db.tx() as c:
            c.execute("DELETE FROM routines")
            c.executemany(
                "INSERT INTO routines(id, position, payload_enc) VALUES(?, ?, ?)",
                [(r["id"], i, self.keys.data.encrypt_json(r, f"routine:{r['id']}")) for i, r in enumerate(routines)],
            )

    def get_routines(self) -> list[dict[str, Any]]:
        rows = self.db.conn().execute("SELECT id, payload_enc FROM routines ORDER BY position").fetchall()
        return [value for _, value in self._open(rows, "routines", "id", "payload_enc", "routine")]

    def set_plan(self, plan: dict[str, Any]) -> None:
        blob = self.keys.data.encrypt_json(plan, "plan:1")
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO training_plan(id, payload_enc, updated_at) VALUES(1, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload_enc = excluded.payload_enc, updated_at = excluded.updated_at",
                (blob, now()),
            )

    def get_plan(self) -> dict[str, Any] | None:
        rows = self.db.conn().execute("SELECT id, payload_enc FROM training_plan").fetchall()
        return next((value for _, value in self._open(rows, "training_plan", "id", "payload_enc", "plan")), None)

    def delete_plan(self) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM training_plan")
        self.db.checkpoint()

    # -- coach -----------------------------------------------------------
    def add_coach_message(self, role: str, content: str) -> int:
        ts = now()
        with self.db.tx() as c:
            cur = c.execute(
                "INSERT INTO coach_messages(role, content_enc, created_at) VALUES(?, ?, ?)",
                (role, b"", ts),
            )
            msg_id = int(cur.lastrowid or 0)
            blob = self.keys.data.encrypt_json(content, f"coach:{msg_id}")
            c.execute("UPDATE coach_messages SET content_enc = ? WHERE id = ?", (blob, msg_id))
        return msg_id

    def last_coach_message_id(self) -> int:
        return int(self.db.conn().execute("SELECT COALESCE(MAX(id), 0) FROM coach_messages").fetchone()[0])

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
                "content": content,
                "created_at": r["created_at"],
            }
            for r, content in self._open(reversed(rows), "coach_messages", "id", "content_enc", "coach")
        ]

    def clear_coach_messages(self) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM coach_messages")
        self.db.checkpoint()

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
        row = self.db.conn().execute("SELECT day, content_enc, model, created_at FROM coach_briefs WHERE day = ?", (day,)).fetchone()
        for r, content in self._open([row] if row else [], "coach_briefs", "day", "content_enc", "brief"):
            return {"content": content, "model": r["model"], "created_at": r["created_at"]}
        return None

    def get_all_briefs(self) -> list[dict[str, Any]]:
        rows = self.db.conn().execute("SELECT day, content_enc, model, created_at FROM coach_briefs ORDER BY day").fetchall()
        return [
            {
                "day": r["day"],
                "content": content,
                "model": r["model"],
                "created_at": r["created_at"],
            }
            for r, content in self._open(rows, "coach_briefs", "day", "content_enc", "brief")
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
            # Keep the log bounded (storage limitation, Art. 5(1)(e) GDPR), per class:
            # routine events and failed attempts have their own caps, so neither
            # can push security events (logins, connections, consent, export,
            # erasure) out of the log.
            routine = json.dumps(AUDIT_ROUTINE_EVENTS)
            for sql, keep in _AUDIT_PRUNE:
                c.execute(sql, (routine, keep))
            c.execute("DELETE FROM audit_log WHERE ts < ?", (now() - AUDIT_MAX_AGE_S,))

    def get_audit(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = self.db.conn().execute("SELECT ts, event, detail FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # -- retention / erasure ----------------------------------------------
    def purge_intraday_before(self, day: str) -> int:
        """Courses have their own, shorter limit; returns the number of removed days."""
        with self.db.tx() as c:
            n = c.execute("DELETE FROM intraday WHERE day < ?", (day,)).rowcount
        if n:
            self.db.checkpoint()
        return n

    def purge_before(self, day: str, ts: int) -> int:
        """Synced data and coach history. What the user entered or uploaded (own
        measurements, laboratory reports, nutrition) cannot be fetched again and stays until they delete it."""
        with self.db.tx() as c:
            n = c.execute("DELETE FROM daily_metrics WHERE day < ?", (day,)).rowcount
            n += c.execute("DELETE FROM activities WHERE start_ts < ?", (ts,)).rowcount
            n += c.execute("DELETE FROM body_measurements WHERE day < ? AND source != 'manual'", (day,)).rowcount
            n += c.execute("DELETE FROM coach_briefs WHERE day < ?", (day,)).rowcount
            n += c.execute("DELETE FROM coach_messages WHERE created_at < ?", (ts,)).rowcount
            c.execute("DELETE FROM ai_costs WHERE day < ?", (day,))
        if n:
            self.db.checkpoint()
        return n

    def _erase_lab_files(self) -> None:
        """One by one: deleting them together would need as much free disk space
        again (write-ahead log) and could fail on a full disk."""
        for row in self.db.conn().execute("SELECT report_id FROM lab_files").fetchall():
            self.delete_lab_file(row["report_id"])

    def erase_health_data(self, profile_fields: tuple[str, ...] = ()) -> None:
        """Delete measurements, training, coach history and the given profile
        fields (both synced and manual values). Account, connections and
        preferences stay."""
        self._erase_lab_files()
        with self.db.tx() as c:
            for field in profile_fields:
                c.execute("DELETE FROM profile WHERE field IN (?, ?)", (f"sync:{field}", f"manual:{field}"))
            for table in (
                "daily_metrics",
                "intraday",
                "activities",
                "body_measurements",
                "exercise_templates",
                "routines",
                "training_plan",
                "lab_files",
                "lab_reports",
                "nutrition_days",
                "coach_messages",
                "coach_briefs",
                "sync_state",
            ):
                c.execute(f"DELETE FROM {table}")  # noqa: S608  # nosec B608 - constant table names

    def erase_everything(self) -> None:
        self._erase_lab_files()
        with self.db.tx() as c:
            for table in (
                "daily_metrics",
                "intraday",
                "activities",
                "body_measurements",
                "exercise_templates",
                "routines",
                "training_plan",
                "lab_files",
                "lab_reports",
                "nutrition_days",
                "coach_messages",
                "coach_briefs",
                "sync_state",
                "profile",
                "secrets",
                "settings",
                "sessions",
                "trusted_devices",
                "ai_costs",
                "app_user",
                "meta",
                "audit_log",
            ):
                c.execute(f"DELETE FROM {table}")  # noqa: S608  # nosec B608 - constant table names
            c.execute("DELETE FROM sqlite_sequence")  # counters would tell how much there was
        self.db.vacuum()
