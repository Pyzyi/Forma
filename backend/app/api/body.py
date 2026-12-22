"""Body measurements."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from ..services.body import LIMITS, MAX_ENTRIES, BodyError
from .deps import AuthSession, Ctx, data_write

router = APIRouter(prefix="/api/body", tags=["body"])

EntryId = Annotated[str, Path(pattern=r"^manual:[0-9a-f]{16}$")]
Metric = Literal[
    "weight_kg", "fat_percent", "muscle_mass_kg", "systolic", "diastolic", "pulse",
    "neck_cm", "shoulder_cm", "chest_cm", "waist_cm", "abdomen_cm", "hips_cm",
    "left_arm_cm", "right_arm_cm", "left_forearm_cm", "right_forearm_cm",
    "left_thigh_cm", "right_thigh_cm", "left_calf_cm", "right_calf_cm",
]  # fmt: skip


class EntryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: date
    values: Annotated[dict[Metric, Annotated[float, Field(allow_inf_nan=False)]], Field(max_length=len(LIMITS))]
    fat_method: Literal["scale", "caliper", "dexa"] | None = None
    note: str | None = Field(default=None, max_length=200)


@router.get("")
def overview(ctx: Ctx, _: AuthSession, days: Annotated[int, Query(ge=30, le=36500)] = 180) -> dict[str, Any]:
    return ctx.body.overview(days)


def _save(entry_id: str | None, body: EntryBody, request: Request, ctx: Ctx) -> dict[str, str]:
    note = "".join(ch for ch in body.note or "" if ch.isprintable()).strip()
    with data_write(request, ctx):
        if entry_id and not ctx.store.has_manual_body(entry_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Diesen Eintrag gibt es nicht mehr.")
        if not entry_id and ctx.store.count_manual_body() >= MAX_ENTRIES:
            raise HTTPException(status.HTTP_409_CONFLICT, "Zu viele Einträge. Lösche zuerst alte.")
        try:
            saved = ctx.body.save(entry_id, body.day, {str(k): v for k, v in body.values.items()}, body.fat_method, note or None)
        except BodyError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        ctx.store.audit("body.saved")
    return {"id": saved}


@router.post("/entries")
def add_entry(body: EntryBody, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, str]:
    return _save(None, body, request, ctx)


@router.put("/entries/{entry_id}")
def change_entry(entry_id: EntryId, body: EntryBody, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, str]:
    return _save(entry_id, body, request, ctx)


@router.delete("/entries/{entry_id}")
def delete_entry(entry_id: EntryId, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    with data_write(request, ctx):
        if not ctx.store.delete_manual_body(entry_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Diesen Eintrag gibt es nicht mehr.")
        ctx.store.audit("body.deleted")
    return {"ok": True}
