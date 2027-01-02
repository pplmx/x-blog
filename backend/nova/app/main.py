from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import ClientDisconnect

from app.core.config import is_dev_default_site_url, is_development, settings
from app.core.database import engine
from app.core.exceptions import AppException
from app.core.migrations import run_migrations
from app.core.version import get_app_version
from app.infra import shared_cache
from app.infra.cache import cache_clear, invalidate_from_peer
from app.infra.limiter import limiter
from app.infra.observability import MetricsMiddleware, mark_process_dead
from app.infra.rate_limit import enforce_shared_rate_limit
from app.infra.sentry import setup_sentry
from app.infra.valkey import close_valkey, init_valkey, start_invalidation_listener
from app.middleware.cache import add_cache_policy
from app.middleware.logging import (
    RequestLoggingMiddleware,
    get_logger,
    redact_sensitive_path,
    resolve_request_id,
    setup_logging,
)
from app.middleware.security import SECURITY_HEADERS, add_security_headers
from app.routers import (
    admin,
    admin_passkeys,
    admin_post_templates,
    admin_push,
    agent,
    analytics,
    audit,
    authors,
    backup,
    categories,
    comments,
    content_health,
    highlights,
    newsletter,
    pages,
    posts,
    preview,
    publication_manifest,
    push,
    reader,
    reader_passkeys,
    readers,
    reading_lists,
    redirects,
    search,
    series,
    site,
    tags,
    upload,
    vitals,
    webmention_outbox,
    webmentions,
)
from app.routers.export import router as export_router
from app.routers.health import router as health_router
from app.routers.metrics import router as metrics_router
from app.routers.rss import rss_router, seo_router
from app.routers.stats import router as stats_router

logger = get_logger(__name__)

REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "30"))
# Backup/restore and CSV/media exports are the documented long-running admin
# paths (Caddy allows 5 minutes of body/response time for them). Give them the
# same ceiling instead of the 30s API default so a large but valid upload or
# snapshot is not cut off mid-request.
LONG_REQUEST_TIMEOUT = max(REQUEST_TIMEOUT, 300)
GZIP_MINIMUM_SIZE = int(os.getenv("GZIP_MINIMUM_SIZE", "500"))


