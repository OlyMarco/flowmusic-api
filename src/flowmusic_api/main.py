"""FastAPI application factory and lifecycle wiring."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from flowmusic_cli.errors import FmusicError
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .api import ROUTERS
from .config import Settings
from .database import Database
from .engine.auth import (
    import_session_if_needed,
    install_thread_safe_token_manager,
    session_status,
)
from .engine.service import Engine
from .errors import ApiException, map_error
from .middleware import RateLimitMiddleware, RequestContextMiddleware
from .resilience import configure_breaker, get_breaker
from .workers.runner import EventBus, TaskRunner

logger = logging.getLogger("flowmusic_api")
WEB_DIR = Path(__file__).resolve().parent / "web"

#: Supabase access tokens last one hour. Warn well before the rotation window so
#: a failing refresh is visible while the old token can still serve requests.
SESSION_WARN_SECONDS = 600

def _warn_about_session_health(settings: Settings) -> None:
    """Log the credential shape at boot so silent expiry is impossible.

    A refresh token is single use: the copy in `cookie` is spent the first time
    the service rotates, and only `session.json` stays valid. If that file is
    lost, deleted, or overwritten by a test, every upstream call starts returning
    401 `session_expired` with no earlier warning. These checks make that state
    visible at startup instead of at first use.
    """
    status = session_status(settings)
    if not status.get("logged_in"):
        return
    expires_in = status.get("expires_in")
    session_path = settings.fmusic_home / "profiles" / settings.profile / "session.json"
    if isinstance(expires_in, int) and expires_in < 0:
        logger.error(
            "FlowMusic access token expired %ds ago; the next upstream call must refresh it.",
            -expires_in,
        )
    elif isinstance(expires_in, int) and expires_in < SESSION_WARN_SECONDS:
        logger.warning(
            "FlowMusic access token expires in %ds and will be rotated. Back up %s now.",
            expires_in,
            session_path,
        )
    if status.get("needs_refresh") and status.get("email"):
        logger.info("FlowMusic session is inside its refresh window (email=%s).", status["email"])


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    settings.ensure_dirs()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format='{"time":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","message":"%(message)s"}'
        if settings.log_json
        else "%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    if not settings.auth_required:
        logger.warning("FLOWMUSIC_API_KEY is empty: the API is open to anyone who can reach it.")
    if settings.expose_raw_proxy:
        logger.info("Raw upstream proxy enabled at /v1/raw/{path}")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        install_thread_safe_token_manager()
        configure_breaker(
            threshold=settings.circuit_breaker_threshold,
            cooldown=settings.circuit_breaker_cooldown,
        )
        db = Database(settings.db_path)
        engine = Engine(settings)
        try:
            outcome = import_session_if_needed(settings)
            if outcome.get("error"):
                logger.error("Session bootstrap: %s | action=%s", outcome["error"], outcome.get("action"))
            else:
                logger.info("Session bootstrap: %s", outcome)
            _warn_about_session_health(settings)
        except Exception as exc:  # noqa: BLE001 - service stays up and reports the problem
            logger.warning("Session bootstrap failed: %s", exc)
        recovered = db.recover_orphaned_tasks()
        if recovered:
            logger.warning("Marked %d interrupted task(s) as failed", recovered)
        purged = db.purge_events(settings.event_retention_days)
        if purged:
            logger.info("Purged %d expired task event(s)", purged)

        bus = EventBus()
        runner = TaskRunner(
            engine,
            db,
            bus,
            max_workers=settings.max_concurrent_jobs,
            webhook_secret=settings.webhook_secret,
            webhook_timeout=settings.webhook_timeout,
            webhook_max_attempts=settings.webhook_max_attempts,
            keepalive_interval=settings.session_keepalive_seconds,
        )
        runner.bind_loop(asyncio.get_running_loop())
        runner.start()

        app.state.settings = settings
        app.state.db = db
        app.state.engine = engine
        app.state.bus = bus
        app.state.runner = runner
        app.state.started_at = asyncio.get_running_loop().time()
        logger.info(
            "FlowMusic API %s ready on %s:%s (%d workers)",
            __version__,
            settings.host,
            settings.port,
            settings.max_concurrent_jobs,
        )
        try:
            yield
        finally:
            runner.stop()
            engine.close()
            db.close()
            logger.info("Shutdown complete")

    app = FastAPI(
        title="FlowMusic API",
        version=__version__,
        description=(
            "Self-hosted REST gateway for Google Flow Music (flowmusic.app / Lyria). "
            "Asynchronous generation tasks, SSE progress, clip downloads, stems, "
            "lyrics, conversation continuation and a typed upstream proxy."
        ),
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        contact={"name": "FlowMusic API", "url": "https://github.com/flowmusic-api"},
        license_info={"name": "MIT"},
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id", "Retry-After"],
    )
    app.add_middleware(
        RequestContextMiddleware,
        max_body_bytes=1_048_576,
        max_upload_bytes=48 * 1024 * 1024,
    )
    if settings.rate_limit_per_minute:
        app.add_middleware(
            RateLimitMiddleware,
            limit=settings.rate_limit_per_minute,
            window_seconds=60.0,
        )

    for router in ROUTERS:
        app.include_router(router)

    if settings.dashboard_enabled:
        app.mount("/dashboard", StaticFiles(directory=WEB_DIR, html=True), name="dashboard")

        @app.get("/", include_in_schema=False)
        def root() -> FileResponse:
            return FileResponse(WEB_DIR / "index.html")

    else:

        @app.get("/", include_in_schema=False)
        def root() -> dict:
            return {
                "name": "FlowMusic API",
                "version": __version__,
                "docs": "/docs" if settings.docs_enabled else None,
                "health": "/health",
            }

    @app.get("/health", tags=["system"])
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/ready", tags=["system"])
    def ready(request: Request) -> JSONResponse:
        state = request.app.state
        session = session_status(settings)
        breaker = get_breaker().snapshot()
        checks = {
            "session": bool(session.get("logged_in")),
            "upstream": breaker["state"] != "open",
            "workers": state.runner.snapshot()["workers"] > 0,
        }
        ok = all(checks.values())
        return JSONResponse(
            status_code=200 if ok else 503,
            content={
                "ready": ok,
                "checks": checks,
                "session": session,
                "circuit_breaker": breaker,
                "runner": state.runner.snapshot(),
                "version": __version__,
            },
        )

    # ------------------------------------------------------------- error shape
    @app.exception_handler(ApiException)
    async def api_exception_handler(request: Request, exc: ApiException) -> JSONResponse:
        return _json_error(request, exc.status_code, exc.payload())

    @app.exception_handler(FmusicError)
    async def fmusic_exception_handler(request: Request, exc: FmusicError) -> JSONResponse:
        mapped = map_error(exc)
        return _json_error(request, mapped.status_code, mapped.payload())

    @app.exception_handler(httpx.HTTPError)
    async def http_client_exception_handler(request: Request, exc: httpx.HTTPError) -> JSONResponse:
        mapped = map_error(exc)
        return _json_error(request, mapped.status_code, mapped.payload())

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail
        if isinstance(detail, dict) and "error" in detail:
            content = detail
        else:
            content = {
                "error": {
                    "type": "http_error",
                    "code": f"http_{exc.status_code}",
                    "message": detail if isinstance(detail, str) else str(detail),
                    "retryable": exc.status_code >= 500,
                }
            }
        return _json_error(request, exc.status_code, content, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        payload = {
            "error": {
                "type": "invalid_request_error",
                "code": "validation_failed",
                "message": "Request validation failed.",
                "retryable": False,
                "details": exc.errors(),
            }
        }
        return _json_error(request, 422, jsonable_encoder(payload))

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
        mapped = map_error(exc)
        if mapped.status_code >= 500:
            logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return _json_error(request, mapped.status_code, mapped.payload())

    return app


def _json_error(
    request: Request,
    status_code: int,
    payload: dict,
    *,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    if request_id and isinstance(payload.get("error"), dict):
        payload["error"].setdefault("request_id", request_id)
    merged = {"X-Request-Id": request_id} if request_id else {}
    if headers:
        merged.update(headers)
    return JSONResponse(status_code=status_code, content=payload, headers=merged or None)


app = create_app()
