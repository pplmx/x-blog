"""Public podcast episode index."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.core.conditional import conditional_json
from app.core.config import ContentLanguage
from app.core.database import get_db
from app.core.pagination import pagination_dict
from app.infra import shared_cache
from app.infra.limiter import RATE_LIMIT_READ, limiter
from app.schemas import PageInt
from app.services import rss as rss_service

router = APIRouter(prefix="/api/podcast", tags=["podcast"])


@router.get("", response_model=schemas.PodcastListResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def list_podcast_episodes(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=50)] = 12,
    language: Annotated[ContentLanguage | None, Query(description="filter episodes by content language")] = None,
):
    """Paginated published posts with audio for the public /podcast page."""
    await rss_service.maybe_notify_due_scheduled_posts(db)
    cache_key = ("podcast", page, limit, language)
    cached = await shared_cache.get("posts", cache_key)
    if cached is not None:
        return conditional_json(cached, request)
    cache_version = await shared_cache.version("posts")
    posts, total = await rss_service.get_podcast_posts(
        db,
        skip=(page - 1) * limit,
        limit=limit,
        language=language,
    )
    items = [
        schemas.PodcastEpisode(
            id=post.id,
            title=post.title,
            slug=post.slug,
            language="en" if post.language == "en" else "zh",
            excerpt=post.excerpt,
            publish_at=post.publish_at,
            created_at=post.created_at,
            audio_url=post.audio_url or "",
            audio_duration_seconds=post.audio_duration_seconds,
            cover_image=post.cover_image,
            has_transcript=bool(post.audio_transcript),
            category=schemas.Category.model_validate(post.category) if post.category else None,
        )
        for post in posts
    ]
    response = schemas.PodcastListResponse(
        items=items,
        pagination=schemas.PaginationMeta(**pagination_dict(total, page, limit)),
    )
    serialized = response.model_dump(mode="json")
    await shared_cache.set_value("posts", cache_key, serialized, expected_version=cache_version)
    return conditional_json(serialized, request)
