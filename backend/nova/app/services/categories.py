"""Categories service: category read/write and admin count orchestration.

Preserves a per-domain service entry so routers never touch the data layer
directly. Splits the former ``services.content`` pseudo-domain (which fused
categories, tags and series regardless of their separate repos/routers).
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.repositories.categories import (
    category_visible_post_count,
    create_category,
    delete_category,
    get_categories,
    get_category,
    get_category_by_name,
    update_category,
)


async def list_categories_with_post_counts(db: AsyncSession) -> list[dict]:
    """Admin taxonomy list: every category plus its grouped post count."""
    categories = (await db.execute(select(models.Category))).scalars().all()
    rows = (
        await db.execute(
            select(models.Post.category_id, func.count(models.Post.id))
            .where(models.Post.category_id.isnot(None))
            .group_by(models.Post.category_id)
        )
    ).all()
    counts = {cat_id: int(count) for cat_id, count in rows}
    return [{"id": c.id, "name": c.name, "post_count": counts.get(c.id, 0)} for c in categories]


__all__ = [
    "category_visible_post_count",
    "create_category",
    "delete_category",
    "get_categories",
    "get_category",
    "get_category_by_name",
    "list_categories_with_post_counts",
    "update_category",
]
