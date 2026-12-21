"""Request dependencies: context access, authentication and CSRF enforcement."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from ..context import AppContext
from ..core.auth import Session, csrf_matches
from ..core.http import client_ip

SESSION_COOKIE = "forma_session"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_ctx(request: Request) -> AppContext:
    ctx: AppContext = request.app.state.ctx
    return ctx


Ctx = Annotated[AppContext, Depends(get_ctx)]


def require_session(request: Request, ctx: Ctx) -> Session:
    session = ctx.sessions.validate(request.cookies.get(SESSION_COOKIE))
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Nicht angemeldet.")
    if request.method not in SAFE_METHODS and not csrf_matches(session, request.headers.get(CSRF_HEADER)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "CSRF-Prüfung fehlgeschlagen.")
    request.state.session = session
    return session


AuthSession = Annotated[Session, Depends(require_session)]


def ip_of(request: Request, ctx: AppContext) -> str:
    return client_ip(request, ctx.settings.trusted_proxies)
