"""Health check endpoints."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import text

from app.core.database import engine
from app.core.runtime import runtime_lifespan
from app.core.version import get_app_version
from app.infra.cache import get_cache_info
from app.infra.limiter import RATE_LIMIT_READ, limiter

logger = logging.getLogger(__name__)


class HealthResponse(BaseModel):
    """Health check response model."""

    status: str
    version: str
    checks: dict[str, str] | None = None


class ReadyResponse(BaseModel):
    """Readiness check response model."""

    status: str
    checks: dict[str, str]


class LivenessResponse(BaseModel):
    """Liveness check response model."""

    status: str


class CacheStatsResponse(BaseModel):
    """Cache statistics response model."""

    categories: dict[str, int | float]
    tags: dict[str, int | float]
    posts: dict[str, int | float]
    feeds: dict[str, int | float]
    series: dict[str, int | float]
    search: dict[str, int | float]
    upload_refs: dict[str, int | float]


router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Health Check",
    description="Basic health check endpoint.",
)
async def health_check() -> HealthResponse:
    """Basic health check - returns 200 if the service is running."""
    return HealthResponse(status="healthy", version=get_app_version())


@router.get(
    "/health/ready",
    response_model=ReadyResponse,
    summary="Readiness Check",
    description="Checks if the service is ready to accept traffic.",
)
async def readiness_check(
    response: Response,
    _: Annotated[None, Depends(runtime_lifespan, scope="lifespan")],
) -> ReadyResponse:
    """Readiness check - verifies dependencies like database connection."""
    checks: dict[str, str] = {}

    # Check database connection
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        logger.exception("readiness_database_check_failed")
        checks["database"] = "error"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadyResponse(
            status="not_ready",
            checks=checks,
        )

    return ReadyResponse(status="ready", checks=checks)


@router.get(
    "/health/live",
    response_model=LivenessResponse,
    status_code=status.HTTP_200_OK,
    summary="Liveness Check",
    description="Checks if the service process is alive.",
)
async def liveness_check() -> LivenessResponse:
    """Liveness check - returns 200 if the process is alive."""
    return LivenessResponse(status="alive")


@router.get(
    "/health/cache",
    response_model=CacheStatsResponse,
    summary="Cache Statistics",
    description="Get cache hit/miss statistics and current cache status.",
)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
def cache_stats(request: Request) -> CacheStatsResponse:  # noqa: ARG001
    """Get cache statistics for monitoring and debugging."""
    cache_info = get_cache_info()
    return CacheStatsResponse(**cache_info)
