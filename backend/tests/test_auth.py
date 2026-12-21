from __future__ import annotations

import re
from collections.abc import Iterator, Sequence

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import BaseRoute

from app.api.deps import SESSION_COOKIE
from app.context import AppContext
from app.core.auth import LoginThrottle, SetupCode, validate_password_policy, verify_password

from .conftest import PASSWORD, SETUP_CODE, do_setup

PUBLIC_POST = {"/api/auth/setup", "/api/auth/login"}


def _state(client: TestClient) -> dict[str, object]:
    data: dict[str, object] = client.get("/api/auth/state").json()
    return data


def test_fresh_instance_state(client: TestClient) -> None:
    st = _state(client)
    assert st == {"has_user": False, "authenticated": False, "onboarding_complete": False, "csrf_token": None, "demo": True}


def test_setup_wrong_code_rejected(client: TestClient) -> None:
    r = client.post("/api/auth/setup", json={"setup_code": "WRONG-CODE", "password": PASSWORD})
    assert r.status_code == 403
    assert _state(client)["has_user"] is False


def test_setup_code_is_case_insensitive(client: TestClient) -> None:
    r = client.post("/api/auth/setup", json={"setup_code": f"  {SETUP_CODE.lower()} ", "password": PASSWORD})
    assert r.status_code == 200


def test_lowercase_preset_setup_code_matches() -> None:
    # Regression: a preset from FORMA_SETUP_CODE in lower case could never match.
    code = SetupCode("abc-123")
    assert code.matches("ABC-123")
    assert code.matches("abc-123")
    assert not code.matches("abc-124")


def test_generated_setup_code_format() -> None:
    code = SetupCode(None)
    assert re.fullmatch(r"[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}", code._code)


def test_setup_then_second_setup_rejected(client: TestClient) -> None:
    headers = do_setup(client)
    st = _state(client)
    assert st["has_user"] is True and st["authenticated"] is True
    assert st["csrf_token"] == headers["x-csrf-token"]
    r = client.post("/api/auth/setup", json={"setup_code": SETUP_CODE, "password": "another long passphrase"})
    assert r.status_code == 409


def test_session_cookie_flags(client: TestClient) -> None:
    r = client.post("/api/auth/setup", json={"setup_code": SETUP_CODE, "password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert "path=/" in cookie


@pytest.mark.parametrize("password", ["short", "aaaaaaaaaaaaaaaa", "abababababababab", "x" * 257])
def test_password_policy_rejects(password: str) -> None:
    with pytest.raises(ValueError):
        validate_password_policy(password)


def test_password_policy_accepts() -> None:
    validate_password_policy(PASSWORD)


def test_setup_weak_password_rejected(client: TestClient) -> None:
    r = client.post("/api/auth/setup", json={"setup_code": SETUP_CODE, "password": "aaaaaaaaaaaaaaaa"})
    assert r.status_code == 422
    assert _state(client)["has_user"] is False


def test_verify_password_without_user_and_overlong() -> None:
    assert verify_password(None, "anything") is False
    assert verify_password("not-a-hash", "anything") is False
    assert verify_password(None, "x" * 1000) is False


def test_login_logout_cycle(client: TestClient) -> None:
    headers = do_setup(client)
    r = client.post("/api/auth/logout", headers=headers)
    assert r.status_code == 200
    assert _state(client)["authenticated"] is False
    assert client.get("/api/dashboard").status_code == 401

    assert client.post("/api/auth/login", json={"password": "wrong password!"}).status_code == 401
    r = client.post("/api/auth/login", json={"password": PASSWORD})
    assert r.status_code == 200
    new_headers = {"x-csrf-token": r.json()["csrf_token"]}
    assert new_headers != headers
    assert client.get("/api/dashboard").status_code == 200


def test_login_revokes_previous_session(client: TestClient, ctx: AppContext) -> None:
    do_setup(client)
    old_token = client.cookies.get(SESSION_COOKIE)
    assert old_token
    client.post("/api/auth/login", json={"password": PASSWORD})
    assert ctx.sessions.validate(old_token) is None


def test_old_csrf_token_invalid_after_relogin(client: TestClient) -> None:
    headers = do_setup(client)
    client.post("/api/auth/login", json={"password": PASSWORD})
    assert client.post("/api/sync", headers=headers).status_code == 403


def test_password_change(client: TestClient) -> None:
    headers = do_setup(client)
    r = client.post("/api/auth/password", json={"current_password": "nope", "new_password": "new long passphrase 1"}, headers=headers)
    assert r.status_code == 403
    r = client.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": "aaaaaaaaaaaaaaa"}, headers=headers)
    assert r.status_code == 422
    r = client.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": "new long passphrase 1"}, headers=headers)
    assert r.status_code == 200
    client.post("/api/auth/logout", headers=headers)
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "new long passphrase 1"}).status_code == 200


