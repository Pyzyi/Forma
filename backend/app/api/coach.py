"""AI coach endpoints: context preview, streaming chat and daily brief."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ..core import guard
from ..integrations.base import IntegrationError
from ..services.coach import MAX_USER_MESSAGE, privacy_from_settings
from .deps import AuthSession, Ctx

router = APIRouter(prefix="/api/coach", tags=["coach"])
log = logging.getLogger(__name__)


class ChatBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=MAX_USER_MESSAGE)


def _ready(ctx: Ctx) -> tuple[str, str, dict[str, Any]]:
    settings = ctx.store.get_settings()
    if not settings.get("ai_consent"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Bitte zuerst der Datenübermittlung an den KI-Anbieter zustimmen.")
    key = ctx.store.get_secret("openrouter_api_key")
    model = settings.get("ai_model")
    if not key or not model:
        raise HTTPException(status.HTTP_409_CONFLICT, "Kein KI-Anbieter konfiguriert.")
    if not ctx.ai_limiter.allow():
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Zu viele KI-Anfragen. Bitte kurz warten.")
    return key, model, settings


def _record_cost(ctx: Ctx, kind: str, usd: float | None, data_generation: int) -> None:
    if usd is None:
        return  # aborted before OpenRouter reported it; the account total still has it
    with ctx.guard.current((guard.DATA,), (data_generation,)) as ok:
        if ok:
            ctx.store.add_ai_cost(date.today().isoformat(), kind, usd)


@router.get("/status")
def coach_status(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    s = ctx.store.get_settings()
    return {
        "configured": ctx.store.has_secret("openrouter_api_key") and bool(s.get("ai_model")),
        "consent": bool(s.get("ai_consent")),
        "model": s.get("ai_model"),
        # The user agreed before Forma had a training plan: ask once whether it may be sent.
        "ask_plan": bool(s.get("ai_consent")) and s.get("ai_share_plan") is None and ctx.store.get_plan() is not None,
        "ask_nutrition": bool(s.get("ai_consent")) and s.get("ai_share_nutrition") is None and ctx.nutrition.has_data(),
        "ask_insights": bool(s.get("ai_consent"))
        and s.get("ai_share_insights") is None
        and bool(ctx.insights.for_coach(bool(s.get("ai_share_nutrition")))),
    }


@router.get("/context")
def context_preview(ctx: Ctx, _: AuthSession) -> dict[str, str]:
    """Exactly the data block that would be sent to the model (transparency)."""
    return {"context": ctx.coach.build_context(preview=True)}


@router.get("/messages")
def messages(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    return {"messages": ctx.store.get_coach_messages(limit=200)}


@router.delete("/messages")
def clear_messages(ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    with ctx.guard.change(guard.COACH):  # an answer still streaming is not stored afterwards
        ctx.store.clear_coach_messages()
    ctx.store.audit("coach.history_cleared")
    return {"ok": True}


@router.post("/chat")
def chat(body: ChatBody, ctx: Ctx, _: AuthSession) -> StreamingResponse:
    key, model, settings = _ready(ctx)
    message = "".join(ch for ch in body.message if ch.isprintable() or ch == "\n").strip()
    if not message:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Leere Nachricht.")
    token = ctx.guard.token(guard.DATA, guard.COACH)
    prompt = ctx.coach.chat_messages(message)
    with ctx.guard.current((guard.DATA, guard.COACH), token) as ok:
        if ok:
            ctx.store.add_coach_message("user", message)
    privacy = privacy_from_settings(settings)

    def generate() -> Iterator[bytes]:
        parts: list[str] = []
        try:
            with ctx.integrations.openrouter(key) as client:
                try:
                    for delta in client.stream(model, prompt, privacy):
                        parts.append(delta)
                        yield (json.dumps({"delta": delta}) + "\n").encode()
                finally:
                    _record_cost(ctx, "chat", client.last_cost, token[0])
            yield b'{"done": true}\n'
        except IntegrationError as exc:
            yield (json.dumps({"error": str(exc)}) + "\n").encode()
        except Exception:
            log.exception("coach stream failed")
            yield b'{"error": "Interner Fehler im Coach."}\n'
        finally:
            answer = "".join(parts).strip()
            # Not stored if the user erased their data or cleared the chat meanwhile.
            with ctx.guard.current((guard.DATA, guard.COACH), token) as ok:
                if answer and ok:
                    ctx.store.add_coach_message("assistant", answer[:20_000])

    return StreamingResponse(generate(), media_type="application/x-ndjson", headers={"x-accel-buffering": "no"})


@router.get("/brief")
def get_brief(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    return {"brief": ctx.store.get_brief(date.today().isoformat())}


@router.post("/brief")
async def create_brief(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    key, model, settings = _ready(ctx)
    privacy = privacy_from_settings(settings)
    token = ctx.guard.token(guard.DATA)

    def run() -> dict[str, Any]:
        with ctx.integrations.openrouter(key) as client:
            try:
                raw = client.complete(model, ctx.coach.brief_messages(), privacy)
            finally:
                _record_cost(ctx, "brief", client.last_cost, token[0])
        return ctx.coach.parse_brief(raw)

    try:
        brief = await run_in_threadpool(run)
    except IntegrationError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    today = date.today().isoformat()
    with ctx.guard.current((guard.DATA,), token) as ok:
        if not ok:
            raise HTTPException(status.HTTP_409_CONFLICT, "Die Daten wurden zwischenzeitlich gelöscht.")
        ctx.store.set_brief(today, brief, model)
    return {"brief": ctx.store.get_brief(today)}
