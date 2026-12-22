"""Nutrition: overview and import of a MyFitnessPal export."""

from __future__ import annotations

import asyncio
import re
import threading
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool

from ..core.ratelimit import RateLimiter
from ..services.nutrition_file import MAX_FILE_BYTES, ImportFileError, read_export
from .deps import AuthSession, Ctx, data_write

router = APIRouter(prefix="/api/nutrition", tags=["nutrition"])
BODY_LIMITS = ((re.compile(r"/api/nutrition/import"), MAX_FILE_BYTES),)
UPLOAD_TIMEOUT_S = 60
_limiter = RateLimiter(limit=20, window_s=600)
_importing = threading.Lock()  # one file at a time, from the first byte on


@router.get("")
def overview(ctx: Ctx, _: AuthSession, days: Annotated[int, Query(ge=7, le=365)] = 28) -> dict[str, Any]:
    return ctx.nutrition.overview(days)


@router.post("/import")
async def import_file(request: Request, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    """Replaces the days of the period the file covers; other days stay."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Bitte die Export-Datei auswählen.")
    if not _limiter.allow():
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Zu viele Dateien in kurzer Zeit. Bitte in ein paar Minuten erneut versuchen."
        )
    if not _importing.acquire(blocking=False):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Es wird gerade schon eine Datei verarbeitet. Bitte kurz warten.")
    try:
        try:
            async with asyncio.timeout(UPLOAD_TIMEOUT_S):
                data = await request.body()
        except TimeoutError as exc:
            raise HTTPException(status.HTTP_408_REQUEST_TIMEOUT, "Das Hochladen hat zu lange gedauert.") from exc

        def work() -> dict[str, Any]:
            found = read_export(data)
            days = found["days"]
            with data_write(request, ctx):
                ctx.store.replace_nutrition(days, complete=found["skipped"] == 0)
                ctx.store.audit("nutrition.imported", f"{len(days)} Tage")
            return {
                "days": len(days),
                "first": min(days),
                "last": max(days),
                "skipped": found["skipped"],
                "kilojoule": found["kilojoule"],
            }

        try:
            return await run_in_threadpool(work)
        except ImportFileError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    finally:
        _importing.release()


@router.delete("")
def delete_import(request: Request, ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    """Removes what was imported; calories from Garmin belong to the daily values."""
    with data_write(request, ctx):
        ctx.store.delete_nutrition()
        ctx.store.audit("nutrition.deleted")
    return {"ok": True}
