"""App settings and data-subject rights (access/export, erasure, audit log)."""

from __future__ import annotations

import json
import threading
from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from .. import __version__
from ..core import guard
from ..core.auth import SetupCode
from ..core.crypto import KeyRing, erase_and_rotate
from ..db.store import AUDIT_KEEP_TOTAL, now
from ..integrations.base import IntegrationError
from ..integrations.openrouter import validate_model
from ..services.profile import HEALTH_FIELDS
from .auth import begin_attempt, check_password
from .deps import AuthSession, Ctx, clear_session_cookies, data_write

router = APIRouter(prefix="/api", tags=["settings"])
_export_lock = threading.Lock()

DEFAULTS: dict[str, Any] = {
    "ai_model": None,
    "ai_zdr": True,
    "ai_only_mistral": True,
    "ai_consent": False,
    "ai_consent_at": None,
    # Sending the training plan came later and needs its own yes; None: never asked.
    "ai_share_plan": None,
    "ai_share_nutrition": None,
    "ai_share_insights": None,
    "ai_history_after": 0,  # chat messages up to this id are no longer sent along
    "retention_days": 730,
    "theme": "dark",
    "sync_minutes": 5,
}


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ai_model: str | None = Field(default=None, max_length=100)
    ai_zdr: bool | None = None
    ai_only_mistral: bool | None = None
    ai_consent: bool | None = None
    ai_share_plan: bool | None = None
    ai_share_nutrition: bool | None = None
    ai_share_insights: bool | None = None
    retention_days: Annotated[int, Field(ge=0, le=3650)] | None = None
    theme: Literal["dark", "light", "system"] | None = None
    sync_minutes: Literal[5, 15, 30, 60] | None = None


class PasswordConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=1, max_length=256)


def _settings(ctx: Ctx) -> dict[str, Any]:
    return DEFAULTS | ctx.store.get_settings()


