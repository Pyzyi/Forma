"""Regression tests for findings of the pre-release audit."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, MutableMapping
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import DEVICE_COOKIE
from app.context import AppContext
from app.core import guard
from app.core.auth import LoginThrottle, PasswordPolicyError, validate_password_policy
from app.core.ratelimit import BodySizeLimitMiddleware
from app.db.store import AUDIT_KEEP_ROUTINE, Store
from app.integrations.fakes import FakeOpenRouterClient
from app.services.profile import HEALTH_FIELDS

from .conftest import PASSWORD, connect_all

OR_KEY = "sk-or-v1-abcdefghijklmnopqrstuvwxyz"


# -- audit log ---------------------------------------------------------------
def test_routine_events_cannot_flush_security_events(store: Store) -> None:
    store.audit("setup.account_created")
    store.audit("auth.login")
    for _ in range(2100):
        store.audit("sync.manual")
    for _ in range(600):
        store.audit("auth.login_failed")
    events = [e["event"] for e in store.get_audit(limit=10_000)]
    assert "setup.account_created" in events and "auth.login" in events
    assert events.count("sync.manual") == AUDIT_KEEP_ROUTINE
    assert events.count("auth.login_failed") == 500


# -- profile / error handling ----------------------------------------------
def test_unknown_or_unencodable_profile_keys_are_a_clean_422(client: TestClient, auth: dict[str, str]) -> None:
    for body in ('{"values":{"\\ud800":1}}', '{"values":{"evil\\nkey":1}}', '{"values":{"nope":1}}'):
        r = client.put("/api/profile", content=body, headers={**auth, "content-type": "application/json"})
        assert r.status_code == 422, r.text
        assert "evil" not in r.text and "nope" not in r.text
    r = client.post("/api/profile/reset", content='{"field":"\\ud800"}', headers={**auth, "content-type": "application/json"})
    assert r.status_code == 422


def test_internal_errors_carry_security_headers(
    client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_: Any, **__: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(ctx.store, "get_audit", boom)
    c = TestClient(client.app, base_url="http://localhost", raise_server_exceptions=False)  # same app, no new lifespan
    c.cookies.update(client.cookies)
    r = c.get("/api/privacy/audit", headers=auth)
    assert r.status_code == 500
    assert r.json() == {"detail": "Interner Fehler."}
    assert r.headers["content-security-policy"] and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"


def test_invalid_host_response_carries_security_headers(client: TestClient) -> None:
    r = client.get("/api/auth/state", headers={"host": "evil.example"})
    assert r.status_code == 400 and r.headers["x-frame-options"] == "DENY"


# -- request body limits -----------------------------------------------------
def test_body_limit_is_16_kib(client: TestClient, auth: dict[str, str]) -> None:
    r = client.post("/api/coach/chat", content=b"{" + b" " * (17 * 1024) + b"}", headers={**auth, "content-type": "application/json"})
    assert r.status_code == 413


def test_stalled_upload_is_aborted() -> None:
    sent: list[MutableMapping[str, Any]] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        while (await receive()).get("more_body"):
            pass

    async def receive() -> MutableMapping[str, Any]:
        if not sent and not getattr(receive, "first", False):
            receive.first = True  # type: ignore[attr-defined]
            return {"type": "http.request", "body": b"{", "more_body": True}
        await asyncio.sleep(10)  # client stops sending
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    mw = BodySizeLimitMiddleware(app, max_bytes=1024, read_timeout_s=0.05)
    asyncio.run(asyncio.wait_for(mw({"type": "http", "headers": []}, receive, send), timeout=2))
    assert sent[0]["status"] == 408


def test_receive_is_not_timed_out_after_the_body() -> None:
    """Streaming responses wait on receive() for a disconnect – no timeout there."""
    calls = 0

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await receive()  # complete body
        msg = await receive()  # waits for the disconnect, longer than the read timeout
        assert msg["type"] == "http.disconnect"
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def receive() -> MutableMapping[str, Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"type": "http.request", "body": b"{}", "more_body": False}
        await asyncio.sleep(0.2)
        return {"type": "http.disconnect"}

    sent: list[MutableMapping[str, Any]] = []

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    asyncio.run(BodySizeLimitMiddleware(app, read_timeout_s=0.05)({"type": "http", "headers": []}, receive, send))
    assert sent[0]["status"] == 200


# -- late writes after an erase ---------------------------------------------
def _coach_ready(client: TestClient, auth: dict[str, str]) -> None:
    assert client.post("/api/connections/openrouter", json={"api_key": OR_KEY}, headers=auth).status_code == 200
    assert client.put("/api/settings", json={"ai_consent": True}, headers=auth).status_code == 200


@pytest.mark.parametrize("scopes", [(guard.DATA, guard.COACH), guard.ALL_SCOPES, (guard.COACH,)])
def test_answer_streaming_during_an_erase_is_not_stored(
    client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch, scopes: tuple[str, ...]
) -> None:
    _coach_ready(client, auth)
    original = FakeOpenRouterClient.stream

    def stream(self: FakeOpenRouterClient, *args: Any) -> Iterator[str]:
        it = original(self, *args)
        yield next(it)
        # The user erases their data (or clears the chat) while the answer streams.
        with ctx.guard.change(*scopes):
            ctx.store.erase_health_data(HEALTH_FIELDS)
        yield from it

    monkeypatch.setattr(FakeOpenRouterClient, "stream", stream)
    r = client.post("/api/coach/chat", json={"message": "Wie trainiere ich heute?"}, headers=auth)
    assert r.status_code == 200
    assert ctx.store.get_coach_messages(limit=10) == []


def test_brief_finished_after_an_erase_is_dropped(
    client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect_all(client, auth)
    _coach_ready(client, auth)
    original = FakeOpenRouterClient.complete

    def complete(self: FakeOpenRouterClient, *args: Any) -> str:
        with ctx.guard.change(guard.DATA):
            ctx.store.erase_health_data(HEALTH_FIELDS)
        return original(self, *args)

    monkeypatch.setattr(FakeOpenRouterClient, "complete", complete)
    assert client.post("/api/coach/brief", headers=auth).status_code == 409
    assert client.get("/api/coach/brief", headers=auth).json()["brief"] is None


def test_key_validated_during_erase_all_is_not_stored(
    client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    def validate(key: str) -> None:
        with ctx.guard.change(*guard.ALL_SCOPES):  # "Alles löschen" while Garmin answers
            pass

    monkeypatch.setattr(ctx.integrations.garmin, "validate", validate)
    r = client.post("/api/connections/garmin", json={"api_key": "demo-garmin-personal-api-key-0000"}, headers=auth)
    assert r.status_code == 409
    assert not ctx.store.has_secret("garmin_api_key")


def test_erase_all_still_works_end_to_end(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    connect_all(client, auth)
    _coach_ready(client, auth)
    assert client.post("/api/coach/chat", json={"message": "Hallo"}, headers=auth).status_code == 200
    r = client.post("/api/privacy/erase-all", json={"password": PASSWORD}, headers=auth)
    assert r.status_code == 200, r.text
    assert ctx.store.get_coach_messages(limit=10) == []
    assert not ctx.store.has_secret("garmin_api_key")


# -- password policy and brute force ----------------------------------------
@pytest.mark.parametrize(
    "password",
    [
        "password1234",
        "Passwort2024!",
        "123456789012",
        "qwertzuiopas",
        "p4ssw0rd1234!",
        "iloveyou1234",
        "Sommer2025!!",
        "abcabcabcabc",
        "sommerSOMMER12",
        "FormaForma123",
        "garminforma12",
    ],
)
def test_common_and_guessable_passwords_are_rejected(password: str) -> None:
    with pytest.raises(PasswordPolicyError):
        validate_password_policy(password)


@pytest.mark.parametrize("password", ["Kaffee-Laterne-Fluss-7", "t9#Lq2!vXz8w", "zwei_Fahrräder_am_See"])
def test_individual_passphrases_are_accepted(password: str) -> None:
    validate_password_policy(password)


def test_common_password_list_is_normalised() -> None:
    from app.core.auth import _common_passwords

    words = _common_passwords()
    assert len(words) > 5000
    assert all(w == w.lower() and w[0].isalpha() and w[-1].isalpha() for w in words)


def test_daily_ceiling_blocks_slow_distributed_guessing(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]
    monkeypatch.setattr("app.core.auth.time.monotonic", lambda: clock[0])
    t = LoginThrottle()
    for i in range(LoginThrottle.DAY_LIMIT):
        clock[0] += 3.0  # 20/min: below the per-minute ceiling
        ip = f"10.{i // 250}.{i % 250}.1"
        assert t.begin(ip) == 0, i
        t.fail(ip)
    clock[0] += 120
    assert t.begin("198.51.100.1") > 3600  # a fresh address waits for the day window
    assert t.begin("198.51.100.2", trusted_device=True) == 0  # the owner's browser does not
    clock[0] += LoginThrottle.DAY_WINDOW
    assert t.begin("198.51.100.3") == 0


def test_trusted_device_survives_restart_and_bypasses_global_ceiling(client: TestClient, ctx: AppContext) -> None:
    r = client.post("/api/auth/setup", json={"setup_code": "TEST-SETUP-CODE", "password": PASSWORD})
    assert r.status_code == 200
    device = client.cookies.get(DEVICE_COOKIE)
    assert device and ctx.devices.is_trusted(device)
    assert "httponly" in r.headers["set-cookie"].lower()
    # Restart: in-memory trust is gone, an attacker has exhausted the ceiling.
    ctx.throttle = LoginThrottle()
    for i in range(LoginThrottle.GLOBAL_LIMIT):
        ctx.throttle.begin(f"203.0.113.{i}")
        ctx.throttle.fail(f"203.0.113.{i}")
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 429
    client.cookies.set(DEVICE_COOKIE, device)
    r = client.post("/api/auth/login", json={"password": PASSWORD})
    assert r.status_code == 200
    assert f"{DEVICE_COOKIE}={device}" in r.headers["set-cookie"]  # refreshed, not replaced


def test_device_token_is_stored_hashed_and_capped(ctx: AppContext) -> None:
    tokens = [ctx.devices.remember(None) for _ in range(ctx.devices.MAX_DEVICES + 5)]
    rows = ctx.db.conn().execute("SELECT token_hash FROM trusted_devices").fetchall()
    assert len(rows) == ctx.devices.MAX_DEVICES
    assert all(t.encode() not in bytes(r["token_hash"]) for t in tokens for r in rows)
    assert ctx.devices.is_trusted(tokens[-1]) and not ctx.devices.is_trusted(tokens[0])
    assert not ctx.devices.is_trusted("x" * 500) and not ctx.devices.is_trusted(None)


# -- single session revoke ----------------------------------------------------
def test_single_session_can_be_revoked(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    other, _ = ctx.sessions.create("Firefox · Linux")
    listed = client.get("/api/auth/sessions", headers=auth).json()["sessions"]
    assert len(listed) == 2
    own = next(s["id"] for s in listed if s["current"])
    foreign = next(s["id"] for s in listed if not s["current"])
    assert client.delete(f"/api/auth/sessions/{own}", headers=auth).status_code == 404  # use logout instead
    assert client.delete("/api/auth/sessions/zz';--", headers=auth).status_code == 404
    assert client.delete(f"/api/auth/sessions/{foreign}", headers=auth).status_code == 200
    assert ctx.sessions.validate(other) is None
    assert client.get("/api/auth/sessions", headers=auth).status_code == 200
    assert client.delete(f"/api/auth/sessions/{foreign}", headers=auth).status_code == 404


def test_password_change_withdraws_trust_from_other_devices(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    own, other = client.cookies.get(DEVICE_COOKIE), ctx.devices.remember(None)
    r = client.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": "new long passphrase 1"}, headers=auth)
    assert r.status_code == 200
    assert ctx.devices.is_trusted(own) and not ctx.devices.is_trusted(other)


def test_erase_all_forgets_the_garmin_token(
    client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    forgotten: list[bool] = []
    monkeypatch.setattr(ctx.integrations.garmin, "forget_token", lambda: forgotten.append(True))
    assert client.post("/api/privacy/erase-all", json={"password": PASSWORD}, headers=auth).status_code == 200
    assert forgotten == [True]