def _api_routes(routes: Sequence[BaseRoute]) -> Iterator[APIRoute]:
    """All APIRoutes, also those nested in included routers (newer FastAPI wraps them)."""
    for route in routes:
        nested = getattr(route, "original_router", None)
        if nested is not None:
            yield from _api_routes(nested.routes)
        elif isinstance(route, APIRoute):
            yield route


def _state_changing_api_routes(app: FastAPI) -> list[tuple[str, str]]:
    out = []
    for route in _api_routes(app.routes):
        if not route.path.startswith("/api/") or "{_path" in route.path:
            continue
        for method in (route.methods or set()) - {"GET", "HEAD", "OPTIONS"}:
            path = route.path.replace("{session_id}", "hevy:abc")
            out.append((method, path))
    return out


def test_route_enumeration_is_not_empty(app: FastAPI) -> None:
    routes = _state_changing_api_routes(app)
    assert len(routes) >= 15
    assert ("POST", "/api/privacy/erase-all") in routes


def test_every_state_changing_route_requires_session(client: TestClient, app: FastAPI) -> None:
    do_setup(client)
    client.cookies.clear()
    for method, path in _state_changing_api_routes(app):
        if path in PUBLIC_POST:
            continue
        r = client.request(method, path, json={})
        assert r.status_code == 401, (method, path, r.status_code)


def test_every_state_changing_route_requires_csrf(client: TestClient, app: FastAPI) -> None:
    headers = do_setup(client)
    for method, path in _state_changing_api_routes(app):
        if path in PUBLIC_POST:
            continue
        for bad in ({}, {"x-csrf-token": "forged"}, {"x-csrf-token": ""}):
            r = client.request(method, path, json={}, headers=bad)
            assert r.status_code == 403, (method, path, bad, r.status_code)
    # Sanity: the real token still works afterwards.
    assert client.delete("/api/coach/messages", headers=headers).status_code == 200


def test_get_routes_require_session(client: TestClient, app: FastAPI) -> None:
    open_get = {"/api/auth/state"}
    for route in _api_routes(app.routes):
        if not route.path.startswith("/api/") or "{_path" in route.path:
            continue
        if "GET" in (route.methods or set()) and route.path not in open_get:
            path = route.path.replace("{session_id}", "hevy:abc")
            assert client.get(path).status_code == 401, path


def test_unknown_api_path_is_404(client: TestClient) -> None:
    assert client.get("/api/does-not-exist").status_code == 404
    assert client.post("/api/does/not/exist").status_code == 404


def test_login_throttling(client: TestClient) -> None:
    do_setup(client)
    for _ in range(LoginThrottle.FREE_ATTEMPTS):
        assert client.post("/api/auth/login", json={"password": "wrong password!"}).status_code == 401
    r = client.post("/api/auth/login", json={"password": PASSWORD})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1


