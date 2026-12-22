"""Connecting data sources (Garmin, Hevy) and the AI provider (OpenRouter)."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from ..core import guard
from ..core.guard import Token
from ..core.ratelimit import RateLimiter
from ..integrations.base import IntegrationError
from ..services.sync import GARMIN_STATE, NOTICE
from .deps import AuthSession, Ctx

router = APIRouter(prefix="/api", tags=["connections"])

_connect_limiter = RateLimiter(limit=8, window_s=300)  # protects upstream accounts from lock-outs
_models_cache: dict[str, Any] = {"at": 0.0, "models": []}
_models_lock = threading.Lock()
MODELS_TTL_S = 6 * 3600
# fingerprint of the key → (time, figures, error); replaced as a whole
_usage_cache: dict[str, tuple[float, dict[str, Any] | None, str | None]] = {}
_usage_lock = threading.Lock()


class ApiKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: str = Field(min_length=8, max_length=256)


class GarminKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: str = Field(min_length=16, max_length=1024)


def _integration_error(exc: IntegrationError) -> HTTPException:
    code = status.HTTP_400_BAD_REQUEST if exc.auth else status.HTTP_502_BAD_GATEWAY
    if exc.rate_limited:
        code = status.HTTP_429_TOO_MANY_REQUESTS
    return HTTPException(code, str(exc))


def _limit() -> None:
    if not _connect_limiter.allow():
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Zu viele Verbindungsversuche. Bitte kurz warten.")


def _source_state(ctx: Ctx, source: str, secret: str) -> dict[str, Any]:
    st = ctx.store.get_sync_state(source)
    if source == "garmin":  # the quick refresh keeps its own record
        live = ctx.store.get_sync_state("garmin_live")
        for key in ("last_success", "last_attempt"):
            st[key] = max(st[key] or 0, live[key] or 0) or None
        st["last_error"] = live["last_error"] or st["last_error"]
    err = st["last_error"] or None
    return {
        "connected": ctx.store.has_secret(secret),
        "last_success": st["last_success"],
        "last_attempt": st["last_attempt"],
        "needs_reauth": bool(err and err.startswith("auth:")),
        "last_error": err.removeprefix("auth:").removeprefix(NOTICE) if err else None,
    }


@router.get("/connections")
def connections(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    settings = ctx.store.get_settings()
    return {
        "garmin": {
            **_source_state(ctx, "garmin", "garmin_api_key"),
            "key_expires_at": ctx.integrations.garmin.key_expires_at(ctx.store.get_secret("garmin_api_key")),
        },
        "hevy": _source_state(ctx, "hevy", "hevy_api_key"),
        "openrouter": {"connected": ctx.store.has_secret("openrouter_api_key"), "model": settings.get("ai_model")},
    }


_CHANGED = "Die Daten wurden zwischenzeitlich gelöscht oder die Verbindung geändert. Bitte erneut verbinden."


def _store_key(ctx: Ctx, scope: str, token: Token, store: Callable[[], None]) -> Token:
    """Persist a freshly validated key – unless the data were erased or the
    connection changed while the provider was being asked. Returns the token
    for follow-up writes, taken under the same lock."""
    with ctx.guard.current((guard.DATA, scope), token) as ok:
        if not ok:
            raise HTTPException(status.HTTP_409_CONFLICT, _CHANGED)
        with ctx.guard.change(scope):
            store()
        return ctx.guard.token(guard.DATA, scope)


def _detect_garmin_profile(ctx: Ctx, key: str, token: Token) -> list[str]:
    """Pull what Garmin knows right away, so onboarding only asks for the rest."""
    try:
        session = ctx.integrations.garmin.session(key)
        try:
            profile = session.profile()
        finally:
            session.close()
    except IntegrationError:
        return []
    with ctx.guard.current((guard.DATA, guard.GARMIN), token) as ok:
        if not ok:
            return []
        ctx.profile.apply_synced(profile, "garmin")
    return sorted(profile)


@router.post("/connections/garmin")
async def connect_garmin(body: GarminKey, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    _limit()
    key = body.api_key.strip()
    token = ctx.guard.token(guard.DATA, guard.GARMIN)
    try:
        await run_in_threadpool(ctx.integrations.garmin.validate, key)
    except IntegrationError as exc:
        ctx.store.audit("connection.garmin_failed")
        raise _integration_error(exc) from exc

    def store() -> None:
        ctx.store.set_secret("garmin_api_key", key)
        # Start over: the new key may give access to data the old one was refused.
        for name in GARMIN_STATE:
            ctx.store.reset_sync_state(name)
        ctx.store.reopen_intraday()
        ctx.sync.clear_backoff()

    stored = _store_key(ctx, guard.GARMIN, token, store)
    ctx.store.audit("connection.garmin_connected")
    detected = await run_in_threadpool(_detect_garmin_profile, ctx, key, stored)
    return {"status": "connected", "detected": detected}


@router.delete("/connections/garmin")
def disconnect_garmin(ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    with ctx.guard.change(guard.GARMIN):  # a running sync stops writing
        ctx.store.delete_secret("garmin_api_key")
        ctx.integrations.garmin.forget_token()
        for name in GARMIN_STATE:
            ctx.store.reset_sync_state(name)
    ctx.store.audit("connection.garmin_disconnected")
    return {"ok": True}


@router.post("/connections/hevy")
async def connect_hevy(body: ApiKey, ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    _limit()
    key = body.api_key.strip()
    token = ctx.guard.token(guard.DATA, guard.HEVY)

    def check() -> None:
        with ctx.integrations.hevy(key) as client:
            client.validate()

    try:
        await run_in_threadpool(check)
    except IntegrationError as exc:
        ctx.store.audit("connection.hevy_failed")
        raise _integration_error(exc) from exc

    def store() -> None:
        ctx.store.set_secret("hevy_api_key", key)
        for name in ("hevy", "hevy_templates", "live_workouts", "full"):
            ctx.store.reset_sync_state(name)

    _store_key(ctx, guard.HEVY, token, store)
    ctx.store.audit("connection.hevy_connected")
    return {"ok": True}


@router.delete("/connections/hevy")
def disconnect_hevy(ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    with ctx.guard.change(guard.HEVY):
        ctx.store.delete_secret("hevy_api_key")
        ctx.store.reset_sync_state("hevy")
        ctx.store.reset_sync_state("hevy_templates")
    ctx.store.audit("connection.hevy_disconnected")
    return {"ok": True}


@router.post("/connections/openrouter")
async def connect_openrouter(body: ApiKey, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    _limit()
    key = body.api_key.strip()
    token = ctx.guard.token(guard.DATA, guard.OPENROUTER)

    def check() -> list[dict[str, Any]]:
        with ctx.integrations.openrouter(key) as client:
            client.validate()
            return list(client.mistral_models())

    try:
        models = await run_in_threadpool(check)
    except IntegrationError as exc:
        ctx.store.audit("connection.openrouter_failed")
        raise _integration_error(exc) from exc

    def store() -> None:
        ctx.store.set_secret("openrouter_api_key", key)
        if models and not ctx.store.get_settings().get("ai_model"):
            ctx.store.set_settings({"ai_model": models[0]["id"]})

    _store_key(ctx, guard.OPENROUTER, token, store)
    with _models_lock:
        _models_cache.update(at=time.monotonic(), models=models)
    ctx.store.audit("connection.openrouter_connected")
    return {"ok": True, "models": models}


@router.delete("/connections/openrouter")
def disconnect_openrouter(ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    with ctx.guard.change(guard.OPENROUTER):
        ctx.store.delete_secret("openrouter_api_key")
        _usage_cache.clear()
    ctx.store.audit("connection.openrouter_disconnected")
    return {"ok": True}


@router.get("/ai/models")
async def ai_models(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    with _models_lock:
        fresh = time.monotonic() - _models_cache["at"] < MODELS_TTL_S and _models_cache["models"]
        if fresh:
            return {"models": _models_cache["models"]}
    key = ctx.store.get_secret("openrouter_api_key")
    if not key:
        return {"models": []}

    def fetch() -> list[dict[str, Any]]:
        with ctx.integrations.openrouter(key) as client:
            return list(client.mistral_models())

    try:
        models = await run_in_threadpool(fetch)
    except IntegrationError as exc:
        raise _integration_error(exc) from exc
    with _models_lock:
        _models_cache.update(at=time.monotonic(), models=models)
    return {"models": models}


_COST_DAYS = 30
_USAGE_TTL_S = 60


@router.get("/ai/costs")
async def ai_costs(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    """What the coach cost: the account figures from OpenRouter plus our own
    record per day and purpose."""
    today = date.today()
    first = min(today - timedelta(days=_COST_DAYS - 1), today.replace(day=1))
    rows = ctx.store.get_ai_costs(first.isoformat())
    month = today.replace(day=1).isoformat()
    account, error = await run_in_threadpool(_account_usage, ctx)
    days = [(today - timedelta(days=_COST_DAYS - 1 - i)).isoformat() for i in range(_COST_DAYS)]
    per_day: dict[str, float] = dict.fromkeys(days, 0.0)
    kinds = {k: {"requests": 0, "usd": 0.0} for k in ("chat", "brief")}
    for r in rows:
        if r["day"] in per_day:
            per_day[r["day"]] += r["usd"]
        if r["day"] >= month and r["kind"] in kinds:
            kinds[r["kind"]]["requests"] += r["requests"]
            kinds[r["kind"]]["usd"] += r["usd"]
    return {
        "account": account,
        "error": error,
        "days": days,
        "per_day": [round(per_day[d], 5) for d in days],
        "month": kinds,
        "recorded": bool(rows),
    }


def _account_usage(ctx: Ctx) -> tuple[dict[str, Any] | None, str | None]:
    """(figures, error), also errors, answered from memory for a minute. While one
    request waits for OpenRouter, others get the previous answer instead of
    queueing up behind it."""
    key = ctx.store.get_secret("openrouter_api_key")
    if not key:
        return None, None
    fingerprint = hashlib.sha256(key.encode()).hexdigest()
    known = _usage_cache.get(fingerprint)
    if known and time.monotonic() - known[0] < _USAGE_TTL_S:
        return known[1], known[2]
    if not _usage_lock.acquire(blocking=False):
        return (known[1], known[2]) if known else (None, "Die Zahlen werden gerade geladen.")
    try:
        usage, error = None, None
        try:
            with ctx.integrations.openrouter(key) as client:
                usage = client.usage()
        except IntegrationError as exc:
            error = str(exc)
        _usage_cache.clear()
        _usage_cache[fingerprint] = (time.monotonic(), usage, error)
        return usage, error
    finally:
        _usage_lock.release()
