"""Shared fixtures: an isolated app instance per test (demo mode, temp data dir)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import connections
from app.context import AppContext
from app.core.crypto import KeyRing
from app.db.database import Database
from app.db.store import Store

SETUP_CODE = "TEST-SETUP-CODE"
PASSWORD = "correct horse battery staple"


@dataclass
class Env:
    data_dir: Path
    key_file: Path
    static_dir: Path


@pytest.fixture(autouse=True)
def _reset_module_state() -> Iterator[None]:
    """Module-level limiter/cache in the connections router would leak between tests."""
    connections._connect_limiter._hits.clear()
    connections._models_cache.update(at=0.0, models=[])
    yield
    connections._connect_limiter._hits.clear()
    connections._models_cache.update(at=0.0, models=[])


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    e = Env(data_dir=tmp_path / "data", key_file=tmp_path / "keys" / "master.key", static_dir=tmp_path / "static")
    for name in list(os.environ):
        if name.startswith("FORMA_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("FORMA_DATA_DIR", str(e.data_dir))
    monkeypatch.setenv("FORMA_KEY_FILE", str(e.key_file))
    monkeypatch.setenv("FORMA_DEMO", "true")
    monkeypatch.setenv("FORMA_SETUP_CODE", SETUP_CODE)
    monkeypatch.setenv("FORMA_STATIC_DIR", str(e.static_dir))
    monkeypatch.setenv("FORMA_LOG_LEVEL", "WARNING")
    return e


@pytest.fixture
def app(env: Env) -> FastAPI:
    from app.main import create_app

    return create_app()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url="http://localhost") as c:
        yield c


def ctx_of(client: TestClient) -> AppContext:
    ctx: AppContext = client.app.state.ctx  # type: ignore[attr-defined]
    return ctx


@pytest.fixture
def ctx(client: TestClient) -> AppContext:
    return ctx_of(client)


def do_setup(client: TestClient, password: str = PASSWORD) -> dict[str, str]:
    r = client.post("/api/auth/setup", json={"setup_code": SETUP_CODE, "password": password})
    assert r.status_code == 200, r.text
    return {"x-csrf-token": r.json()["csrf_token"]}


@pytest.fixture
def auth(client: TestClient) -> dict[str, str]:
    """CSRF header of a freshly created, logged-in account."""
    return do_setup(client)


DEMO_GARMIN_KEY = "demo-garmin-personal-api-key-0000"


def connect_all(client: TestClient, headers: dict[str, str]) -> None:
    assert client.post("/api/connections/garmin", json={"api_key": DEMO_GARMIN_KEY}, headers=headers).status_code == 200
    assert client.post("/api/connections/hevy", json={"api_key": "0000-1111-2222-3333-4444"}, headers=headers).status_code == 200


@pytest.fixture
def store(tmp_path: Path) -> Store:
    db = Database(tmp_path / "unit.db")
    db.migrate()
    return Store(db, KeyRing(os.urandom(32)))


@pytest.fixture(autouse=True)
def _fresh_model_info() -> None:
    from app.integrations import openrouter

    openrouter._effort_cache.clear()
