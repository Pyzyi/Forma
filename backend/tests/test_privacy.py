"""Data-subject rights (export, erasure) and encryption at rest."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.context import AppContext
from app.db.store import Store
from app.services.profile import HEALTH_FIELDS

from .conftest import PASSWORD, SETUP_CODE, Env, connect_all

HEVY_KEY = "0000-1111-2222-3333-4444"
OR_KEY = "sk-or-v1-abcdefghijklmnopqrstuvwxyz"


@pytest.fixture
def synced(client: TestClient, ctx: AppContext, auth: dict[str, str]) -> dict[str, str]:
    connect_all(client, auth)
    assert client.post("/api/connections/openrouter", json={"api_key": OR_KEY}, headers=auth).status_code == 200
    client.put(
        "/api/profile",
        json={"values": {"experience_level": "advanced", "goals": ["muscle"], "days_per_week": 4, "limitations": "PlaintextLimitation"}},
        headers=auth,
    )
    ctx.sync.backfill_days = 14  # keep the demo backfill short
    assert ctx.sync.run()
    assert ctx.sync.status.errors == {}
    return auth


def _db_bytes(env: Env) -> bytes:
    return b"".join(p.read_bytes() for p in sorted(env.data_dir.glob("forma.db*")))


def test_no_plaintext_health_data_or_secrets_on_disk(client: TestClient, ctx: AppContext, synced: dict[str, str], env: Env) -> None:
    # Sanity: data really exists.
    assert client.get("/api/training/sessions?days=14", headers=synced).json()["sessions"]
    raw = _db_bytes(env)
    for needle in (
        b"Bench Press",
        b"Krafttraining",
        b"strength_training",
        b'"resting_hr":',
        b'"last_night":',
        b'"weight_kg":',  # (the bare word is a profile field *name*, which is not health data)
        b"1994-05-17",
        b"PlaintextLimitation",
        b"chest",
        HEVY_KEY.encode(),
        OR_KEY.encode(),
        b'"demo"',
        PASSWORD.encode(),
    ):
        assert needle not in raw, needle


def test_files_are_owner_only(client: TestClient, synced: dict[str, str], env: Env) -> None:
    for path in [env.key_file, *env.data_dir.glob("forma.db*")]:
        assert path.stat().st_mode & 0o077 == 0, path


def test_export_requires_password(client: TestClient, synced: dict[str, str]) -> None:
    assert client.post("/api/privacy/export", json={"password": "wrong password"}, headers=synced).status_code == 403
    assert client.post("/api/privacy/export", json={"password": PASSWORD}).status_code == 403  # no CSRF
    r = client.post("/api/privacy/export", json={"password": PASSWORD}, headers=synced)
    assert r.status_code == 200
    assert r.headers["content-disposition"].startswith("attachment;")
    assert r.headers["cache-control"] == "no-store"
    data = json.loads(r.content)
    assert data["format"] == "forma-export-v1"
    assert data["activities"] and data["daily_metrics"]
    assert data["connections"] == {"garmin": True, "hevy": True, "openrouter": True}
    # Secrets are never part of an export.
    assert HEVY_KEY not in r.text and OR_KEY not in r.text and "demo" not in json.dumps(data["connections"])


def test_export_covers_every_table_with_personal_data(client: TestClient, ctx: AppContext, synced: dict[str, str]) -> None:
    ctx.store.set_brief("2026-01-02", {"headline": "Test"}, "mistralai/x")
    data = json.loads(client.post("/api/privacy/export", json={"password": PASSWORD}, headers=synced).content)
    table_to_key = {
        "profile": "profile",
        "settings": "settings",
        "daily_metrics": "daily_metrics",
        "activities": "activities",
        "intraday": "intraday",
        "ai_costs": "ai_costs",
        "body_measurements": "body_measurements",
        "exercise_templates": "exercise_templates",
        "routines": "routines",
        "training_plan": "training_plan",
        "lab_reports": "lab_reports",
        "nutrition_days": "nutrition",
        "lab_files": "lab_reports",  # size only; the PDF itself has its own download
        "coach_messages": "coach_messages",
        "coach_briefs": "coach_briefs",
        "sync_state": "sync_state",
        "audit_log": "audit_log",
        "secrets": "connections",  # presence only, never the values
    }
    # Not personal content: password hash, hashed session/device tokens, internal metadata.
    internal = {"app_user", "sessions", "trusted_devices", "meta"}
    tables = {r[0] for r in ctx.db.conn().execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
    assert tables == set(table_to_key) | internal, "new table: decide whether it belongs in the export"
    assert all(k in data for k in table_to_key.values())
    assert data["coach_briefs"][-1]["content"] == {"headline": "Test"}


def test_export_password_failures_are_throttled(client: TestClient, synced: dict[str, str]) -> None:
    for _ in range(5):
        client.post("/api/privacy/export", json={"password": "wrong password"}, headers=synced)
    assert client.post("/api/privacy/export", json={"password": PASSWORD}, headers=synced).status_code == 429


def test_erase_health(client: TestClient, ctx: AppContext, synced: dict[str, str]) -> None:
    assert client.post("/api/privacy/erase-health", json={"password": "nope nope"}, headers=synced).status_code == 403
    r = client.post("/api/privacy/erase-health", json={"password": PASSWORD}, headers=synced)
    assert r.status_code == 200
    conn = ctx.db.conn()
    for table in (
        "daily_metrics",
        "activities",
        "body_measurements",
        "coach_messages",
        "coach_briefs",
        "intraday",
        "lab_reports",
        "nutrition_days",
        "lab_files",
    ):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table  # noqa: S608
    # Account, connections and preferences survive; health fields of the profile do not.
    assert client.get("/api/dashboard", headers=synced).status_code == 200
    assert ctx.store.has_secret("hevy_api_key")
    fields = client.get("/api/profile", headers=synced).json()["fields"]
    assert fields["experience_level"]["value"] == "advanced"
    rows = set(ctx.store.get_profile())
    for f in HEALTH_FIELDS:
        assert f"manual:{f}" not in rows and f"sync:{f}" not in rows, f


def test_erase_health_refused_while_syncing(client: TestClient, ctx: AppContext, synced: dict[str, str]) -> None:
    with ctx.sync._lock:
        r = client.post("/api/privacy/erase-health", json={"password": PASSWORD}, headers=synced)
        assert client.post("/api/privacy/erase-all", json={"password": PASSWORD}, headers=synced).status_code == 409
    assert r.status_code == 409
    assert ctx.store.has_secret("hevy_api_key")  # nothing was deleted


def test_no_sync_can_start_during_erase(ctx: AppContext) -> None:
    with ctx.sync.paused() as ok:
        assert ok
        assert ctx.sync.run() is False


def test_erase_all_returns_to_setup(client: TestClient, ctx: AppContext, synced: dict[str, str], env: Env) -> None:
    old_key = env.key_file.read_bytes()
    r = client.post("/api/privacy/erase-all", json={"password": PASSWORD}, headers=synced)
    assert r.status_code == 200
    assert r.json() == {"ok": True, "key_rotated": True}
    state = client.get("/api/auth/state", headers=synced).json()
    assert state["has_user"] is False and state["authenticated"] is False and state["onboarding_complete"] is False
    assert client.get("/api/dashboard").status_code == 401
    conn = ctx.db.conn()
    for table in (
        "secrets",
        "profile",
        "activities",
        "daily_metrics",
        "sessions",
        "settings",
        "app_user",
        "audit_log",
        "lab_reports",
        "nutrition_days",
        "lab_files",
    ):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table  # noqa: S608
    # The master key was rotated: old backups of the database no longer match it.
    assert env.key_file.read_bytes() != old_key
    # A new owner can set the instance up again (setup code required again).
    assert client.post("/api/auth/setup", json={"setup_code": "WRONG", "password": PASSWORD}).status_code == 403
    assert client.post("/api/auth/setup", json={"setup_code": SETUP_CODE, "password": PASSWORD}).status_code == 200


def test_disconnect_removes_secret(client: TestClient, ctx: AppContext, synced: dict[str, str]) -> None:
    for name, secret in (("garmin", "garmin_api_key"), ("hevy", "hevy_api_key"), ("openrouter", "openrouter_api_key")):
        assert client.delete(f"/api/connections/{name}", headers=synced).status_code == 200
        assert not ctx.store.has_secret(secret)
    conns = client.get("/api/connections", headers=synced).json()
    assert not conns["garmin"]["connected"] and not conns["hevy"]["connected"] and not conns["openrouter"]["connected"]


def test_connection_errors(client: TestClient, auth: dict[str, str]) -> None:
    r = client.post("/api/connections/garmin", json={"api_key": "invalid-garmin-key-000"}, headers=auth)
    assert r.status_code == 400 and "abgelehnt" in r.json()["detail"]
    r = client.post("/api/connections/garmin", json={"api_key": "too-short"}, headers=auth)
    assert r.status_code == 422
    r = client.post("/api/connections/garmin", json={"api_key": "contains spaces and\nnewlines 123"}, headers=auth)
    assert r.status_code == 400 and "Format" in r.json()["detail"]
    # The old e-mail/password login no longer exists.
    r = client.post("/api/connections/garmin", json={"email": "user@example.org", "password": "x"}, headers=auth)
    assert r.status_code == 422
    assert client.post("/api/connections/garmin/mfa", json={"ticket": "t", "code": "123456"}, headers=auth).status_code in (404, 405)
    assert not client.get("/api/connections", headers=auth).json()["garmin"]["connected"]
    r = client.post("/api/connections/hevy", json={"api_key": "invalid-key-0000000"}, headers=auth)
    assert r.status_code == 400


def test_connect_rate_limit(client: TestClient, auth: dict[str, str]) -> None:
    codes = [client.post("/api/connections/hevy", json={"api_key": "invalid-key-0000000"}, headers=auth).status_code for _ in range(10)]
    assert codes[:8] == [400] * 8 and codes[8:] == [429, 429]


def test_audit_log_has_no_secrets(client: TestClient, synced: dict[str, str]) -> None:
    events = client.get("/api/privacy/audit", headers=synced).json()["events"]
    blob = json.dumps(events)
    assert "connection.hevy_connected" in blob
    assert HEVY_KEY not in blob and OR_KEY not in blob and PASSWORD not in blob


def test_key_file_is_outside_data_dir(env: Env) -> None:
    assert not Path(env.key_file).is_relative_to(env.data_dir)


@pytest.mark.parametrize("erase", ["erase_everything", "erase_health_data"])
def test_erased_ciphertext_does_not_linger_in_wal(store: Store, erase: str) -> None:
    # Regression: VACUUM alone left the old (still decryptable) frames in forma.db-wal.
    for i in range(200):
        store.upsert_daily(f"2024-01-{i % 28 + 1:02d}#{i}", {"steps": i, "pad": "x" * 500})
    blob = bytes(store.db.conn().execute("SELECT payload_enc FROM daily_metrics LIMIT 1").fetchone()[0])
    getattr(store, erase)()
    store.db.vacuum()
    raw = b"".join(p.read_bytes() for p in store.db.path.parent.glob(store.db.path.name + "*"))
    assert blob[:40] not in raw


def test_manual_sync_without_sources_explains_why(client: TestClient, auth: dict[str, str]) -> None:
    r = client.post("/api/sync", headers=auth)
    assert r.status_code == 409 and "Datenquelle" in r.json()["detail"]