def request_timeout_for_path(path: str) -> int:
    """Per-route request timeout: long backup/export work gets 5 minutes."""
    if path == "/api/admin/backup" or path.startswith("/api/admin/backup/") or path.startswith("/api/export/"):
        return LONG_REQUEST_TIMEOUT
    return REQUEST_TIMEOUT


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Application lifespan handler for startup and shutdown."""
    # Startup
    setup_logging()
    setup_sentry()
    logger.info("app_startup", extra={"version": get_app_version()})

    # Fail-loud guardrail: feeds, sitemap and email links are built
    # from settings.site_url, which defaults to http://localhost:3000 — a
    # production container that forgets SITE_URL silently publishes loopback
    # absolute URLs to every feed reader / crawler / mail recipient (same
    # root-cause class as the frontend og:url bake). Warn loudly
    # instead of letting the deployment discover it via broken links.
    if not is_development() and is_dev_default_site_url(settings.site_url):
        logger.warning(
            "site_url is the loopback dev default (%s) in a non-development APP_ENV: "
            "RSS/Atom/sitemap links and email URLs will publish this origin. "
            "Set SITE_URL to the public site URL (see docs/deployment.md).",
            settings.site_url,
        )

    # Optional shared state: connect to Valkey, then listen for peer cache
    # invalidations. Failure leaves the in-process caches and per-worker rate
    # limit fallback in place.
    await init_valkey()
    await start_invalidation_listener(invalidate_from_peer)

    # Bring the schema to head via Alembic — the single authoritative schema
    # path for both dev and prod (completes). The baseline migration is
    # idempotent/self-adopting, so it upgrades a stale dev SQLite DB in place
    # (the old `Base.metadata.create_all` never altered existing tables and
    # left DBs missing columns like users.token_version, breaking login with
    # "no such column"). Deploy also runs `alembic upgrade head`; re-running it
    # here is a fast idempotent no-op.
    run_migrations()

    # Register graceful shutdown handler
    async def shutdown_handler():
        logger.info("app_shutdown_started")
        cache_clear()
        await shared_cache.drain_tasks()
        await close_valkey()
        await engine.dispose()
        mark_process_dead()
        logger.info("app_shutdown_complete")

    # Note: Signal handlers should be registered at the process level
    # when running with uvicorn --timeout-keep-alive or similar

    yield

    # Shutdown
    await shutdown_handler()


app = FastAPI(
    title="X-Blog Blog API",
    version=get_app_version(),
    # Defense-in-depth at the application layer; Caddy and the Nuxt proxy both
    # cap bodies at 6MB, including multipart framing. The upload route keeps
    # its stricter 5MB file cap.
    max_body_size=6 * 1024 * 1024,
    lifespan=lifespan,
    # Async shared enforcement of every @limiter.limit route (Valkey-backed,
    # local fallback); slowapi's memory limiter remains the per-worker backstop.
    dependencies=[Depends(enforce_shared_rate_limit)],
    docs_url="/docs",
    redoc_url="/redoc",
)

# 3000 = Nuxt container port, 34567 = Nuxt dev port. 3001/3003 were Next.js-era
# ports no longer used by the project (they only diluted the CORS allowlist).
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:34567").split(",")


def _apply_fallback_headers(request: Request, response: Response) -> None:
    """Apply edge headers to responses generated outside the middleware stack."""
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    response.headers.setdefault("Cache-Control", "no-store")
    request_id = getattr(request.state, "request_id", None) or resolve_request_id(request.headers.get("x-request-id"))
    response.headers.setdefault("X-Request-ID", request_id)
    origin = request.headers.get("origin")
    if origin in ALLOWED_ORIGINS:
        response.headers.setdefault("Access-Control-Allow-Origin", origin)
        response.headers.setdefault("Access-Control-Allow-Credentials", "true")
        response.headers.setdefault("Vary", "Origin")


app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    # Restrict to what the frontend actually uses (issue #20); origins are
    # already an explicit allowlist.
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

# Add GZip compression for responses > 500 bytes
app.add_middleware(GZipMiddleware, minimum_size=GZIP_MINIMUM_SIZE)

# Add request logging middleware
app.add_middleware(RequestLoggingMiddleware)

# Baseline response security headers (CSP for the docs page, Referrer-Policy,
# Permissions-Policy, COOP, nosniff, frame/XSS/HSTS). Never overwrites headers a
# route set on purpose (setdefault semantics) — see middleware/security.py.
app.add_middleware(BaseHTTPMiddleware, dispatch=add_security_headers)

# Cache policy: default every response to Cache-Control: no-store unless the
# route set its own Cache-Control (public list/feed endpoints opt in via
# routers/conditional.py). Admin/private and write-on-read responses
# therefore never reach shared caches. See middleware/cache.py.
app.add_middleware(BaseHTTPMiddleware, dispatch=add_cache_policy)


async def timeout_middleware(request: Request, call_next):
    """Add request timeout handling."""
    timeout_seconds = request_timeout_for_path(request.url.path)
    try:
        response = await asyncio.wait_for(
            call_next(request),
            timeout=timeout_seconds,
        )
        return response
    except TimeoutError:
        logger.warning(
            "request_timeout path=%s timeout=%s",
            redact_sensitive_path(request.url.path),
            timeout_seconds,
        )
        response = JSONResponse(
            status_code=504,
            content={
                "error": {
                    "code": "GATEWAY_TIMEOUT",
                    "message": "Request timeout",
                    "details": {"timeout_seconds": timeout_seconds},
                }
            },
        )
        _apply_fallback_headers(request, response)
        return response


# Timeout wraps the inner stack but sits inside MetricsMiddleware so a 504
# response is recorded with its real status instead of the default 500.
app.add_middleware(BaseHTTPMiddleware, dispatch=timeout_middleware)

# Request/L2 metrics. This is the outermost application middleware so it
# includes the full middleware chain (not the ASGI server itself).
app.add_middleware(MetricsMiddleware)

app.state.limiter = limiter


def rate_limit_exceeded_handler(_request: Request, _exc: Exception):
    return JSONResponse(
        status_code=429,
        content={
            "error": {
                "code": "TOO_MANY_REQUESTS",
                "message": "Too many requests. Please try again later.",
                "details": {},
            }
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    """Handle Pydantic validation errors with consistent format."""
    errors = []
    for error in exc.errors():
        errors.append(
            {
                "field": ".".join(str(loc) for loc in error["loc"]),
                "message": error["msg"],
                "type": error["type"],
            }
        )

    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Request validation failed",
                "details": {"errors": errors},
            }
        },
    )


@app.exception_handler(AppException)
async def app_exception_handler(_request: Request, exc: AppException):
    """Render AppException with its stable code/status/details envelope."""
    return JSONResponse(status_code=exc.status_code, content={"error": exc.to_dict()})


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException):
    """Handle HTTP exceptions with consistent format."""
    # Map common status codes to error codes
    code_map = {
        400: "BAD_REQUEST",
        401: "UNAUTHORIZED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        409: "CONFLICT",
        422: "VALIDATION_ERROR",
        429: "TOO_MANY_REQUESTS",
        500: "INTERNAL_ERROR",
    }

    error_code = code_map.get(exc.status_code, "ERROR")
    message = exc.detail if isinstance(exc.detail, str) else "An error occurred"

    # Preserve any custom headers the exception carries: the
    # slug-change 404 marks its canonical target via ``X-Redirect-To``, which
    # the web layer reads to emit a 301 — dropping it would orphan old URLs.
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": error_code,
                "message": message,
                "details": {},
            }
        },
        headers=exc.headers,
    )


app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Catch-all: keep the error envelope consistent and log server-side.

    Without this, an unexpected exception leaks Starlette's raw 500 body.
    Specific handlers (HTTPException, validation, rate limit) take precedence.
    """
    if isinstance(exc, ClientDisconnect):
        # Client aborted mid-request: nothing to respond to, and a full
        # traceback per aborted connection would just flood the error log.
        logger.debug("client_disconnected", extra={"path": redact_sensitive_path(request.url.path)})
        response = Response(status_code=499)
        _apply_fallback_headers(request, response)
        return response
    logger.exception(
        "unhandled_exception",
        extra={
            "path": redact_sensitive_path(request.url.path),
            "error_type": type(exc).__name__,
        },
    )
    response = JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "Internal server error",
                "details": {},
            }
        },
    )
    _apply_fallback_headers(request, response)
    return response


