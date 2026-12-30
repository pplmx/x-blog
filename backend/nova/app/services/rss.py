"""RSS/sitemap service: feed reads plus public author and sitemap lookup orchestration."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import NamedTuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only
from sqlalchemy.orm.attributes import set_committed_value

from app import auth, models
from app.repositories._base import (
    _effective_publish_col,
    effective_publish_ts,
    public_post_clause,
    utc_now_naive,
)
from app.repositories.categories import (
    get_categories,
    get_category,
    get_category_by_name,
)
from app.repositories.comments import (
    list_public_comment_feed,
)
from app.repositories.notifications import (
    maybe_notify_due_scheduled_posts_throttled as maybe_notify_due_scheduled_posts,
)
from app.repositories.posts import (
    get_posts,
    resolve_public_post_slug,
)
from app.repositories.series import (
    get_series_by_slug,
    get_series_visible_posts,
    list_series,
)
from app.repositories.tags import (
    get_tag,
    get_tags,
)

_PUBLIC_USER_COLUMNS = (
    auth.User.id,
    auth.User.display_name,
    auth.User.bio,
    auth.User.avatar_url,
    auth.User.created_at,
)


async def get_public_author(db: AsyncSession, author_id: int) -> auth.User | None:
    """Admin user by id for public author feeds (callers enforce pen-name visibility)."""
    return (
        await db.execute(select(auth.User).options(load_only(*_PUBLIC_USER_COLUMNS)).where(auth.User.id == author_id))
    ).scalar_one_or_none()


async def get_sitemap_author_data(db: AsyncSession) -> tuple[list[auth.User], dict[int, datetime]]:
    """Writers with a public pen name plus their latest published-post update."""
    writers = list(
        (
            await db.execute(
                select(auth.User)
                .options(load_only(*_PUBLIC_USER_COLUMNS))
                .where(auth.User.display_name.isnot(None))
                .order_by(auth.User.display_name.asc())
            )
        )
        .scalars()
        .all()
    )
    author_lastmod: dict[int, datetime] = {}
    if writers:
        rows = (
            await db.execute(
                select(models.Post.author_id, func.max(models.Post.updated_at))
                .where(
                    models.Post.author_id.isnot(None),
                    public_post_clause(utc_now_naive()),
                    models.Post.author_id.in_([writer.id for writer in writers]),
                )
                .group_by(models.Post.author_id)
            )
        ).all()
        author_lastmod = {
            author_id: lastmod for author_id, lastmod in rows if author_id is not None and lastmod is not None
        }
    return writers, author_lastmod


_SITEMAP_POST_COLUMNS = (
    models.Post.id,
    models.Post.slug,
    models.Post.language,
    models.Post.translation_group_key,
    models.Post.updated_at,
    models.Post.publish_at,
    models.Post.created_at,
    models.Post.cover_image,
)
_SITEMAP_PAGE_COLUMNS = (
    models.Page.id,
    models.Page.slug,
    models.Page.language,
    models.Page.translation_group_key,
    models.Page.updated_at,
)


class SitemapPost(NamedTuple):
    """Lightweight projection row used by the XML sitemap (never Post.content)."""

    id: int
    slug: str
    language: str
    translation_group_key: str | None
    updated_at: datetime | None
    publish_at: datetime | None
    created_at: datetime | None
    cover_image: str | None


class SitemapPage(NamedTuple):
    """Lightweight projection row used by the XML sitemap (never Page.content)."""

    id: int
    slug: str
    language: str
    translation_group_key: str | None
    updated_at: datetime | None


async def get_sitemap_posts_page(db: AsyncSession, offset: int, limit: int) -> list[SitemapPost]:
    """One bounded page of published posts in sitemap order (no bodies)."""
    rows = (
        await db.execute(
            select(*_SITEMAP_POST_COLUMNS)
            .where(public_post_clause(utc_now_naive()))
            .order_by(_effective_publish_col().desc(), models.Post.id.desc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return [SitemapPost(*row) for row in rows]


async def iter_sitemap_posts(db: AsyncSession, page_size: int) -> AsyncIterator[list[SitemapPost]]:
    """Yield published-post sitemap projections in bounded pages."""
    offset = 0
    while True:
        page = await get_sitemap_posts_page(db, offset=offset, limit=page_size)
        if page:
            yield page
        if len(page) < page_size:
            return
        offset += len(page)


async def populate_feed_excerpt_content(db: AsyncSession, posts: list[models.Post]) -> list[models.Post]:
    """Fill deferred post bodies only where a non-full feed needs a fallback.

    When ``full=false`` the list query defers ``Post.content``; ``feed_render``
    still falls back to ``content[:200]`` when a post has no excerpt. Batch
    load only those rows and attach the value without dirtying the ORM object,
    so the renderer never triggers an async lazy load (MissingGreenlet).
    """
    missing_ids = [p.id for p in posts if not p.excerpt]
    if not missing_ids:
        return posts
    rows = (await db.execute(select(models.Post.id, models.Post.content).where(models.Post.id.in_(missing_ids)))).all()
    content_by_id = dict(rows)
    for post in posts:
        if not post.excerpt and post.id in content_by_id:
            set_committed_value(post, "content", content_by_id[post.id])
    return posts


async def list_published_pages(db: AsyncSession) -> list[SitemapPage]:
    """Published static pages for the sitemap (narrow projection, no content)."""
    rows = (await db.execute(select(*_SITEMAP_PAGE_COLUMNS).where(models.Page.published.is_(True)))).all()
    return [SitemapPage(*row) for row in rows]


__all__ = [
    "SitemapPage",
    "SitemapPost",
    "effective_publish_ts",
    "get_categories",
    "get_category",
    "get_category_by_name",
    "get_posts",
    "get_public_author",
    "get_series_by_slug",
    "get_series_visible_posts",
    "get_sitemap_author_data",
    "get_sitemap_posts_page",
    "get_tag",
    "get_tags",
    "iter_sitemap_posts",
    "list_public_comment_feed",
    "list_published_pages",
    "list_series",
    "maybe_notify_due_scheduled_posts",
    "populate_feed_excerpt_content",
    "resolve_public_post_slug",
    "utc_now_naive",
]
