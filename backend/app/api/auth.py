"""Account setup, login/logout, password change and session management."""

from __future__ import annotations

import contextlib

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from ..core.auth import (
    AccountChangedError,
    AuthBusyError,
    DeviceTrust,
    PasswordPolicyError,
    hash_password,
    validate_password_policy,
    verify_password,
)
from ..core.http import is_https
from ..db.store import now
from .deps import (
    DEVICE_COOKIE,
    DEVICE_COOKIE_SECURE,
    SESSION_COOKIE,
    SESSION_COOKIE_SECURE,
    AuthSession,
    Ctx,
    authenticated_session,
    clear_session_cookies,
    device_token,
    ip_of,
    session_token,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class SetupBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    setup_code: str = Field(min_length=4, max_length=40)
    password: str = Field(min_length=1, max_length=256)


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=1, max_length=256)


class PasswordBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


def _client_hint(request: Request) -> str:
    ua = request.headers.get("user-agent", "")
    for name in ("Firefox", "Edg", "Chrome", "Safari"):
        if name in ua:
            browser = "Edge" if name == "Edg" else name
            break
    else:
        browser = "Browser"
    for name, label in (
        ("iPhone", "iOS"),
        ("iPad", "iPadOS"),
        ("Android", "Android"),
        ("Mac OS", "macOS"),
        ("Windows", "Windows"),
        ("Linux", "Linux"),
    ):
        if name in ua:
            return f"{browser} · {label}"
    return browser


def _secure(request: Request, ctx: Ctx) -> bool:
    mode = ctx.settings.cookie_secure
    return mode == "true" or (mode == "auto" and is_https(request, ctx.settings.trusted_proxies))


def _open_session(response: Response, request: Request, ctx: Ctx, verified_hash: str) -> str:
    """Create session and device trust, set both cookies; returns the CSRF token."""
    token, csrf = ctx.sessions.create(_client_hint(request), verified_hash=verified_hash)
    device = ctx.devices.remember(device_token(request), verified_hash=verified_hash)
    secure = _secure(request, ctx)
    clear_session_cookies(response)
    response.set_cookie(
        SESSION_COOKIE_SECURE if secure else SESSION_COOKIE,
        token,
        max_age=ctx.settings.session_absolute_hours * 3600,
        httponly=True,
        secure=secure,
        samesite="strict",
        path="/",
    )
    response.set_cookie(
        DEVICE_COOKIE_SECURE if secure else DEVICE_COOKIE,
        device,
        max_age=ctx.devices.MAX_AGE_S,
        httponly=True,
        secure=secure,
        samesite="strict",
        path="/",
    )
    return csrf


def begin_attempt(ctx: Ctx, request: Request) -> str:
    """Count a password/setup-code attempt up front, or reject it with 429.

    Returns the throttle key for ``success``/``fail``: the known device if the
    browser carries a valid device token, otherwise the client address.
    """
    key = ctx.devices.throttle_key(device_token(request)) or ip_of(request, ctx)
    wait = ctx.throttle.begin(key, trusted_device=key.startswith(DeviceTrust.KEY_PREFIX))
    if wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Zu viele Fehlversuche. Bitte {wait} Sekunden warten.",
            headers={"Retry-After": str(wait)},
        )
    return key


async def check_password(password_hash: str | None, password: str) -> bool:
    try:
        return await run_in_threadpool(verify_password, password_hash, password)
    except AuthBusyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Server ausgelastet. Bitte gleich erneut versuchen.") from exc


async def make_hash(password: str) -> str:
    try:
        return await run_in_threadpool(hash_password, password)
    except AuthBusyError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Server ausgelastet. Bitte gleich erneut versuchen.") from exc


@router.get("/state")
def state(request: Request, ctx: Ctx) -> dict[str, object]:
    # The CSRF token is only ever handed out by setup/login, never here.
    return {
        "has_user": ctx.has_user,
        "authenticated": authenticated_session(request, ctx) is not None,
        "onboarding_complete": ctx.onboarding_complete,
        "demo": ctx.settings.demo_mode,
    }