app.include_router(health_router)
app.include_router(site.router)
app.include_router(metrics_router)
app.include_router(stats_router)
app.include_router(posts.router)
app.include_router(agent.router)
app.include_router(preview.router)
app.include_router(publication_manifest.router)
app.include_router(authors.router)
app.include_router(categories.router)
app.include_router(tags.router)
app.include_router(series.router)
app.include_router(comments.router)
app.include_router(webmentions.router)
app.include_router(webmentions.admin_router)
app.include_router(webmention_outbox.router)
app.include_router(newsletter.router)
app.include_router(newsletter.admin_router)
app.include_router(pages.router)
app.include_router(pages.admin_router)
app.include_router(search.router)
app.include_router(vitals.router)
app.include_router(admin.router)
app.include_router(admin_passkeys.router)
app.include_router(admin_post_templates.router)
app.include_router(audit.router)
app.include_router(content_health.router)
app.include_router(redirects.router)
app.include_router(upload.router)
app.include_router(push.router)
app.include_router(admin_push.router)
app.include_router(backup.router)
app.include_router(analytics.blog_router)
app.include_router(analytics.router)
app.include_router(analytics.follows_router)
app.include_router(analytics.searches_router)
app.include_router(analytics.feedback_router)
app.include_router(analytics.comments_router)
app.include_router(reader.router)
app.include_router(reader_passkeys.router)
app.include_router(readers.router)
app.include_router(reading_lists.router)
app.include_router(highlights.router)
app.include_router(export_router)
app.include_router(rss_router, prefix="/rss")
app.include_router(seo_router)

static_dir = Path(__file__).parent.parent / "static"
static_dir.mkdir(exist_ok=True)
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/")
def read_root():
    return {"message": "X-Blog Blog API"}
