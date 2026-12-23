"""Public author discovery and visible post counts.

Only admins who chose a public pen name (``display_name``) have a public
presence; login usernames are never exposed. Post counts apply the same
publicly-visible predicate (published and effective publish time passed) as
the post-list and archive routes, so scheduled-future drafts never leak into
the author index.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app import auth, models, schemas
from app.repositories._base import public_post_clause, utc_now_naive

__all__ = ["get_public_author", "list_public_authors"]


_PUBLIC_USER_COLUMNS = (
    auth.User.id,
    auth.User.display_name,
    auth.User.bio,
    auth.User.avatar_url,
    auth.User.created_at,
)


async def get_public_author(db: AsyncSession, author_id: int) -> auth.User | None:
    """Return a pen-named admin by id, else ``None`` (no-oracle public author)."""
    user = (
        await db.execute(select(auth.User).options(load_only(*_PUBLIC_USER_COLUMNS)).where(auth.User.id == author_id))
    ).scalar_one_or_none()
    if user is None or not user.display_name:
        return None
    return user


async def list_public_authors(db: AsyncSession) -> list[schemas.AuthorIndex]:
    """Every pen-named admin with their publicly visible post count."""
    writers = (
        await db.execute(
            select(auth.User)
            .options(load_only(*_PUBLIC_USER_COLUMNS))
            .where(auth.User.display_name.isnot(None))
            .order_by(auth.User.display_name)
        )
    ).scalars()
    now = utc_now_naive()
    rows = (
        await db.execute(
            select(models.Post.author_id, func.count(models.Post.id))
            .where(
                models.Post.author_id.isnot(None),
                public_post_clause(now),
            )
            .group_by(models.Post.author_id)
        )
    ).all()
    counts = {author_id: int(count) for author_id, count in rows}
    items: list[schemas.AuthorIndex] = []
    for user in writers:
        if user.display_name is None:
            continue
        items.append(
            schemas.AuthorIndex(
                id=user.id,
                display_name=user.display_name,
                post_count=counts.get(user.id, 0),
                bio=user.bio,
                avatar_url=user.avatar_url,
            )
        )
    return items
