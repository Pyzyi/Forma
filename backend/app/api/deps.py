"""Request dependencies: context access, authentication and CSRF enforcement."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response, status

from ..context import AppContext
from ..core.auth import Session, csrf_matches
from ..core.guard import DATA
from ..core.http import client_ip

# Over HTTPS the cookie carries the ``__Host-`` prefix: the browser then refuses
# any Domain attribute and requires Secure + Path=/, so sibling hosts cannot
# overwrite ("toss") it. Plain HTTP (LAN without TLS) cannot use the prefix.
SESSION_COOKIE = "forma_session"
SESSION_COOKIE_SECURE = "__Host-forma_session"
DEVICE_COOKIE = "forma_device"
DEVICE_COOKIE_SECURE = "__Host-forma_device"
CSRF_HEADER = "x-csrf-token"
# Sent by the page for requests nobody asked for (automatic refresh). They do not
# count as activity, so an open tab still signs out after the idle time.
BACKGROUND_HEADER = "x-background"


def get_ctx(request: Request) -> AppContext:
    ctx: AppContext = request.app.state.ctx
    return ctx


Ctx = Annotated[AppContext, Depends(get_ctx)]


def session_token(request: Request) -> str | None:
    return request.cookies.get(SESSION_COOKIE_SECURE) or request.cookies.get(SESSION_COOKIE)


def device_token(request: Request) -> str | None:
    return request.cookies.get(DEVICE_COOKIE_SECURE) or request.cookies.get(DEVICE_COOKIE)


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE_SECURE, path="/", secure=True, httponly=True, samesite="strict")
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="strict")


def authenticated_session(request: Request, ctx: AppContext) -> Session | None:
    """A session counts only together with its CSRF token.

    Cookies are not isolated by port, so another app on the same host could
    receive the cookie. The CSRF token lives in origin-scoped browser storage
    and is required on *every* API request, including reads; a cookie alone
    therefore grants nothing.
    """
    session = ctx.sessions.validate(session_token(request))
    if session is None or not csrf_matches(session, request.headers.get(CSRF_HEADER)):
        return None
    if BACKGROUND_HEADER not in request.headers:
        ctx.sessions.touch(session)
    return session


def require_session(request: Request, ctx: Ctx) -> Session:
    # Taken before the session is checked: an erase from here on invalidates
    # the writes of this request (see ``data_write``).
    request.state.data_token = ctx.guard.token(DATA)
    session = ctx.sessions.validate(session_token(request))
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Nicht angemeldet.")
    if not csrf_matches(session, request.headers.get(CSRF_HEADER)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "CSRF-Prüfung fehlgeschlagen.")
    if BACKGROUND_HEADER not in request.headers:
        ctx.sessions.touch(session)
    request.state.session = session
    return session


@contextmanager
def data_write(request: Request, ctx: AppContext) -> Iterator[None]:
    """Write user data – unless it was erased since this request was authenticated."""
    with ctx.guard.current((DATA,), request.state.data_token) as ok:
        if not ok:
            raise HTTPException(status.HTTP_409_CONFLICT, "Die Daten wurden zwischenzeitlich gelöscht.")
        yield


AuthSession = Annotated[Session, Depends(require_session)]


def ip_of(request: Request, ctx: AppContext) -> str:
    return client_ip(request, ctx.settings.trusted_proxies)
