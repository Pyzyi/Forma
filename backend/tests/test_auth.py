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


def _state(client: TestClient, headers: dict[str, str] | None = None) -> dict[str, object]:
    data: dict[str, object] = client.get("/api/auth/state", headers=headers or {}).json()
    return data


def test_fresh_instance_state(client: TestClient) -> None:
    st = _state(client)
    assert st == {"has_user": False, "authenticated": False, "onboarding_complete": False, "demo": True}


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
    st = _state(client, headers)
    assert st["has_user"] is True and st["authenticated"] is True
    assert "csrf_token" not in st  # only setup/login hand out the token
    # The cookie alone is not enough to count as authenticated.
    assert _state(client)["authenticated"] is False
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
    assert client.get("/api/dashboard", headers=new_headers).status_code == 200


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
    for _ in range(LoginThrottle.FREE_ATTEMPTS):
        assert t.begin("10.0.0.1") == 0
        t.fail("10.0.0.1")
    assert t.begin("10.0.0.1") == 1  # rejected, not counted
    assert t.begin("10.0.0.2") == 0  # per client
    clock[0] += 1.0
    assert t.begin("10.0.0.1") == 0
    t.success("10.0.0.1")
    assert t.retry_after("10.0.0.1") == 0


def test_throttle_counts_parallel_attempts() -> None:
    # Attempts are counted when they start, so concurrent requests cannot all
    # pass the check before any of them has failed.
    t = LoginThrottle()
    allowed = [t.begin("10.0.0.9") == 0 for _ in range(20)]
    assert sum(allowed) == LoginThrottle.FREE_ATTEMPTS


def test_throttle_backoff_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]
    monkeypatch.setattr("app.core.auth.time.monotonic", lambda: clock[0])
    t = LoginThrottle()
    for _ in range(40):
        clock[0] += LoginThrottle.MAX_DELAY + 1
        t.begin("a")
    assert t.retry_after("a") == LoginThrottle.MAX_DELAY


def test_global_ceiling_does_not_lock_out_owner() -> None:
    t = LoginThrottle()
    assert t.begin("192.168.1.20") == 0
    t.success("192.168.1.20")  # the owner's device logged in before
    for i in range(LoginThrottle.GLOBAL_LIMIT):
        ip = f"203.0.113.{i}"
        assert t.begin(ip) == 0
        t.fail(ip)
    assert t.begin("203.0.113.1") > 0  # attacker addresses are blocked
    assert t.begin("198.51.100.7") > 0  # fresh (e.g. spoofed) addresses get no free attempts either
    assert t.begin("192.168.1.20") == 0  # a known device still gets in


def test_throttle_evicts_oldest_entries_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(LoginThrottle, "MAX_TRACKED", 3)
    t = LoginThrottle()
    for _ in range(LoginThrottle.FREE_ATTEMPTS):
        t.begin("10.0.0.1")
    for ip in ("10.0.0.2", "10.0.0.3"):
        t.begin(ip)
    assert t.retry_after("10.0.0.1") > 0
    t.begin("10.0.0.4")  # evicts 10.0.0.1 (least recently used), keeps the rest
    assert "10.0.0.2" in t._failures and "10.0.0.4" in t._failures and "10.0.0.1" not in t._failures


def test_throttle_groups_ipv6_by_prefix() -> None:
    t = LoginThrottle()
    for i in range(LoginThrottle.FREE_ATTEMPTS):
        assert t.begin(f"2001:db8:1:2::{i + 1}") == 0
    assert t.begin("2001:db8:1:2::ffff") > 0  # same /64, different host part
    assert t.begin("2001:db8:1:3::1") == 0


def test_password_hashing_concurrency_is_bounded(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    do_setup(client)
    from app.core import auth as core_auth

    monkeypatch.setattr(core_auth, "_HASH_WAIT_S", 0.01)
    held = [core_auth._HASH_SLOTS.acquire(), core_auth._HASH_SLOTS.acquire()]
    try:
        r = client.post("/api/auth/login", json={"password": PASSWORD})
        assert r.status_code == 503
    finally:
        for ok in held:
            if ok:
                core_auth._HASH_SLOTS.release()
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200


def test_get_requests_require_csrf(client: TestClient) -> None:
    headers = do_setup(client)
    assert client.get("/api/dashboard").status_code == 403  # cookie without token
    assert client.get("/api/dashboard", headers={"x-csrf-token": "forged"}).status_code == 403
    assert client.get("/api/dashboard", headers=headers).status_code == 200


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
    listed = client.get("/api/auth/sessions", headers=headers).json()["sessions"]
    assert len(listed) == 2 and sum(s["current"] for s in listed) == 1
    assert client.post("/api/auth/sessions/revoke-others", headers=headers).status_code == 200
    assert ctx.sessions.validate(other) is None
    assert client.get("/api/dashboard", headers=headers).status_code == 200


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


def test_bad_csrf_does_not_extend_session(client: TestClient, ctx: AppContext) -> None:
    headers = do_setup(client)
    with ctx.db.tx() as c:
        c.execute("UPDATE sessions SET last_seen = last_seen - 3600")
    before = ctx.db.conn().execute("SELECT last_seen FROM sessions").fetchone()[0]
    assert client.get("/api/dashboard", headers={"x-csrf-token": "wrong"}).status_code == 403
    assert ctx.db.conn().execute("SELECT last_seen FROM sessions").fetchone()[0] == before
    assert client.get("/api/dashboard", headers=headers).status_code == 200
    assert ctx.db.conn().execute("SELECT last_seen FROM sessions").fetchone()[0] > before
