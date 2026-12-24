"""Prometheus scrape endpoint for queue and worker health."""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db, is_sqlite
from app.infra import metrics, observability
from app.middleware.logging import get_logger

logger = get_logger(__name__)
router = APIRouter()


@router.get("/metrics", include_in_schema=False)
async def metrics_endpoint(request: Request, db: Annotated[AsyncSession, Depends(get_db)]):
    """Expose alertable queue gauges when METRICS_TOKEN is configured.

    The endpoint is disabled by default so a deployment cannot accidentally
    publish operational state. Prometheus sends the token as
    ``Authorization: Bearer <METRICS_TOKEN>``.
    """
    token = (settings.metrics_token or "").strip()
    if not token:
        raise HTTPException(status_code=404, detail="Not Found")
    expected = f"Bearer {token}"
    supplied = request.headers.get("authorization", "")
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")
    # Application metrics work on every dialect. Queue tables are a
    # PostgreSQL-only concern; SQLite returns the app series with no queue
    # section rather than failing the whole scrape.
    body = observability.render()
    if not body.endswith("\n"):
        body += "\n"
    scheduled_failed = False
    try:
        body += await metrics.render_scheduled(db)
    except Exception as exc:  # noqa: BLE001 — metrics must not fail the scrape
        logger.warning("scheduled_post_metrics_unavailable", extra={"error": str(exc)})
        scheduled_failed = True
    queue_failed = False
    if not is_sqlite:
        try:
            body += await metrics.render(db)
        except Exception as exc:  # noqa: BLE001 — metrics must not fail the scrape
            logger.warning("queue_metrics_unavailable", extra={"error": str(exc)})
            queue_failed = True
    body += _error_gauge("xblog_scheduled_post_metrics_error", scheduled_failed)
    body += _error_gauge("xblog_queue_metrics_error", queue_failed)
    return PlainTextResponse(body, media_type="text/plain; version=0.0.4")


def _error_gauge(name: str, failed: bool) -> str:
    return f"# HELP {name} Whether a metrics sub-collector failed.\n# TYPE {name} gauge\n{name} {1 if failed else 0}\n"
