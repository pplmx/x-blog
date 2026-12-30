"""Category CRUD with public post-count projection."""

from __future__ import annotations

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.infra import shared_cache
from app.infra.cache import (
    clear_categories_cache,
    clear_feeds_cache,
    clear_posts_list_cache,
)

from ._base import ReferencedTaxonomyError, public_post_clause, utc_now_naive


async def get_categories(db: AsyncSession, language: str | None = None) -> list[dict]:
    # Unfiltered cache key; language-filtered views use their own key so counts
    # never bleed across filters.
    cache_key = "all_categories" if language is None else f"all_categories:{language}"
    token = await shared_cache.version("categories")
    cached = await shared_cache.get("categories", cache_key)
    if cached is not None:
        return cached

    # One outer join produces the enumeration and public post counts together;
    # the visibility/language guard lives in the ON clause so empty categories
    # survive. Cache plain dicts, not live ORM objects, so values survive
    # across per-request Sessions (invariant documented in cache.py).
    now = utc_now_naive()
    rows = (
        await db.execute(
            select(models.Category.id, models.Category.name, func.count(models.Post.id))
            .outerjoin(
                models.Post,
                and_(
                    models.Post.category_id == models.Category.id,
                    public_post_clause(now),
                    *([models.Post.language == language] if language else []),
                ),
            )
            .group_by(models.Category.id, models.Category.name)
            .order_by(models.Category.id.asc())
        )
    ).all()
    result = [{"id": cat_id, "name": name, "post_count": int(count or 0)} for cat_id, name, count in rows]

    # Publish only if no invalidation raced the DB read.
    await shared_cache.set_value("categories", cache_key, result, expected_version=token)
    return result


async def category_visible_post_count(db: AsyncSession, category_id: int, language: str | None = None) -> int:
    """Count of publicly visible posts in a category (published + effective
    publish time passed), for the single-item /api/categories/{id} endpoint.
    get_categories computes the same number in one grouped query for the list
    payload; without it the item endpoint always reported post_count=0 because
    post_count is derived (not a column) and the schema defaulted."""
    now = utc_now_naive()
    return (
        await db.execute(
            select(func.count(models.Post.id)).where(
                models.Post.category_id == category_id,
                public_post_clause(now),
                *([models.Post.language == language] if language else []),
            )
        )
    ).scalar() or 0


async def get_category(db: AsyncSession, category_id: int) -> models.Category | None:
    return (await db.execute(select(models.Category).where(models.Category.id == category_id))).scalars().first()


async def get_category_by_name(db: AsyncSession, name: str) -> models.Category | None:
    return (await db.execute(select(models.Category).where(models.Category.name == name))).scalars().first()


async def create_category(db: AsyncSession, category: schemas.CategoryCreate) -> models.Category:
    db_category = models.Category(name=category.name)
    db.add(db_category)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError(f"Category with name '{category.name}' already exists") from exc
    await db.refresh(db_category)
    # Clear cache — feeds/sitemap include category browse URLs.
    clear_categories_cache()
    clear_feeds_cache()
    return db_category


async def update_category(
    db: AsyncSession, category_id: int, category: schemas.CategoryCreate
) -> models.Category | None:
    db_category = await get_category(db, category_id)
    if not db_category:
        return None
    db_category.name = category.name
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError(f"Category with name '{category.name}' already exists") from exc
    await db.refresh(db_category)
    # Clear cache — and the POSTS-list + feed caches too: PostList embeds the
    # category's name and the sitemap/scoped feeds render it, so a rename that
    # only invalidated the enumeration cache left /api/posts cards and
    # /sitemap.xml serving the old name for up to the 5-min TTL.
    clear_categories_cache()
    clear_posts_list_cache()
    return db_category


async def delete_category(db: AsyncSession, category_id: int) -> bool:
    db_category = await get_category(db, category_id)
    if not db_category:
        return False
    # Check for posts referencing this category (proactive FK check)
    post_count = (
        await db.execute(select(func.count(models.Post.id)).where(models.Post.category_id == category_id))
    ).scalar() or 0
    if post_count > 0:
        raise ReferencedTaxonomyError("category", int(post_count))
    # CategoryFollow is an additive table with no ORM cascade from
    # Category: purge the follow rows too, or a deleted category leaves stale
    # follows behind that, on SQLite autoincrement id reuse, re-point at an
    # unrelated later category (same orphan class as guest thread subs —
    # deep-dive finding).
    await db.execute(delete(models.CategoryFollow).where(models.CategoryFollow.category_id == category_id))
    # Push subscriptions pin a category id without a DB FK. Disable their
    # new-post opt-in instead of merely clearing the pin: NULL means "all new
    # posts", so clearing alone would broaden a deleted category pin to every
    # post and risk matching a reused category id.
    await db.execute(
        update(models.PushSubscription)
        .where(models.PushSubscription.new_post_category_id == category_id)
        .values(want_new_posts=False, new_post_category_id=None)
    )
    await db.delete(db_category)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("Cannot delete category: it is referenced by posts") from exc
    # Clear cache — feeds/sitemap include category browse URLs.
    clear_categories_cache()
    clear_feeds_cache()
    return True