def test_setup_code_throttling(client: TestClient) -> None:
    for _ in range(LoginThrottle.FREE_ATTEMPTS):
        assert client.post("/api/auth/setup", json={"setup_code": "WRONG", "password": PASSWORD}).status_code == 403
    r = client.post("/api/auth/setup", json={"setup_code": SETUP_CODE, "password": PASSWORD})
    assert r.status_code == 429


def test_throttle_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr("app.core.auth.time.monotonic", lambda: clock[0])
    t = LoginThrottle()
    for _ in range(5):
        assert t.retry_after("a") == 0
        t.failure("a")
    assert t.retry_after("a") == 1
    assert t.retry_after("b") == 0  # per client
    clock[0] += 1.0
    assert t.retry_after("a") == 0
    for _ in range(20):
        t.failure("a")
    assert t.retry_after("a") == LoginThrottle.MAX_DELAY  # exponential back-off is capped
    for _ in range(10):
        t.failure("c")
    assert t.retry_after("fresh-client") == LoginThrottle.GLOBAL_WINDOW
    clock[0] += LoginThrottle.GLOBAL_WINDOW + 1
    t.success("a")
    assert t.retry_after("a") == 0


def test_session_idle_expiry(client: TestClient, ctx: AppContext) -> None:
    do_setup(client)
    with ctx.db.tx() as c:
        c.execute("UPDATE sessions SET last_seen = last_seen - ?", (ctx.sessions.idle_seconds + 5,))
    assert client.get("/api/dashboard").status_code == 401
    assert ctx.db.conn().execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0


def test_session_absolute_expiry(client: TestClient, ctx: AppContext) -> None:
    do_setup(client)
    with ctx.db.tx() as c:
        c.execute("UPDATE sessions SET created_at = created_at - ?", (ctx.sessions.absolute_seconds + 5,))
    assert client.get("/api/dashboard").status_code == 401


def test_purge_expired_sessions(client: TestClient, ctx: AppContext) -> None:
    do_setup(client)
    ctx.sessions.create("other")
    with ctx.db.tx() as c:
        c.execute("UPDATE sessions SET last_seen = 0 WHERE client_hint = 'other'")
    ctx.sessions.purge_expired()
    assert ctx.db.conn().execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def test_session_tokens_stored_hashed(client: TestClient, ctx: AppContext) -> None:
    do_setup(client)
    token = client.cookies.get(SESSION_COOKIE)
    assert token
    rows = ctx.db.conn().execute("SELECT token_hash FROM sessions").fetchall()
    assert all(token.encode() not in bytes(r["token_hash"]) for r in rows)


def test_overlong_session_cookie_rejected(ctx: AppContext) -> None:
    assert ctx.sessions.validate("x" * 500) is None
    assert ctx.sessions.validate("") is None
    assert ctx.sessions.validate(None) is None


def test_revoke_other_sessions(client: TestClient, ctx: AppContext) -> None:
    headers = do_setup(client)
    other, _ = ctx.sessions.create("other device")
    listed = client.get("/api/auth/sessions").json()["sessions"]
    assert len(listed) == 2 and sum(s["current"] for s in listed) == 1
    assert client.post("/api/auth/sessions/revoke-others", headers=headers).status_code == 200
    assert ctx.sessions.validate(other) is None
    assert client.get("/api/dashboard").status_code == 200


def test_security_headers(client: TestClient) -> None:
    r = client.get("/api/auth/state")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "server" not in r.headers


def test_body_size_limit(client: TestClient) -> None:
    r = client.post("/api/auth/login", content=b"x" * 70_000, headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_body_size_limit_without_content_length(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(100):
            yield b"x" * 1000

    r = client.post("/api/auth/login", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code in (400, 413)


def test_validation_errors_do_not_echo_input(client: TestClient) -> None:
    r = client.post("/api/auth/login", json={"password": "", "unexpected": "SECRET-VALUE"})
    assert r.status_code == 422
    assert "SECRET-VALUE" not in r.text
