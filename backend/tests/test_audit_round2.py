"""Regression tests for the second pre-release audit (login races, erasure, privacy)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import stat
import threading
import time
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.api import auth as auth_api
from app.api.deps import DEVICE_COOKIE
from app.context import AppContext, build_context
from app.core.auth import AccountChangedError, LoginThrottle, PasswordPolicyError, hash_password, validate_password_policy, verify_password
from app.core.crypto import KeyRing, erase_and_rotate, load_or_create_master_key
from app.core.http import client_ip, is_https
from app.db.store import Store
from app.integrations import garmin
from app.integrations.base import IntegrationError
from app.integrations.garmin import GarminConnector
from app.integrations.hevy import HevyClient
from app.integrations.openrouter import OpenRouterClient, Privacy
from app.services.coach import CoachService

from .conftest import PASSWORD, SETUP_CODE, connect_all, do_setup

DEEP = "[" * 200_000 + "]" * 200_000


# -- login races ---------------------------------------------------------------
def test_login_verified_before_a_password_change_gets_no_session(
    client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    new_hash = hash_password("a completely new phrase")
    original = auth_api.check_password

    async def slow(password_hash: str | None, password: str) -> bool:
        ok = await original(password_hash, password)
        with ctx.db.tx() as c:  # the owner changes the password while the old one is being verified
            c.execute("UPDATE app_user SET password_hash = ?", (new_hash,))
            c.execute("DELETE FROM sessions")
            c.execute("DELETE FROM trusted_devices")
        return ok

    monkeypatch.setattr(auth_api, "check_password", slow)
    r = client.post("/api/auth/login", json={"password": PASSWORD})
    assert r.status_code == 401 and "set-cookie" not in r.headers
    assert ctx.sessions.list() == [] and ctx.devices.list() == []


def test_login_verified_before_erase_all_gets_no_session(ctx: AppContext) -> None:
    with pytest.raises(AccountChangedError):
        ctx.sessions.create("x", verified_hash="hash of an erased account")
    with pytest.raises(AccountChangedError):
        ctx.devices.remember(None, verified_hash="hash of an erased account")


def test_setup_starts_without_old_sessions(client: TestClient, ctx: AppContext) -> None:
    old, _ = ctx.sessions.create("left over")
    do_setup(client)
    assert ctx.sessions.validate(old) is None
    assert len(ctx.sessions.list()) == 1


def test_correct_setup_code_with_weak_passwords_is_not_throttled(client: TestClient) -> None:
    for _ in range(LoginThrottle.FREE_ATTEMPTS + 2):
        r = client.post("/api/auth/setup", json={"setup_code": SETUP_CODE, "password": "password1234"})
        assert r.status_code == 422


# -- throttling per device -----------------------------------------------------
def test_strangers_on_the_same_address_cannot_block_the_owner(client: TestClient, auth: dict[str, str]) -> None:
    device = client.cookies.get(DEVICE_COOKIE)
    assert device
    client.cookies.clear()
    for _ in range(LoginThrottle.FREE_ATTEMPTS):
        assert client.post("/api/auth/login", json={"password": "wrong password!"}).status_code == 401
        client.cookies.clear()
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 429
    client.cookies.set(DEVICE_COOKIE, device)
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200


def test_device_token_does_not_give_extra_guesses(ctx: AppContext) -> None:
    key = ctx.devices.throttle_key(ctx.devices.remember(None))
    assert key and ctx.devices.throttle_key("forged") is None
    for _ in range(LoginThrottle.FREE_ATTEMPTS):
        assert ctx.throttle.begin(key, trusted_device=True) == 0
        ctx.throttle.fail(key)
    assert ctx.throttle.begin(key, trusted_device=True) > 0  # whatever address it comes from


def test_password_change_withdraws_address_trust(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    ctx.throttle.success("203.0.113.9")
    body = {"current_password": PASSWORD, "new_password": "new long passphrase 1"}
    assert client.post("/api/auth/password", json=body, headers=auth).status_code == 200
    assert ctx.throttle._trusted == {}


# -- headers -------------------------------------------------------------------
def test_non_ascii_csrf_token_is_a_clean_403(client: TestClient, auth: dict[str, str]) -> None:
    r = client.get("/api/dashboard", headers={"x-csrf-token": "täst".encode("latin-1")})
    assert r.status_code == 403


def test_forwarded_headers_in_several_lines() -> None:
    from ipaddress import ip_network

    def request(*headers: tuple[bytes, bytes]) -> Request:
        return Request(
            {"type": "http", "client": ("10.0.0.2", 1), "scheme": "http", "path": "/", "headers": list(headers), "server": ("x", 80)}
        )

    trusted = (ip_network("10.0.0.2/32"),)
    r = request((b"x-forwarded-for", b"6.6.6.6"), (b"x-forwarded-for", b"198.51.100.7"))
    assert client_ip(r, trusted) == "198.51.100.7"  # the line the proxy added, not the client's
    assert not is_https(request((b"x-forwarded-proto", b"https"), (b"x-forwarded-proto", b"http")), trusted)
    assert is_https(request((b"x-forwarded-proto", b"http, https")), trusted)


# -- password policy -----------------------------------------------------------
@pytest.mark.parametrize("password", ["1q2w3e4r5t6z", "qwertzuiopas1", "abcdefghijkl!", "letmeinplease", "weihnachten24", "123456789abc"])
def test_obvious_passwords(password: str) -> None:
    with pytest.raises(PasswordPolicyError):
        validate_password_policy(password)


@pytest.mark.parametrize(
    "password", ["кофе лампа река семь", "καφές λάμπα ποτάμι", "8302 5917 4460 2938 57", "correct horse battery staple"]
)
def test_strong_non_latin_and_digit_passwords(password: str) -> None:
    validate_password_policy(password)


def test_password_is_normalised() -> None:
    stored = hash_password("ein grüner Löwe schläft")
    decomposed = "ein gru\u0308ner Lo\u0308we schla\u0308ft"
    assert verify_password(stored, decomposed)


# -- erasure ---------------------------------------------------------------------
def test_profile_write_overtaken_by_erase_is_refused(
    client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import deps
    from app.api import profile as profile_api

    real = deps.data_write

    def overtaken(request: Request, c: AppContext) -> Any:
        # Authenticated already – now everything is erased before it can write.
        with c.guard.change("data"):
            c.store.erase_everything()
        return real(request, c)

    monkeypatch.setattr(profile_api, "data_write", overtaken)
    r = client.put("/api/profile", json={"values": {"limitations": "Knie"}}, headers=auth)
    assert r.status_code == 409
    assert ctx.store.get_profile() == {}


def test_erase_all_with_unreplaceable_key_file(
    client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: Any) -> None:
        raise PermissionError

    monkeypatch.setattr("app.core.crypto.os.replace", refuse)
    r = client.post("/api/privacy/erase-all", json={"password": PASSWORD}, headers=auth)
    assert r.status_code == 200 and r.json() == {"ok": True, "key_rotated": False}
    assert not ctx.has_user and ctx.store.get_meta("key_check")
    assert [p.name for p in ctx.settings.key_file.parent.iterdir()] == [ctx.settings.key_file.name]  # no temp file left


def test_erase_runs_even_if_no_new_key_can_be_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_: Any) -> Path:
        raise OSError("no space")

    monkeypatch.setattr("app.core.crypto._write_temp", full)
    erased: list[int] = []
    assert erase_and_rotate(tmp_path / "k", None, lambda: erased.append(1)) is None
    assert erased == [1]


def test_missing_key_file_is_not_replaced_by_a_wrong_one(ctx: AppContext) -> None:
    key_file = ctx.settings.key_file
    key_file.unlink()
    with pytest.raises(RuntimeError, match="fehlt"):
        build_context(ctx.settings)
    assert not key_file.exists()


def test_new_key_file_is_private_and_leaves_no_temp_file(tmp_path: Path) -> None:
    load_or_create_master_key(tmp_path / "keys" / "master.key", None)
    files = list((tmp_path / "keys").iterdir())
    assert [f.name for f in files] == ["master.key"]
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600


def _raw(ctx_or_store: Store) -> bytes:
    path = ctx_or_store.db.path
    return b"".join(p.read_bytes() for p in path.parent.glob(path.name + "*"))


def test_deleted_secret_and_chat_leave_the_files(store: Store) -> None:
    store.set_secret("openrouter_api_key", "sk-or-v1-something")
    store.add_coach_message("user", "Mir tut das Knie weh")
    secret = store.db.conn().execute("SELECT value_enc FROM secrets").fetchone()[0]
    chat = store.db.conn().execute("SELECT content_enc FROM coach_messages").fetchone()[0]
    assert secret in _raw(store) and chat in _raw(store)
    store.delete_secret("openrouter_api_key")
    store.clear_coach_messages()
    assert secret not in _raw(store) and chat not in _raw(store)


def test_erase_everything_resets_counters(store: Store) -> None:
    store.add_coach_message("user", "x")
    store.audit("auth.login")
    store.erase_everything()
    assert store.db.conn().execute("SELECT * FROM sqlite_sequence").fetchall() == []


# -- storage --------------------------------------------------------------------
def test_ciphertext_length_does_not_reveal_the_value() -> None:
    cipher = KeyRing(os.urandom(32)).data
    lengths = {len(cipher.encrypt_json(v, "x")) for v in ("male", "female", "other", True, False, "Knie operiert, links", 81.4)}
    assert len(lengths) == 1
    assert cipher.decrypt_json(cipher.encrypt_json({"a": "ä"}, "x"), "x") == {"a": "ä"}


def test_measurement_id_does_not_reveal_the_weight(store: Store) -> None:
    items = [{"calendarDate": "2026-08-31", "weight": w} for w in (81000, 80900)]
    parsed = garmin.normalize_weighins(items)
    assert [p[0] for p in parsed] == [None, None]
    for _ in range(2):  # a second sync finds the same ids
        for mid, day, payload in parsed:
            store.upsert_body(mid, day, "garmin", payload)
    ids = [r["id"] for r in store.db.conn().execute("SELECT id FROM body_measurements")]
    assert len(ids) == 2
    for _, day, payload in parsed:
        for text in (json.dumps(payload, sort_keys=True), json.dumps([day, payload], sort_keys=True)):
            assert not any(hashlib.sha256(text.encode()).hexdigest()[:8] in i for i in ids)


def test_damaged_record_does_not_take_everything_down(
    client: TestClient, auth: dict[str, str], ctx: AppContext, caplog: pytest.LogCaptureFixture
) -> None:
    today = date.today()
    good, bad = today.isoformat(), (today - timedelta(days=1)).isoformat()
    for d in (good, bad):
        ctx.store.upsert_daily(d, {"resting_hr": 50})
    with ctx.db.tx() as c:
        c.execute("UPDATE daily_metrics SET payload_enc = zeroblob(80) WHERE day = ?", (bad,))
    with caplog.at_level(logging.ERROR):
        assert client.get("/api/dashboard", headers=auth).status_code == 200
    assert "daily_metrics" in caplog.text
    data = client.post("/api/privacy/export", json={"password": PASSWORD}, headers=auth).json()
    assert list(data["daily_metrics"]) == [good]
    assert data["damaged_records"] == [{"table": "daily_metrics", "id": bad}]
    ctx.store.upsert_daily(bad, {"resting_hr": 51})  # what the next sync does
    assert ctx.store.damaged_records() == []


def test_export_lists_account_sessions_and_devices_without_tokens(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    raw = client.post("/api/privacy/export", json={"password": PASSWORD}, headers=auth)
    data = raw.json()
    assert data["account"]["created_at"] and len(data["sessions"]) == 1 and len(data["known_devices"]) == 1
    row = ctx.db.conn().execute("SELECT s.token_hash, s.csrf_token, u.password_hash FROM sessions s, app_user u").fetchone()
    for secret in (row["token_hash"].hex(), row["token_hash"].hex()[:16], row["csrf_token"], row["password_hash"]):
        assert secret not in raw.text


def test_failed_confirmation_is_audited(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    assert client.post("/api/privacy/export", json={"password": "wrong"}, headers=auth).status_code == 403
    assert ctx.store.get_audit(1)[0]["event"] == "privacy.confirm_failed"


def test_expired_measurements_are_not_stored_again(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    connect_all(client, auth)
    ctx.store.set_settings({"retention_days": 30})
    for _ in range(3):
        ctx.sync.run()
    assert [e for e in ctx.store.get_audit(50) if e["event"] == "retention.purge"] == []
    cutoff = (date.today() - timedelta(days=30)).isoformat()
    assert all(b["day"] >= cutoff for b in ctx.store.get_body_range("1900-01-01", "2999-01-01"))


# -- consent ----------------------------------------------------------------------
@pytest.mark.parametrize("switch", ["ai_zdr", "ai_only_mistral"])
def test_loosening_privacy_needs_new_consent(switch: str, client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    def put(**body: Any) -> dict[str, Any]:
        r = client.put("/api/settings", json=body, headers=auth)
        assert r.status_code == 200
        data: dict[str, Any] = r.json()
        return data

    assert put(ai_consent=True)["ai_consent"] is True
    after = put(**{switch: False})
    assert after["ai_consent"] is False and after["ai_consent_at"] is None
    assert "privacy.ai_consent_withdrawn" in [e["event"] for e in ctx.store.get_audit(5)]
    assert put(ai_consent=True)["ai_consent"] is True
    assert put(**{switch: True})["ai_consent"] is True  # stricter needs no new consent
    assert put(**{switch: False, "ai_consent": True})["ai_consent"] is True  # explicitly confirmed


# -- integrations -------------------------------------------------------------------
class _Endless(httpx.SyncByteStream):
    def __init__(self, first: bytes, limit: int = 5000) -> None:
        self.first, self.limit, self.sent = first, limit, 0

    def __iter__(self) -> Iterator[bytes]:
        yield self.first
        for _ in range(self.limit):
            self.sent += 1
            yield b"x" * 65536


class _Once(httpx.SyncByteStream):
    def __init__(self, data: bytes) -> None:
        self.data = data

    def __iter__(self) -> Iterator[bytes]:
        yield self.data


KEY = "gpk_" + "A1b2C3d4" * 6
JWT = "eyJhbGciOiJSUzI1NiJ9.eyJqdGkiOjF9.c2ln"


@pytest.fixture(autouse=True)
def _no_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(garmin, "CALL_DELAY_S", 0)


def test_data_after_the_gzip_stream_is_not_read() -> None:
    import gzip

    body = _Endless(gzip.compress(b'{"hrvSummaries": []}'))

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == garmin.TOKEN_PATH:
            return httpx.Response(200, text=JWT)
        if "hrv" in req.url.path:
            return httpx.Response(200, headers={"content-encoding": "gzip"}, stream=body)
        return httpx.Response(404)

    _, complete = GarminConnector(transport=httpx.MockTransport(handler)).session(KEY).days("2026-08-01", "2026-08-01")
    assert complete and body.sent <= 1


def test_no_garmin_contact_after_disconnect() -> None:
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        return httpx.Response(200, text=JWT) if req.url.path == garmin.TOKEN_PATH else httpx.Response(404)

    connector = GarminConnector(transport=httpx.MockTransport(handler))
    session = connector.session(KEY)
    session.days("2026-08-01", "2026-08-01")
    connector.forget_token()
    before = len(calls)
    with pytest.raises(IntegrationError):
        session.days("2026-08-01", "2026-08-01")
    assert len(calls) == before and connector._cached == {}
    connector.session(KEY).days("2026-08-01", "2026-08-01")  # a new connection works


@pytest.mark.parametrize("streaming", [False, True])
def test_openrouter_error_body_is_not_read(streaming: bool) -> None:
    body = _Endless(b"")
    client = OpenRouterClient("sk-or-v1-abcdefghijklmnop", transport=httpx.MockTransport(lambda r: httpx.Response(500, stream=body)))
    with pytest.raises(IntegrationError):
        if streaming:
            list(client.stream("mistralai/mistral-large", [], Privacy(True, True)))
        else:
            client.validate()
    assert body.sent <= 1


def test_deeply_nested_json_everywhere() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text=DEEP))
    with pytest.raises(IntegrationError):
        OpenRouterClient("sk-or-v1-abcdefghijklmnop", transport=transport).mistral_models()
    with pytest.raises(IntegrationError):
        HevyClient("0000-1111-2222-3333", transport=transport).validate()
    with pytest.raises(IntegrationError):
        CoachService.parse_brief('{"a":' + DEEP + "}")


# -- network ------------------------------------------------------------------------
def test_unfinished_request_heads_are_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    from app.core import protocol

    monkeypatch.setattr(protocol, "HEADER_TIMEOUT_S", 0.5)

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"2")]})
        await send({"type": "http.response.body", "body": b"ok"})

    config = uvicorn.Config(app, host="127.0.0.1", port=0, http=protocol.HeaderTimeoutProtocol, lifespan="off", log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.02)
        address = server.servers[0].sockets[0].getsockname()
        for start in (b"", b"GET / HTTP/1.1\r\nHost: x\r\n"):
            with socket.create_connection(address, timeout=5) as s:
                if start:
                    s.sendall(start)
                assert s.recv(100) == b""  # closed by the server
        assert httpx.get(f"http://127.0.0.1:{address[1]}/", trust_env=False).text == "ok"
    finally:
        server.should_exit = True
        thread.join(5)


# -- findings of the review of these fixes ----------------------------------------
def test_unsyncable_directory_does_not_split_key_and_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key_file = tmp_path / "keys" / "master.key"
    load_or_create_master_key(key_file, None)
    real = os.fsync

    def fsync(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(22, "Invalid argument")
        real(fd)

    monkeypatch.setattr("app.core.crypto.os.fsync", fsync)
    new = erase_and_rotate(key_file, None, lambda: None)
    assert new is not None and load_or_create_master_key(key_file, None) == new


def test_parallel_first_starts_agree_on_one_key(tmp_path: Path) -> None:
    key_file = tmp_path / "keys" / "master.key"
    barrier, keys = threading.Barrier(8), []

    def start() -> None:
        barrier.wait()
        keys.append(load_or_create_master_key(key_file, None))

    threads = [threading.Thread(target=start) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(keys) == 8 and set(keys) == {load_or_create_master_key(key_file, None)}
    assert [p.name for p in key_file.parent.iterdir()] == ["master.key"]


def test_failed_erase_leaves_no_key_material(tmp_path: Path) -> None:
    key_file = tmp_path / "keys" / "master.key"
    before = load_or_create_master_key(key_file, None)

    def broken() -> None:
        raise RuntimeError("disk full")

    with pytest.raises(RuntimeError):
        erase_and_rotate(key_file, None, broken)
    assert [p.name for p in key_file.parent.iterdir()] == ["master.key"]
    assert load_or_create_master_key(key_file, None) == before


def test_disconnect_does_not_wait_for_a_slow_token_exchange() -> None:
    asked, answer = threading.Event(), threading.Event()

    def handler(req: httpx.Request) -> httpx.Response:
        asked.set()
        assert answer.wait(5)
        return httpx.Response(200, text=JWT)

    connector = GarminConnector(transport=httpx.MockTransport(handler))
    errors: list[Exception] = []

    def sync() -> None:
        try:
            connector.token(KEY)
        except IntegrationError as exc:
            errors.append(exc)

    thread = threading.Thread(target=sync)
    thread.start()
    assert asked.wait(5)
    started = time.monotonic()
    connector.forget_token()
    assert time.monotonic() - started < 1
    answer.set()
    thread.join(5)
    assert len(errors) == 1 and connector._cached == {}  # the late token is not kept


def test_decompression_stops_at_the_limit() -> None:
    import gzip
    import tracemalloc

    bomb = gzip.compress(b"0" * (200 * 1024 * 1024))
    response = httpx.Response(200, headers={"content-encoding": "gzip"}, stream=_Once(bomb))
    tracemalloc.start()
    with pytest.raises(garmin._SoftError):
        garmin._read_capped(response, 16 * 1024)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 5 * 1024 * 1024
