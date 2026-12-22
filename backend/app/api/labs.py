"""Laboratory reports: reading a PDF, checking, storing."""

from __future__ import annotations

import asyncio
import re
import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Path, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import Base64Bytes, BaseModel, ConfigDict, Field, ValidationError

from ..core import guard
from ..core.crypto import DecryptionError
from ..core.ratelimit import RateLimiter
from ..integrations.base import IntegrationError
from ..services.coach import privacy_from_settings
from ..services.lab_catalog import MARKERS, find_marker, tidy_unit
from ..services.lab_parser import MAX_VALUES, result_key, shareable
from ..services.labs import MAX_PDF_BYTES, PdfError, assign_messages, clean_jpeg, parse_assigned, read_pdf, read_pictures
from .coach import _ready, _record_cost
from .deps import AuthSession, Ctx, data_write

router = APIRouter(prefix="/api/labs", tags=["labs"])

# Everything else keeps the small default limit (see main.py). A PDF is read only
# after the session has been checked.
BODY_LIMITS = (
    (re.compile(r"/api/labs/read|/api/labs/[0-9a-f]{16}/file"), MAX_PDF_BYTES),
    (re.compile(r"/api/labs/scan"), 10 * 1024 * 1024),
    (re.compile(r"/api/labs(?:/[0-9a-f]{16}|/assign)?"), 64 * 1024),
)
MAX_REPORTS = 1000
_read_limiter = RateLimiter(limit=20, window_s=600)
_scan_limiter = RateLimiter(limit=10, window_s=600)  # each one costs up to twelve requests
MAX_PICTURES = 6
MAX_KEPT_BYTES = 200 * 1024 * 1024
UPLOAD_TIMEOUT_S = 90
_reading = threading.Lock()  # one PDF at a time, from the first byte on: each may take 200 MB of memory
_scanning = threading.Lock()  # one scan at a time
# Checked before parsing: other JSON of this size could take a hundred times the memory.
_PICTURES_JSON = re.compile(rb'\s*\{\s*"pictures"\s*:\s*\[\s*"[A-Za-z0-9+/=]*"(?:\s*,\s*"[A-Za-z0-9+/=]*"){0,5}\s*\]\s*\}\s*')

ReportId = Annotated[str, Path(pattern=r"^[0-9a-f]{16}$")]
Amount = Annotated[float, Field(ge=0, le=1e7, allow_inf_nan=False)]


class LabValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    comparator: Literal["<", ">"] | None = None
    value: Amount
    unit: str = Field(default="", max_length=20)
    ref_low: Amount | None = None
    ref_high: Amount | None = None


class ReportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: date
    note: str | None = Field(default=None, max_length=200)
    values: Annotated[list[LabValue], Field(min_length=1, max_length=MAX_VALUES)]


class LinesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lines: Annotated[list[Annotated[str, Field(min_length=4, max_length=200)]], Field(min_length=1, max_length=60)]


class PicturesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pictures: Annotated[list[Base64Bytes], Field(min_length=1, max_length=MAX_PICTURES)]


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", "".join(ch if ch.isprintable() else " " for ch in value)).strip()


def _payload(body: ReportBody) -> dict[str, Any]:
    if not date(1950, 1, 1) <= body.day <= date.today() + timedelta(days=1):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Bitte ein gültiges Datum der Blutabnahme angeben.")
    values: list[dict[str, Any]] = []
    seen: set[str] = set()
    for v in body.values:
        name = _clean(v.name)
        if not name:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Ein Wert hat keinen Namen.")
        if v.ref_low is not None and v.ref_high is not None and v.ref_low > v.ref_high:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{name}: Der Referenzbereich ist vertauscht.")
        marker = find_marker(name)
        row = v.model_dump() | {"name": MARKERS[marker].label if marker else name, "marker": marker, "unit": tidy_unit(_clean(v.unit))}
        key = result_key(row)
        if key in seen:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{row['name']} ist doppelt. Bitte eine Zeile entfernen.")
        seen.add(key)
        values.append(row)
    return {"values": values, "note": _clean(body.note or "") or None}


@router.get("")
def overview(ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    return ctx.labs.overview()


@router.get("/markers")
def markers(_: AuthSession) -> dict[str, Any]:
    """Names offered while typing."""
    return {"names": sorted((m.label for m in MARKERS.values()), key=str.lower)}


@contextmanager
def _one_at_a_time(lock: threading.Lock = _reading) -> Iterator[None]:
    if not lock.acquire(blocking=False):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Es wird gerade schon ein Befund verarbeitet. Bitte kurz warten.")
    try:
        yield
    finally:
        lock.release()


async def _upload(request: Request) -> bytes:
    try:
        async with asyncio.timeout(UPLOAD_TIMEOUT_S):
            return await request.body()
    except TimeoutError as exc:
        raise HTTPException(status.HTTP_408_REQUEST_TIMEOUT, "Das Hochladen hat zu lange gedauert.") from exc


async def _pdf(request: Request) -> bytes:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/pdf":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Bitte eine PDF-Datei auswählen.")
    data = await _upload(request)
    if b"%PDF-" not in data[:1024]:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Das ist keine PDF-Datei.")
    return data


