"""ASGI application factory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.gzip import GZipMiddleware
from starlette.staticfiles import StaticFiles

from . import __version__
from .api import auth, coach, connections, data, profile
from .api import settings as settings_api
from .config import Settings, load_settings
from .context import AppContext, build_context
from .core.http import HostValidationMiddleware, SecurityHeadersMiddleware
from .core.ratelimit import BodySizeLimitMiddleware

log = logging.getLogger("forma")


def _configure_logging(level: str) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Third-party libraries log request URLs/bodies at DEBUG/INFO – keep them quiet.
    for noisy in ("httpx", "httpcore", "curl_cffi", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # garminconnect includes account identifiers in its error messages; our
    # connector reports failures itself without personal data.
    logging.getLogger("garminconnect").setLevel(logging.CRITICAL)


async def _scheduler(ctx: AppContext) -> None:
    await asyncio.sleep(20)
    interval = ctx.settings.sync_interval_minutes * 60
    while True:
        try:
            ctx.sessions.purge_expired()
            if ctx.onboarding_complete and not ctx.sync.is_running:
                await run_in_threadpool(ctx.sync.run)
        except Exception:
            log.exception("scheduled sync failed")
        await asyncio.sleep(interval)


class _SelectiveGZip:
    """GZip everything except the streaming coach endpoint (would buffer chunks)."""

    def __init__(self, app: object) -> None:
        self.raw = app
        self.gzip = GZipMiddleware(app, minimum_size=1024)  # type: ignore[arg-type]

    async def __call__(self, scope: dict, receive: object, send: object) -> None:  # type: ignore[type-arg]
        if scope["type"] == "http" and scope.get("path") == "/api/coach/chat":
            await self.raw(scope, receive, send)  # type: ignore[operator]
        else:
            await self.gzip(scope, receive, send)  # type: ignore[arg-type]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    _configure_logging(settings.log_level)
    os.umask(0o077)  # every file we create is owner-only

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ctx = build_context(settings)
        app.state.ctx = ctx
        if settings.demo_mode:
            log.warning("DEMO MODE: synthetic data, no external connections.")
        if not settings.allowed_hosts:
            log.warning(
                "FORMA_ALLOWED_HOSTS is not set: only IP addresses, localhost and .local/.lan/.home.arpa names are accepted. "
                "Set it to your own hostname when using a reverse proxy."
            )
        if not ctx.has_user:
            ctx.setup_code.announce()
        task = asyncio.create_task(_scheduler(ctx))
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(
        title="Forma",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,  # no public schema – smaller attack surface
    )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Do not echo submitted values back (they may contain passwords or keys).
        fields = sorted({".".join(str(p) for p in e.get("loc", [])[1:]) for e in exc.errors()})
        return JSONResponse({"detail": "Ungültige Eingabe.", "fields": fields}, status_code=422)

    @app.exception_handler(Exception)
    async def error_handler(_: Request, exc: Exception) -> JSONResponse:
        log.error("Unhandled error: %s", type(exc).__name__, exc_info=exc)
        return JSONResponse({"detail": "Interner Fehler."}, status_code=500)

    for module in (auth, connections, profile, data, coach, settings_api):
        app.include_router(module.router)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.api_route("/api/{_path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"], include_in_schema=False)
    def api_not_found(_path: str) -> None:
        raise HTTPException(404, "Nicht gefunden.")

    _mount_frontend(app, settings.static_dir)

    app.add_middleware(BodySizeLimitMiddleware, max_bytes=64 * 1024)
    app.add_middleware(_SelectiveGZip)  # type: ignore[arg-type]
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.cookie_secure == "true")
    app.add_middleware(HostValidationMiddleware, allowed_hosts=settings.allowed_hosts)
    return app


class _ImmutableStatic(StaticFiles):
    async def get_response(self, path: str, scope: dict) -> object:  # type: ignore[override, type-arg]
        response = await super().get_response(path, scope)  # type: ignore[arg-type]
        response.headers["cache-control"] = "public, max-age=31536000, immutable"
        return response


def _mount_frontend(app: FastAPI, static_dir: Path) -> None:
    index = static_dir / "index.html"
    if not index.exists():
        log.warning("Frontend build not found at %s – API only.", static_dir)
        return
    assets = static_dir / "assets"
    if assets.is_dir():
        app.mount("/assets", _ImmutableStatic(directory=assets), name="assets")
    root_files = {p.name: p for p in static_dir.iterdir() if p.is_file()}

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        # Only exact top-level file names are served; everything else is the SPA shell.
        target = root_files.get(path) if "/" not in path else None
        if target is not None and target.name != "index.html":
            return FileResponse(target, headers={"cache-control": "public, max-age=86400"})
        return FileResponse(index, headers={"cache-control": "no-cache"})


def run() -> None:
    import uvicorn

    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=os.environ.get("FORMA_HOST", "0.0.0.0"),  # nosec B104 - container listens on its own network namespace
        port=int(os.environ.get("FORMA_PORT", "8080")),
        proxy_headers=False,  # forwarded headers are evaluated explicitly (FORMA_TRUSTED_PROXIES)
        server_header=False,
        access_log=False,  # privacy: no per-request logs with IPs/paths
        log_level="warning",
    )
