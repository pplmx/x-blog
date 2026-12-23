"""Tags service: tag read/write and admin count orchestration.

Preserves a per-domain service entry so routers never touch the data layer
directly. Splits the former ``services.content`` pseudo-domain.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.repositories.tags import (
    create_tag,
    delete_tag,
    get_tag,
    get_tag_by_name,
    get_tags,
    tag_visible_post_count,
    update_tag,
)


async def list_tags_with_post_counts(db: AsyncSession) -> list[dict]:
    """Admin taxonomy list: every tag plus its grouped post count."""
    tags = (await db.execute(select(models.Tag))).scalars().all()
    rows = (
        await db.execute(
            select(models.post_tags.c.tag_id, func.count(models.post_tags.c.post_id)).group_by(
                models.post_tags.c.tag_id
            )
        )
    ).all()
    counts = {tag_id: int(count) for tag_id, count in rows}
    return [{"id": t.id, "name": t.name, "post_count": counts.get(t.id, 0)} for t in tags]


__all__ = [
    "create_tag",
    "delete_tag",
    "get_tag",
    "get_tag_by_name",
    "get_tags",
    "list_tags_with_post_counts",
    "tag_visible_post_count",
    "update_tag",
]
