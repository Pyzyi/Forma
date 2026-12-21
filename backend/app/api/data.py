"""Read-only dashboard, trends and training views plus sync control."""

from __future__ import annotations

import threading
from dataclasses import asdict
from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Query, status

from .deps import AuthSession, Ctx

router = APIRouter(prefix="/api", tags=["data"])

SESSION_ID = r"^(hevy|garmin):[A-Za-z0-9-]{1,64}$"


@router.get("/dashboard")
def dashboard(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    return ctx.analytics.today()


@router.get("/trends")
def trends(ctx: Ctx, _: AuthSession, days: Annotated[int, Query(ge=7, le=365)] = 30) -> dict[str, Any]:
    return ctx.analytics.trends(days)


@router.get("/training/sessions")
def sessions(ctx: Ctx, _: AuthSession, days: Annotated[int, Query(ge=1, le=730)] = 60) -> dict[str, Any]:
    end = date.today()
    return {"sessions": ctx.analytics.sessions(end - timedelta(days=days - 1), end)}


@router.get("/training/sessions/{session_id}")
def session_detail(ctx: Ctx, _: AuthSession, session_id: Annotated[str, Path(pattern=SESSION_ID)]) -> dict[str, Any]:
    detail = ctx.analytics.session_detail(session_id)
    if detail is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Einheit nicht gefunden.")
    return detail


@router.get("/training/strength")
def strength(ctx: Ctx, _: AuthSession, weeks: Annotated[int, Query(ge=4, le=52)] = 12) -> dict[str, Any]:
    return ctx.analytics.strength_stats(weeks)


@router.post("/sync")
def trigger_sync(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    if ctx.sync.is_running:
        return {"started": False, "status": asdict(ctx.sync.status)}
    if not (ctx.store.has_secret("garmin_api_key") or ctx.store.has_secret("hevy_api_key")):
        raise HTTPException(status.HTTP_409_CONFLICT, "Noch keine Datenquelle verbunden. Verbinde Garmin oder Hevy in den Einstellungen.")
    threading.Thread(target=ctx.sync.run, name="manual-sync", daemon=True).start()
    ctx.store.audit("sync.manual")
    return {"started": True}


@router.get("/sync/status")
def sync_status(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    return asdict(ctx.sync.status) | {"running": ctx.sync.is_running}