@router.post("/setup")
async def setup(body: SetupBody, request: Request, response: Response, ctx: Ctx) -> dict[str, str]:
    if ctx.has_user:
        raise HTTPException(status.HTTP_409_CONFLICT, "Die Einrichtung ist bereits abgeschlossen.")
    key = begin_attempt(ctx, request)
    if not ctx.setup_code.matches(body.setup_code):
        ctx.throttle.fail(key)
        ctx.store.audit("setup.code_rejected")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Der Setup-Code ist falsch. Du findest ihn im Container-Log.")
    ctx.throttle.success(key)  # the code was right; a rejected password is no failed attempt
    try:
        validate_password_policy(body.password)
    except PasswordPolicyError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    pw_hash = await make_hash(body.password)
    ts = now()
    with ctx.db.tx() as c:
        if c.execute("SELECT 1 FROM app_user WHERE id = 1").fetchone():
            raise HTTPException(status.HTTP_409_CONFLICT, "Die Einrichtung ist bereits abgeschlossen.")
        c.execute(
            "INSERT INTO app_user(id, password_hash, created_at, password_changed_at) VALUES(1, ?, ?, ?)",
            (pw_hash, ts, ts),
        )
        # A new account starts without any session or known device.
        c.execute("DELETE FROM sessions")
        c.execute("DELETE FROM trusted_devices")
    ctx.store.audit("setup.account_created")
    return {"csrf_token": _open_session(response, request, ctx, pw_hash)}


@router.post("/login")
async def login(body: LoginBody, request: Request, response: Response, ctx: Ctx) -> dict[str, str]:
    key = begin_attempt(ctx, request)
    row = ctx.db.conn().execute("SELECT password_hash FROM app_user WHERE id = 1").fetchone()
    pw_hash = row["password_hash"] if row else None
    csrf = None
    if await check_password(pw_hash, body.password) and pw_hash is not None:
        with contextlib.suppress(AccountChangedError):  # changed or erased while verifying
            csrf = _open_session(response, request, ctx, pw_hash)
    if csrf is None:
        ctx.throttle.fail(key)
        ctx.store.audit("auth.login_failed")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Passwort ist falsch.")
    ctx.throttle.success(key)
    old = session_token(request)
    if old:
        ctx.sessions.revoke(old)  # session fixation defence
    ctx.store.audit("auth.login")
    return {"csrf_token": csrf}


@router.post("/logout")
def logout(request: Request, response: Response, ctx: Ctx, session: AuthSession) -> dict[str, bool]:
    ctx.sessions.revoke_hash(session.token_hash)
    clear_session_cookies(response)
    ctx.store.audit("auth.logout")
    return {"ok": True}


@router.post("/password")
async def change_password(body: PasswordBody, request: Request, ctx: Ctx, session: AuthSession) -> dict[str, bool]:
    key = begin_attempt(ctx, request)
    row = ctx.db.conn().execute("SELECT password_hash FROM app_user WHERE id = 1").fetchone()
    old_hash = row["password_hash"] if row else None
    if not await check_password(old_hash, body.current_password):
        ctx.throttle.fail(key)
        ctx.store.audit("auth.password_change_failed")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Das aktuelle Passwort ist falsch.")
    ctx.throttle.success(key)
    try:
        validate_password_policy(body.new_password)
    except PasswordPolicyError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    pw_hash = await make_hash(body.new_password)
    with ctx.db.tx() as c:
        changed = c.execute(
            "UPDATE app_user SET password_hash = ?, password_changed_at = ? WHERE id = 1 AND password_hash = ?", (pw_hash, now(), old_hash)
        ).rowcount
    if not changed:
        raise HTTPException(status.HTTP_409_CONFLICT, "Das Passwort wurde zwischenzeitlich geändert.")
    # From here on no login with the old password can open a session (see
    # SessionManager.create), so this catches every one that did.
    ctx.sessions.revoke_all(except_hash=session.token_hash)
    ctx.devices.forget_others(device_token(request))
    ctx.throttle.forget_trusted()
    ctx.store.audit("auth.password_changed")
    return {"ok": True}


@router.get("/sessions")
def sessions(ctx: Ctx, session: AuthSession) -> dict[str, object]:
    current = session.token_hash.hex()[:16]
    return {"sessions": [{**s, "current": s["id"] == current} for s in ctx.sessions.list()]}


@router.post("/sessions/revoke-others")
def revoke_others(request: Request, ctx: Ctx, session: AuthSession) -> dict[str, bool]:
    ctx.sessions.revoke_all(except_hash=session.token_hash)
    ctx.devices.forget_others(device_token(request))
    ctx.throttle.forget_trusted()
    ctx.store.audit("auth.sessions_revoked")
    return {"ok": True}


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: str, ctx: Ctx, session: AuthSession) -> dict[str, bool]:
    if not ctx.sessions.revoke_by_id(session_id, except_hash=session.token_hash):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sitzung nicht gefunden.")
    ctx.store.audit("auth.session_revoked")
    return {"ok": True}
