"""Prometheus scrape endpoint for queue and worker health."""

from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app import metrics, observability
from app.config import settings
from app.database import get_db, is_sqlite
from app.middleware import get_logger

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
    try:
        body += await metrics.render_scheduled(db)
    except Exception as exc:  # noqa: BLE001 - scrape failure must be visible as 503
        logger.warning("scheduled_post_metrics_unavailable", extra={"error": str(exc)})
        raise HTTPException(status_code=503, detail="Scheduled post metrics unavailable") from exc
    if not is_sqlite:
        try:
            body += await metrics.render(db)
        except Exception as exc:  # noqa: BLE001 - scrape failure must be visible as 503
            logger.warning("queue_metrics_unavailable", extra={"error": str(exc)})
            raise HTTPException(status_code=503, detail="Queue metrics unavailable") from exc
    return PlainTextResponse(body, media_type="text/plain; version=0.0.4")