@router.get("/settings")
def get_settings(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    return _settings(ctx) | {"version": __version__, "demo": ctx.settings.demo_mode}


@router.put("/settings")
def update_settings(body: SettingsUpdate, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    changes = body.model_dump(exclude_none=True)
    if "ai_model" in changes:
        try:
            validate_model(changes["ai_model"])
        except IntegrationError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    with data_write(request, ctx):
        current = _settings(ctx)
        # Consent covers the recipients and retention it was given for. Loosening
        # either needs a new one, sent along with the change.
        widened = any(changes.get(k) is False and current[k] for k in ("ai_zdr", "ai_only_mistral"))
        if widened and current["ai_consent"] and "ai_consent" not in changes:
            changes["ai_consent"] = False
        if "ai_consent" in changes:
            changes["ai_consent_at"] = int(datetime.now(UTC).timestamp()) if changes["ai_consent"] else None
            ctx.store.audit("privacy.ai_consent_" + ("given" if changes["ai_consent"] else "withdrawn"))
        withdrawn = False
        for what in ("plan", "nutrition", "insights"):
            field = f"ai_share_{what}"
            if field not in changes or changes[field] == current[field]:
                continue
            ctx.store.audit(f"privacy.ai_{what}_" + ("shared" if changes[field] else "withheld"))
            if current[field]:  # withdrawn: earlier answers may quote it
                withdrawn = True
        # Also an answer that is still streaming is not stored: it saw the old permission.
        with ctx.guard.change(guard.COACH) if withdrawn else nullcontext():
            if withdrawn:
                changes["ai_history_after"] = ctx.store.last_coach_message_id()
            if changes:
                ctx.store.set_settings(changes)
        if changes:
            ctx.store.audit("settings.updated", ",".join(sorted(changes))[:200])
    return get_settings(ctx, _)


async def _confirm(ctx: Ctx, request: Request, password: str) -> None:
    """Re-authentication for sensitive actions, with the same throttling as login."""
    key = begin_attempt(ctx, request)
    row = ctx.db.conn().execute("SELECT password_hash FROM app_user WHERE id = 1").fetchone()
    if not await check_password(row["password_hash"] if row else None, password):
        ctx.throttle.fail(key)
        ctx.store.audit("privacy.confirm_failed")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Passwort ist falsch.")
    ctx.throttle.success(key)


@router.post("/privacy/export")
async def export(body: PasswordConfirm, request: Request, ctx: Ctx, _: AuthSession) -> Response:
    """Art. 15 / 20 GDPR – all personal data in a machine-readable format."""
    await _confirm(ctx, request, body.password)

    def collect() -> dict[str, Any]:
        far_past, far_future = "1900-01-01", "2999-12-31"
        acts = ctx.store.get_activities(0, 10**11)
        account = dict(ctx.db.conn().execute("SELECT created_at, password_changed_at FROM app_user WHERE id = 1").fetchone() or {})
        return {
            "exported_at": datetime.now(UTC).isoformat(),
            "format": "forma-export-v1",
            "profile": ctx.profile.effective(),
            "settings": _settings(ctx),
            "daily_metrics": ctx.store.get_daily_range(far_past, far_future),
            "intraday": ctx.store.get_intraday_range(far_past, far_future),
            "ai_costs": ctx.store.get_ai_costs(far_past),
            "activities": [{"id": a.id, "source": a.source, "start_ts": a.start_ts, "linked_id": a.linked_id, **a.payload} for a in acts],
            "body_measurements": ctx.store.get_body_range(far_past, far_future),
            "exercise_templates": ctx.store.get_templates(),
            "routines": ctx.store.get_routines(),
            "training_plan": ctx.store.get_plan(),
            "lab_reports": ctx.store.get_lab_reports(),
            "nutrition": ctx.store.get_nutrition_range(far_past, far_future),
            "coach_messages": ctx.store.get_coach_messages(limit=100_000),
            "coach_briefs": ctx.store.get_all_briefs(),
            "sync_state": ctx.store.get_all_sync_state(),
            "connections": {
                "garmin": ctx.store.has_secret("garmin_api_key"),
                "hevy": ctx.store.has_secret("hevy_api_key"),
                "openrouter": ctx.store.has_secret("openrouter_api_key"),
            },
            "account": account,
            "sessions": [{k: v for k, v in x.items() if k != "id"} for x in ctx.sessions.list()],
            "known_devices": ctx.devices.list(),
            "audit_log": ctx.store.get_audit(limit=AUDIT_KEEP_TOTAL),
            "damaged_records": ctx.store.damaged_records(),
            "notes": "Nicht enthalten: Passwort-Hash, Sitzungs- und Geräte-Tokens, API-Schlüssel. "
            "Aufbewahrte Laborbefunde (file_size) lassen sich unter Körper → Blutwerte als PDF herunterladen.",
        }

    def build() -> bytes:
        return json.dumps(collect(), ensure_ascii=False, separators=(",", ":")).encode()

    # Holds everything in memory at once: several in parallel could exhaust the container.
    if not _export_lock.acquire(blocking=False):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Es läuft bereits ein Export. Bitte kurz warten.")
    try:
        data = await run_in_threadpool(build)
    finally:
        _export_lock.release()
    ctx.store.audit("privacy.export")
    filename = f"forma-export-{datetime.now(UTC).strftime('%Y%m%d')}.json"
    return Response(
        data,
        media_type="application/json",
        headers={"content-disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/privacy/erase-health")
async def erase_health(body: PasswordConfirm, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    """Delete all synchronised health data and coach history; keeps account and connections."""
    await _confirm(ctx, request, body.password)

    def erase() -> bool:
        with ctx.sync.paused() as ok:  # no sync may write while (or right after) we delete
            if ok:
                # Late writes (a coach answer still streaming, a briefing) are dropped.
                with ctx.guard.change(guard.DATA, guard.COACH):
                    ctx.store.erase_health_data(HEALTH_FIELDS)
                    # The next automatic sync waits its normal interval, so there
                    # is time to disconnect a source first.
                    for state in ("full", "garmin_live"):
                        ctx.store.update_sync_state(state, last_attempt=now(), last_success=now())
                ctx.db.vacuum()
            return ok

    if not await run_in_threadpool(erase):
        raise HTTPException(status.HTTP_409_CONFLICT, "Bitte warten, bis die Synchronisation beendet ist.")
    ctx.store.audit("privacy.health_data_erased")
    return {"ok": True}


@router.post("/privacy/erase-all")
async def erase_all(body: PasswordConfirm, request: Request, response: Response, ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    """Art. 17 GDPR – irreversibly wipe everything and return to first-run state."""
    await _confirm(ctx, request, body.password)

    def erase() -> tuple[bool, bool]:
        with ctx.sync.paused() as ok:
            if not ok:
                return False, False
            # Every late write (coach answer, briefing, a key being validated,
            # a Garmin profile) from before the reset is dropped.
            with ctx.guard.change(*guard.ALL_SCOPES):
                # Old copies of the database (backups, snapshots) must not stay
                # decryptable with the key that is still on disk.
                new_key = erase_and_rotate(ctx.settings.key_file, ctx.settings.master_key_b64, ctx.store.erase_everything)
                ctx.integrations.garmin.forget_token()
                ctx.throttle.forget_trusted()
                if new_key is not None:
                    ctx.store.keys = KeyRing(new_key)
                ctx.store.write_key_check()
            return True, new_key is not None

    done, rotated = await run_in_threadpool(erase)
    if not done:
        raise HTTPException(status.HTTP_409_CONFLICT, "Bitte warten, bis die Synchronisation beendet ist.")
    ctx.setup_code = SetupCode(ctx.settings.setup_code)
    ctx.setup_code.announce()
    clear_session_cookies(response)
    # key_rotated is False when the key comes from FORMA_MASTER_KEY or a
    # read-only file: the operator has to replace it, otherwise old backups stay decryptable.
    return {"ok": True, "key_rotated": rotated}


@router.get("/privacy/audit")
def audit(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    return {"events": ctx.store.get_audit(limit=200)}
