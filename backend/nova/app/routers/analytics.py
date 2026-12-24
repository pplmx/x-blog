"""Admin reading-trend analytics.

The public /api/stats endpoint exposes aggregate totals; this endpoint serves
the per-day trend the dashboard charts — the last N days of total views plus
the top posts by in-period views. Admin-scoped (superuser or editor), because
readership signals are operationally useful to whoever moderates the blog.
The series advances on the write-on-read ``post_views_daily`` table from
 and tracks forward only (no backfill of historic counters).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import User, get_current_admin
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_READ, limiter
from app.schemas import BlogStatsResponse, IdInt
from app.services import analytics as analytics_service
from app.services import posts as posts_service

router = APIRouter(prefix="/api/admin/stats/views", tags=["stats"])

blog_router = APIRouter(prefix="/api/admin/stats/blog", tags=["stats"])

follows_router = APIRouter(prefix="/api/admin/stats/follows", tags=["stats"])

searches_router = APIRouter(prefix="/api/admin/stats/searches", tags=["stats"])

feedback_router = APIRouter(prefix="/api/admin/stats/feedback", tags=["stats"])

comments_router = APIRouter(prefix="/api/admin/stats/comments", tags=["stats"])


@blog_router.get("", response_model=BlogStatsResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_blog_stats(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfiltered dashboard aggregates (drafts/scheduled/pending included)."""
    return BlogStatsResponse(**(await analytics_service.get_admin_blog_stats(db)))


class PostViewDay(BaseModel):
    day: str
    views: int


class PostViewsTrendResponse(BaseModel):
    """Per-post daily reading series for the editor sparkline."""

    post_id: int
    days: int
    total: int
    series: list[PostViewDay]


class DecayingPostItem(BaseModel):
    id: int
    title: str
    slug: str
    recent_views: int
    previous_views: int
    change_pct: float


class StalePostItem(BaseModel):
    id: int
    title: str
    slug: str
    views: int
    last_updated_at: datetime
    days_since_update: int


class ContentDecayResponse(BaseModel):
    """Admin content-decay report: declining readership + stale posts."""

    days: int
    stale_days: int
    min_previous_views: int
    declining: list[DecayingPostItem]
    stale: list[StalePostItem]


class TopPostViews(BaseModel):
    id: int
    title: str
    slug: str
    views: int


class ViewsTrendResponse(BaseModel):
    """Dashboard reading-trend series plus the period's top posts."""

    days: int
    total: int
    series: list[PostViewDay]
    top_posts: list[TopPostViews]


class CommentActivityDay(BaseModel):
    day: str
    count: int


class CommentActivityPost(BaseModel):
    id: int
    title: str
    slug: str
    count: int


class CommentActivityResponse(BaseModel):
    """Dashboard comment-activity series plus the period's busiest posts."""

    days: int
    total: int
    series: list[CommentActivityDay]
    top_posts: list[CommentActivityPost]
    pending_count: int


class SeriesFollowCount(BaseModel):
    id: int
    title: str
    slug: str
    count: int


class CategoryFollowCount(BaseModel):
    id: int
    name: str
    count: int


class FollowStatsResponse(BaseModel):
    """Dashboard follow totals and top followed series/categories."""

    total_series_follows: int
    total_category_follows: int
    top_series: list[SeriesFollowCount]
    top_categories: list[CategoryFollowCount]


class SearchTermItem(BaseModel):
    query: str
    count: int
    zero_count: int


class SearchStatsResponse(BaseModel):
    """Breaking structured search analytics: top terms plus zero-result gaps."""

    top_terms: list[SearchTermItem]
    zero_result_terms: list[SearchTermItem]


class FeedbackPostItem(BaseModel):
    id: int
    title: str
    slug: str
    helpful_count: int
    unhelpful_count: int


class FeedbackStatsResponse(BaseModel):
    """Aggregate helpfulness counts and the lowest-rated posts."""

    helpful_count: int
    unhelpful_count: int
    total_votes: int
    low_rated: list[FeedbackPostItem]


@router.get("", response_model=ViewsTrendResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def views_trend(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    days: Annotated[int, Query(ge=1, le=365, description="number of days to include")] = 30,
):
    """Last ``days`` days of total views + top posts by in-period views."""
    return await analytics_service.get_daily_views_stats(db, days=days)


@router.get("/decay", response_model=ContentDecayResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def content_decay_report(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    days: Annotated[int, Query(ge=1, le=90, description="comparison window in days")] = 30,
    stale_days: Annotated[int, Query(ge=7, le=730, description="days without update to flag stale")] = 180,
    min_previous_views: Annotated[
        int, Query(ge=0, le=1000, description="minimum previous-window views to report a decline")
    ] = 5,
    limit: Annotated[int, Query(ge=1, le=50, description="max items per section")] = 10,
):
    """Published posts losing readership and posts long overdue for an update."""
    return await analytics_service.get_content_decay_report(
        db,
        days=days,
        stale_days=stale_days,
        min_previous_views=min_previous_views,
        limit=limit,
    )


@router.get("/posts/{post_id}", response_model=PostViewsTrendResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def post_views_trend(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    days: Annotated[int, Query(ge=1, le=365, description="number of days to include")] = 30,
):
    """Per-post daily reading series for the post editor.

    The dashboard shows the aggregate trend; this endpoint narrows it to one
    post so the editor can render a per-post sparkline + period total. Same
    admin gate as the other stats endpoints. An unknown post is a 404.
    """
    if not await posts_service.post_exists(db, post_id):
        raise HTTPException(status_code=404, detail="Post not found")
    return await analytics_service.get_post_views_trend(db, post_id, days=days)


@follows_router.get("", response_model=FollowStatsResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def follows_stats(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    limit: Annotated[int, Query(ge=1, le=50, description="top-N per axis")] = 5,
):
    """Per-series + per-category reader follow counts and totals."""
    return await analytics_service.get_follow_stats(db, limit=limit)


@searches_router.get("", response_model=SearchStatsResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def search_stats(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    limit: Annotated[int, Query(ge=1, le=50, description="top-N per section")] = 10,
):
    """Top public search terms plus zero-result content gaps."""
    return await analytics_service.get_search_stats(db, limit=limit)


@feedback_router.get("", response_model=FeedbackStatsResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def feedback_stats(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    limit: Annotated[int, Query(ge=1, le=50, description="bottom-N posts")] = 5,
):
    """Anonymous helpfulness totals and lowest-rated posts."""
    return await analytics_service.get_feedback_stats(db, limit=limit)


@comments_router.get("", response_model=CommentActivityResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def comments_stats(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    days: Annotated[int, Query(ge=1, le=365, description="number of days to include")] = 30,
):
    """Comment-activity series + top commented posts."""
    return await analytics_service.get_comment_activity_stats(db, days=days)
