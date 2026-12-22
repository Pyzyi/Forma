"""Dashboard, trends, training views and training plan, plus sync control."""

from __future__ import annotations

import threading
from dataclasses import asdict
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from ..core.ratelimit import RateLimiter
from ..services.plan import MAX_SEQUENCE, PlanError
from .deps import AuthSession, Ctx, data_write

router = APIRouter(prefix="/api", tags=["data"])

SESSION_ID = r"^(hevy|garmin):[A-Za-z0-9-]{1,64}$"


@router.get("/dashboard")
def dashboard(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    return ctx.analytics.today() | {"training_plan": ctx.plan.upcoming()}


@router.get("/trends")
def trends(ctx: Ctx, _: AuthSession, days: Annotated[int, Query(ge=7, le=365)] = 30) -> dict[str, Any]:
    out = ctx.analytics.trends(days)
    eaten = ctx.nutrition.days(date.fromisoformat(out["days"][0]), date.fromisoformat(out["days"][-1]))
    return out | {"calories_eaten": [x["kcal"] if (x := eaten.get(d)) and x["state"] == "ok" else None for d in out["days"]]}


@router.get("/insights")
def insights(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    return ctx.insights.relations()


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


RoutineId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class PlanBody(BaseModel):
    """``week``: a routine or a rest day for Monday to Sunday; ``sequence``: a fixed order."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["week", "sequence"]
    week: Annotated[list[RoutineId | None], Field(min_length=7, max_length=7)] | None = None
    sequence: Annotated[list[RoutineId], Field(min_length=1, max_length=MAX_SEQUENCE)] | None = None


@router.get("/training/plan")
def get_plan(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    state = ctx.store.get_sync_state("hevy_routines")
    plan = ctx.store.get_plan()
    return {
        "hevy": ctx.store.has_secret("hevy_api_key"),
        "synced_at": state["last_success"],
        "error": state["last_error"],
        "routines": ctx.store.get_routines(),
        "plan": plan,
        "suggestion": None if plan else ctx.plan.suggestion(),
        "next": ctx.plan.upcoming(),
    }


@router.put("/training/plan")
def save_plan(body: PlanBody, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    with data_write(request, ctx):
        try:
            plan = ctx.plan.check(body.kind, body.week, body.sequence)
        except PlanError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        ctx.store.set_plan(plan)
        ctx.store.audit("plan.updated")
    return get_plan(ctx, _)


@router.delete("/training/plan")
def delete_plan(request: Request, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    with data_write(request, ctx):
        ctx.store.delete_plan()
        ctx.store.audit("plan.deleted")
    return get_plan(ctx, _)


@router.get("/day/{day}")
def day_view(ctx: Ctx, _: AuthSession, day: Annotated[str, Path(pattern=r"^\d{4}-\d{2}-\d{2}$")]) -> dict[str, Any]:
    """Everything known about one day, including its course."""
    try:
        parsed = date.fromisoformat(day)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Ungültiges Datum.") from exc
    if not date.today() - timedelta(days=3650) <= parsed <= date.today() + timedelta(days=1):  # the phone may be a time zone ahead
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Für diesen Tag gibt es keine Daten.")
    return ctx.analytics.day(parsed)


_manual_limiter = RateLimiter(limit=10, window_s=600)  # each run costs Garmin and Hevy dozens of calls


@router.post("/sync")
def trigger_sync(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    if ctx.sync.is_running:
        return {"started": False, "status": asdict(ctx.sync.status)}
    if not (ctx.store.has_secret("garmin_api_key") or ctx.store.has_secret("hevy_api_key")):
        raise HTTPException(status.HTTP_409_CONFLICT, "Noch keine Datenquelle verbunden. Verbinde Garmin oder Hevy in den Einstellungen.")
    if not _manual_limiter.allow():
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Gerade erst synchronisiert. Bitte in ein paar Minuten erneut versuchen.")
    threading.Thread(target=ctx.sync.run, name="manual-sync", daemon=True).start()
    ctx.store.audit("sync.manual")
    return {"started": True}


@router.post("/sync/live")
def trigger_live_sync(ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    """Called by the open app at the chosen interval; the server decides whether it is due."""
    min_age = int(ctx.store.get_settings().get("sync_minutes", 5)) * 60 - 20
    if ctx.sync.is_running or not ctx.sync.live_due(min_age):
        return {"started": False}
    threading.Thread(target=ctx.sync.run_live, args=(min_age,), name="live-sync", daemon=True).start()
    return {"started": True}


@router.get("/sync/status")
def sync_status(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    out = asdict(ctx.sync.status) | {"running": ctx.sync.is_running}
    if out["finished_at"] is None:  # after a restart: what the database remembers
        out["finished_at"] = max((s["last_success"] or 0 for s in ctx.store.get_all_sync_state().values()), default=0) or None
    return out
