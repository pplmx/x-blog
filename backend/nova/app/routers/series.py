from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.auth import User, get_current_admin
from app.core.conditional import conditional_bytes, conditional_json, conditional_response
from app.core.config import ContentLanguage, settings
from app.core.database import get_db
from app.core.exceptions import value_error_status
from app.infra import shared_cache
from app.infra.cache import clear_posts_list_cache
from app.infra.limiter import RATE_LIMIT_WRITE, limiter
from app.repositories.notifications import maybe_notify_due_scheduled_posts_throttled
from app.schemas import IdInt
from app.services import series as series_service
from app.services import series_export

router = APIRouter(prefix="/api/series", tags=["series"])


async def _get_series_or_404(
    db: AsyncSession,
    slug: str,
    *,
    redirect_suffix: str = "",
) -> models.Series:
    series = await series_service.get_series_by_slug(db, slug)
    if series:
        return series
    redirect_target = await series_service.resolve_slug_redirect(db, "series", slug)
    if redirect_target and await series_service.get_series_by_slug(db, redirect_target):
        raise HTTPException(
            status_code=404,
            detail="Series not found",
            headers={"X-Redirect-To": f"/series/{redirect_target}{redirect_suffix}"},
        )
    raise HTTPException(status_code=404, detail="Series not found")


@router.get("", response_model=list[schemas.SeriesPublic])
async def list_series(request: Request, db: Annotated[AsyncSession, Depends(get_db)]):
    await maybe_notify_due_scheduled_posts_throttled(db)
    # One grouped count query for every series' visible-post count, not a
    # per-series count. The list is small and computed per
    # request instead of cached — only the detail payload (which builds
    # reading_time per post) is cached.
    counts = await series_service.visible_series_post_counts(db)
    summaries = [
        schemas.SeriesPublic(
            id=s.id,
            title=s.title,
            slug=s.slug,
            description=s.description,
            post_count=counts.get(s.id, 0),
        )
        for s in await series_service.list_series(db)
    ]
    return conditional_json([s.model_dump(mode="json") for s in summaries], request)


@router.get("/{slug}", response_model=schemas.SeriesDetail)
async def get_series(
    request: Request,
    slug: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    language: ContentLanguage | None = None,
):
    await maybe_notify_due_scheduled_posts_throttled(db)
    cache_key = (slug, language)
    cached = await shared_cache.get("series", cache_key)
    if cached is not None:
        return conditional_json(cached, request)

    cache_version = await shared_cache.version("series")
    series = await _get_series_or_404(db, slug)

    posts = await series_service.get_series_visible_posts(db, series, language=language)
    # model_validate (not __init__) applies from_attributes, so the ORM Post
    # objects become PostList models; dump to a plain dict for the cache so no
    # live ORM objects survive across the per-request Session (post cache).
    detail = schemas.SeriesDetail.model_validate(
        {
            "id": series.id,
            "title": series.title,
            "slug": series.slug,
            "description": series.description,
            "post_count": len(posts),
            "posts": posts,
        }
    )
    serialized = detail.model_dump(mode="json")
    await shared_cache.set_value("series", cache_key, serialized, expected_version=cache_version)
    return conditional_json(serialized, request)


@router.get(
    "/{slug}/markdown",
    responses={200: {"content": {"text/markdown": {"schema": {"type": "string"}}}}},
)
async def get_series_markdown(
    request: Request,
    slug: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    language: ContentLanguage | None = None,
):
    """Download all visible posts in a series as one Markdown document."""
    await maybe_notify_due_scheduled_posts_throttled(db)
    series = await _get_series_or_404(db, slug, redirect_suffix=".md")
    posts = await series_service.get_series_visible_posts(db, series, language=language)
    if not posts:
        raise HTTPException(status_code=404, detail="Series has no published posts to export")
    body = series_export.render_series_markdown(series, posts)
    response = conditional_response(body, "text/markdown; charset=utf-8", request)
    response.headers["Content-Disposition"] = f'attachment; filename="{series.slug}.md"'
    return response


@router.get("/{slug}/epub")
async def get_series_epub(
    request: Request,
    slug: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    language: ContentLanguage | None = None,
):
    """Download all visible posts in a series as a minimal EPUB 3 e-book."""
    await maybe_notify_due_scheduled_posts_throttled(db)
    series = await _get_series_or_404(db, slug, redirect_suffix=".epub")
    posts = await series_service.get_series_visible_posts(db, series, language=language)
    if not posts:
        raise HTTPException(status_code=404, detail="Series has no published posts to export")
    body = series_export.render_series_epub(
        series,
        posts,
        language=language,
        site_url=settings.site_url,
        site_title=settings.site_title,
    )
    response = conditional_bytes(body, "application/epub+zip", request)
    response.headers["Content-Disposition"] = f'attachment; filename="{series.slug}.epub"'
    return response


@router.post("", response_model=schemas.SeriesPublic, status_code=status.HTTP_201_CREATED)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def create_series(
    request: Request,  # noqa: ARG001
    series: schemas.SeriesCreate,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    existing = await series_service.get_series_by_slug(db, series.slug)
    if existing:
        raise HTTPException(status_code=409, detail="Series already exists")
    try:
        return await series_service.create_series(db, series)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e


@router.put("/{series_id}", response_model=schemas.SeriesPublic)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_series(
    request: Request,  # noqa: ARG001
    series_id: IdInt,
    series: schemas.SeriesUpdate,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        db_series = await series_service.update_series(db, series_id, series)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e
    if not db_series:
        raise HTTPException(status_code=404, detail="Series not found")
    return db_series


@router.delete("/{series_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_series(
    request: Request,  # noqa: ARG001
    series_id: IdInt,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        success = await series_service.delete_series(db, series_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not success:
        raise HTTPException(status_code=404, detail="Series not found")


class SeriesEpisodeItem(BaseModel):
    """One series post in admin episode order."""

    id: int
    title: str
    slug: str
    series_order: int
    published: bool


class SeriesReorderBody(BaseModel):
    """Admin batch reorder payload: the series' post ids in desired order."""

    post_ids: list[int]


@router.get("/{series_id}/episodes", response_model=list[SeriesEpisodeItem])
async def list_series_episodes(
    series_id: IdInt,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Admin view of a series' episodes in order (any status incl. drafts)."""
    series = await series_service.get_series(db, series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    episodes = await series_service.list_series_episodes(db, series)
    return [
        SeriesEpisodeItem(
            id=p.id,
            title=p.title,
            slug=p.slug,
            series_order=p.series_order,
            published=bool(p.published),
        )
        for p in episodes
    ]


@router.put("/{series_id}/episodes/reorder", response_model=list[SeriesEpisodeItem])
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def reorder_series_episodes(
    request: Request,  # noqa: ARG001
    series_id: IdInt,
    body: SeriesReorderBody,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Rewrite a series' episode order from an explicit post-id list (admin)."""
    series = await series_service.get_series(db, series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    try:
        episodes = await series_service.reorder_series_episodes(db, series, body.post_ids)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    clear_posts_list_cache()
    return [
        SeriesEpisodeItem(
            id=p.id,
            title=p.title,
            slug=p.slug,
            series_order=p.series_order,
            published=bool(p.published),
        )
        for p in episodes
    ]
