"""Account setup, login/logout, password change and session management."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from ..core.auth import AuthBusyError, PasswordPolicyError, hash_password, validate_password_policy, verify_password
from ..core.http import is_https
from ..db.store import now
from .deps import (
    SESSION_COOKIE,
    SESSION_COOKIE_SECURE,
    AuthSession,
    Ctx,
    authenticated_session,
    clear_session_cookies,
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


def _set_cookie(response: Response, request: Request, ctx: Ctx, token: str) -> None:
    mode = ctx.settings.cookie_secure
    secure = mode == "true" or (mode == "auto" and is_https(request, ctx.settings.trusted_proxies))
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


def begin_attempt(ctx: Ctx, ip: str) -> None:
    """Count a password/setup-code attempt up front, or reject it with 429."""
    wait = ctx.throttle.begin(ip)
    if wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Zu viele Fehlversuche. Bitte {wait} Sekunden warten.",
            headers={"Retry-After": str(wait)},
        )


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
    ip = ip_of(request, ctx)
    if ctx.has_user:
        raise HTTPException(status.HTTP_409_CONFLICT, "Die Einrichtung ist bereits abgeschlossen.")
    begin_attempt(ctx, ip)
    if not ctx.setup_code.matches(body.setup_code):
        ctx.throttle.fail(ip)
        ctx.store.audit("setup.code_rejected")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Der Setup-Code ist falsch. Du findest ihn im Container-Log.")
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
    ctx.throttle.success(ip)
    ctx.store.audit("setup.account_created")
    token, csrf = ctx.sessions.create(_client_hint(request))
    _set_cookie(response, request, ctx, token)
    return {"csrf_token": csrf}


@router.post("/login")
async def login(body: LoginBody, request: Request, response: Response, ctx: Ctx) -> dict[str, str]:
    ip = ip_of(request, ctx)
    begin_attempt(ctx, ip)
    row = ctx.db.conn().execute("SELECT password_hash FROM app_user WHERE id = 1").fetchone()
    if not await check_password(row["password_hash"] if row else None, body.password):
        ctx.throttle.fail(ip)
        ctx.store.audit("auth.login_failed")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Passwort ist falsch.")
    ctx.throttle.success(ip)
    old = session_token(request)
    if old:
        ctx.sessions.revoke(old)  # session fixation defence
    token, csrf = ctx.sessions.create(_client_hint(request))
    _set_cookie(response, request, ctx, token)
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
    ip = ip_of(request, ctx)
    begin_attempt(ctx, ip)
    row = ctx.db.conn().execute("SELECT password_hash FROM app_user WHERE id = 1").fetchone()
    if not await check_password(row["password_hash"] if row else None, body.current_password):
        ctx.throttle.fail(ip)
        ctx.store.audit("auth.password_change_failed")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Das aktuelle Passwort ist falsch.")
    ctx.throttle.success(ip)
    try:
        validate_password_policy(body.new_password)
    except PasswordPolicyError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    pw_hash = await make_hash(body.new_password)
    with ctx.db.tx() as c:
        c.execute("UPDATE app_user SET password_hash = ?, password_changed_at = ? WHERE id = 1", (pw_hash, now()))
    ctx.sessions.revoke_all(except_hash=session.token_hash)
    ctx.store.audit("auth.password_changed")
    return {"ok": True}


@router.get("/sessions")
def sessions(ctx: Ctx, session: AuthSession) -> dict[str, object]:
    current = session.token_hash.hex()[:16]
    return {"sessions": [{**s, "current": s["id"] == current} for s in ctx.sessions.list()]}


@router.post("/sessions/revoke-others")
def revoke_others(ctx: Ctx, session: AuthSession) -> dict[str, bool]:
    ctx.sessions.revoke_all(except_hash=session.token_hash)
    ctx.store.audit("auth.sessions_revoked")
    return {"ok": True}
