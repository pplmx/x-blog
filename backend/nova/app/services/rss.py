"""RSS/sitemap service: feed reads plus public author and sitemap lookup orchestration."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app import auth, models
from app.repositories._base import (
    effective_publish_ts,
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
                    models.Post.published.is_(True),
                    models.Post.author_id.in_([writer.id for writer in writers]),
                )
                .group_by(models.Post.author_id)
            )
        ).all()
        author_lastmod = {
            author_id: lastmod for author_id, lastmod in rows if author_id is not None and lastmod is not None
        }
    return writers, author_lastmod


async def list_published_pages(db: AsyncSession) -> list[models.Page]:
    """Published static pages for the sitemap."""
    return list((await db.execute(select(models.Page).where(models.Page.published.is_(True)))).scalars().all())


__all__ = [
    "effective_publish_ts",
    "get_categories",
    "get_category",
    "get_category_by_name",
    "get_posts",
    "get_public_author",
    "get_series_by_slug",
    "get_series_visible_posts",
    "get_sitemap_author_data",
    "get_tag",
    "get_tags",
    "list_public_comment_feed",
    "list_published_pages",
    "list_series",
    "maybe_notify_due_scheduled_posts",
    "resolve_public_post_slug",
    "utc_now_naive",
]
