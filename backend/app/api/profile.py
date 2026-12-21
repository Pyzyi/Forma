"""Profile (with data provenance) and onboarding completion."""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..services.profile import FIELDS, GOALS, SPORTS, ProfileValidationError
from .deps import AuthSession, Ctx, data_write

router = APIRouter(prefix="/api", tags=["profile"])


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(max_length=len(FIELDS))

    @field_validator("values")
    @classmethod
    def _known_fields(cls, v: dict[str, Any]) -> dict[str, Any]:
        # Reject unknown keys here, so attacker-chosen keys never reach messages or logs.
        if not set(v) <= FIELDS.keys():
            raise ValueError("unknown field")
        return v


class ResetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str = Field(max_length=40)

    @field_validator("field")
    @classmethod
    def _known_field(cls, v: str) -> str:
        if v not in FIELDS:
            raise ValueError("unknown field")
        return v


def _view(ctx: Ctx) -> dict[str, Any]:
    body = ctx.analytics.latest_body()
    return {
        "fields": ctx.profile.effective(body),
        "missing_required": ctx.profile.missing_required(body),
        "options": {"goals": list(GOALS), "sports": list(SPORTS)},
    }


@router.get("/profile")
def get_profile(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    return _view(ctx)


@router.put("/profile")
def update_profile(body: ProfileUpdate, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    try:
        with data_write(request, ctx):
            ctx.profile.update_manual(body.values)
            ctx.store.audit("profile.updated", ",".join(sorted(body.values))[:200])
    except ProfileValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return _view(ctx)


@router.post("/profile/reset")
def reset_field(body: ResetBody, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    try:
        with data_write(request, ctx):
            ctx.profile.reset_to_synced(body.field)
    except ProfileValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return _view(ctx)


@router.post("/onboarding/complete")
def complete_onboarding(request: Request, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    missing = ctx.profile.missing_required(ctx.analytics.latest_body())
    if missing:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, {"message": "Pflichtangaben fehlen.", "missing": missing})
    if not (ctx.store.has_secret("garmin_api_key") or ctx.store.has_secret("hevy_api_key")):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Bitte mindestens Garmin oder Hevy verbinden.")
    with data_write(request, ctx):
        ctx.store.set_meta("onboarding_complete", "1")
        ctx.store.audit("onboarding.completed")
    if not ctx.sync.is_running:
        threading.Thread(target=ctx.sync.run, name="initial-sync", daemon=True).start()
    return {"ok": True}