@router.post("/read")
async def read(request: Request, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    """Values found in the PDF. Nothing is stored and nothing leaves the server."""
    if not _read_limiter.allow():
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Zu viele Dateien in kurzer Zeit. Bitte in ein paar Minuten erneut versuchen."
        )

    def work(data: bytes) -> dict[str, Any]:
        result = read_pdf(data)
        with data_write(request, ctx):
            ctx.store.audit("labs.read")
        return result

    with _one_at_a_time():
        try:
            return await run_in_threadpool(work, await _pdf(request))
        except PdfError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.post("/assign")
def assign(body: LinesBody, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    """Ask the model about the lines the user has seen and chosen – and only those."""
    lines = [_clean(x) for x in body.lines]
    if not all(shareable(x) for x in lines):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Eine Zeile sieht nicht nach einem Laborwert aus und wird nicht gesendet."
        )
    key, model, settings = _ready(ctx)
    token = ctx.guard.token(guard.DATA)
    ctx.store.audit("privacy.labs_lines_sent", str(len(lines)))
    try:
        with ctx.integrations.openrouter(key) as client:
            try:
                raw = client.complete(model, assign_messages(lines), privacy_from_settings(settings), 4000)
            finally:
                _record_cost(ctx, "labs", client.last_cost, token[0])
        return {"values": parse_assigned(raw, lines)}
    except IntegrationError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc


@router.post("/scan")
async def scan(request: Request, ctx: Ctx, _: AuthSession) -> dict[str, Any]:
    """Have the model read the sections of a scan or photo the user has cut out. Nothing is stored."""

    def work(raw: bytes) -> dict[str, Any]:
        if not _scan_limiter.allow():
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS, "Zu viele Bilder in kurzer Zeit. Bitte in ein paar Minuten erneut versuchen."
            )
        try:
            if not _PICTURES_JSON.fullmatch(raw):
                raise ValueError
            pictures = [clean_jpeg(p) for p in PicturesBody.model_validate_json(raw).pictures]
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Die Bilder lassen sich nicht lesen.") from exc
        key, _model, settings = _ready(ctx)
        token = ctx.guard.token(guard.DATA)
        ctx.store.audit("privacy.labs_pictures_sent", str(len(pictures)))
        try:
            with ctx.integrations.openrouter(key) as client:
                return read_pictures(
                    client,
                    privacy_from_settings(settings),
                    pictures,
                    paid=lambda usd: _record_cost(ctx, "labs", usd, token[0]),
                    allowed=lambda: bool(ctx.store.get_settings().get("ai_consent")),
                ) | {"scans": []}
        except IntegrationError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Bitte ein Bild auswählen.")
    with _one_at_a_time(_scanning):
        return await run_in_threadpool(work, await _upload(request))


def _known(ctx: Ctx, report_id: str) -> None:
    if not ctx.store.has_lab_report(report_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Diesen Befund gibt es nicht mehr.")


@router.post("")
def add_report(body: ReportBody, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, str]:
    payload = _payload(body)
    report_id = secrets.token_hex(8)
    with data_write(request, ctx):
        if ctx.store.count_lab_reports() >= MAX_REPORTS:
            raise HTTPException(status.HTTP_409_CONFLICT, "Zu viele Befunde. Lösche zuerst alte.")
        ctx.store.set_lab_report(report_id, body.day.isoformat(), payload)
        ctx.store.audit("labs.saved")
    return {"id": report_id}


@router.put("/{report_id}")
def change_report(report_id: ReportId, body: ReportBody, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, str]:
    payload = _payload(body)
    with data_write(request, ctx):
        _known(ctx, report_id)
        ctx.store.set_lab_report(report_id, body.day.isoformat(), payload)
        ctx.store.audit("labs.saved")
    return {"id": report_id}


@router.delete("/{report_id}")
def delete_report(report_id: ReportId, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    with data_write(request, ctx):
        _known(ctx, report_id)
        ctx.store.delete_lab_report(report_id)
        ctx.store.audit("labs.deleted")
    return {"ok": True}


@router.put("/{report_id}/file")
async def keep_file(report_id: ReportId, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, bool]:

    def store(pdf: bytes) -> None:
        with data_write(request, ctx):
            _known(ctx, report_id)
            if ctx.store.lab_files_size(without=report_id) + len(pdf) > MAX_KEPT_BYTES:
                raise HTTPException(status.HTTP_409_CONFLICT, "Der Platz für aufbewahrte PDFs (200 MB) ist voll.")
            ctx.store.set_lab_file(report_id, pdf)

    with _one_at_a_time():
        await run_in_threadpool(store, await _pdf(request))
    return {"ok": True}


@router.get("/{report_id}/file")
def get_file(report_id: ReportId, ctx: Ctx, _: AuthSession) -> Response:
    try:
        pdf = ctx.store.get_lab_file(report_id)
    except DecryptionError as exc:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Die gespeicherte PDF ist beschädigt.") from exc
    if pdf is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Zu diesem Befund ist keine PDF gespeichert.")
    # Always a download, never shown inside the app's own origin.
    return Response(pdf, media_type="application/pdf", headers={"content-disposition": f'attachment; filename="befund-{report_id}.pdf"'})


@router.delete("/{report_id}/file")
def delete_file(report_id: ReportId, request: Request, ctx: Ctx, _: AuthSession) -> dict[str, bool]:
    with data_write(request, ctx):
        ctx.store.delete_lab_file(report_id)
    return {"ok": True}
