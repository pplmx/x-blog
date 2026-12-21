"""Admin-only content health audit endpoint.

The scan is local (database + uploads directory only) and deterministic; it
never performs outbound network requests and is never exposed through a public
API. See docs/content-health.md for every check and its threshold.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.auth import User, get_current_admin
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_READ, limiter
from app.routers import upload as upload_module
from app.services import content_health as content_health_service

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/content-health", response_model=schemas.ContentHealthReport)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_content_health(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=content_health_service.MAX_FINDING_LIMIT,
            description="Maximum findings returned per category (summary counts stay exact)",
        ),
    ] = content_health_service.DEFAULT_FINDING_LIMIT,
):
    """Admin-only bounded content health report."""
    return await content_health_service.scan_content_health(
        db,
        limit=limit,
        static_dir=upload_module.STATIC_DIR,
    )
