"""Statistics endpoint for blog metrics."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_READ, limiter
from app.schemas import BlogStatsResponse
from app.services import analytics as analytics_service

router = APIRouter(prefix="/api/stats", tags=["Stats"])


@router.get("", response_model=BlogStatsResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_blog_stats(request: Request, db: Annotated[AsyncSession, Depends(get_db)]):  # noqa: ARG001
    """Get blog statistics."""
    return BlogStatsResponse(**(await analytics_service.get_blog_stats(db)))
