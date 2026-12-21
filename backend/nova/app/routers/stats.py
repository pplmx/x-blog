"""Statistics endpoint for blog metrics."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_READ, limiter
from app.services import analytics as analytics_service


class BlogStatsResponse(BaseModel):
    """Blog statistics response model."""

    total_posts: int
    published_posts: int
    # Posts that are published=True but whose publish_at is in the future: not
    # yet visible publicly, and distinct from drafts (published=False). Clients
    # that show a "drafts" bucket must subtract this, not just published_posts,
    # or scheduled posts silently masquerade as drafts.
    scheduled_posts: int
    total_categories: int
    total_tags: int
    total_comments: int
    total_views: int
    total_likes: int
    # NO pending_comments here: it is the live unmoderated-queue
    # depth, a moderator-only signal. Exposing it on this unauthenticated
    # endpoint let a spammer poll to learn whether their comment is still
    # pending and scrape queue depth. The admin dashboard reads the
    # authoritative pending_count from the admin-scoped
    # /api/admin/stats/comments instead.


router = APIRouter(prefix="/api/stats", tags=["Stats"])


@router.get("", response_model=BlogStatsResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_blog_stats(request: Request, db: Annotated[AsyncSession, Depends(get_db)]):  # noqa: ARG001
    """Get blog statistics."""
    return BlogStatsResponse(**(await analytics_service.get_blog_stats(db)))
