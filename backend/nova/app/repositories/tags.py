"""Tag CRUD with public post-count projection."""

from __future__ import annotations

from sqlalchemy import and_, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.infra import shared_cache
from app.infra.cache import (
    clear_feeds_cache,
    clear_posts_list_cache,
    clear_tags_cache,
)

from ._base import ReferencedTaxonomyError, public_post_clause, utc_now_naive


async def get_tags(db: AsyncSession, language: str | None = None) -> list[dict]:
    # Check cache first. Unfiltered uses the historical key; language scopes
    # get distinct entries so filtered counts never bleed across filters.
    cache_key = "all_tags" if language is None else f"all_tags:{language}"
    token = await shared_cache.version("tags")
    cached = await shared_cache.get("tags", cache_key)
    if cached is not None:
        return cached

    # One outer join over post_tags/posts produces names + public counts; the
    # guard lives in the ON clause so unused tags survive with count 0.
    now = utc_now_naive()
    rows = (
        await db.execute(
            select(models.Tag.id, models.Tag.name, func.count(models.Post.id))
            .outerjoin(models.post_tags, models.post_tags.c.tag_id == models.Tag.id)
            .outerjoin(
                models.Post,
                and_(
                    models.Post.id == models.post_tags.c.post_id,
                    public_post_clause(now),
                    *([models.Post.language == language] if language else []),
                ),
            )
            .group_by(models.Tag.id, models.Tag.name)
            .order_by(models.Tag.id.asc())
        )
    ).all()
    result = [{"id": tag_id, "name": name, "post_count": int(count or 0)} for tag_id, name, count in rows]

    # Publish only if no invalidation raced the DB read.
    await shared_cache.set_value("tags", cache_key, result, expected_version=token)
    return result


async def tag_visible_post_count(db: AsyncSession, tag_id: int, language: str | None = None) -> int:
    """Count of publicly visible posts with a tag (published + effective publish
    time passed), for the single-item /api/tags/{id} endpoint. Same rationale as
    category_visible_post_count: post_count is derived, and the item endpoint
    used to report 0 unconditionally."""
    now = utc_now_naive()
    return (
        await db.execute(
            select(func.count(models.post_tags.c.post_id))
            .join(models.Post, models.Post.id == models.post_tags.c.post_id)
            .where(
                models.post_tags.c.tag_id == tag_id,
                public_post_clause(now),
                *([models.Post.language == language] if language else []),
            )
        )
    ).scalar() or 0


async def get_tag(db: AsyncSession, tag_id: int) -> models.Tag | None:
    return (await db.execute(select(models.Tag).where(models.Tag.id == tag_id))).scalars().first()


async def get_tag_by_name(db: AsyncSession, name: str) -> models.Tag | None:
    return (await db.execute(select(models.Tag).where(models.Tag.name == name))).scalars().first()


async def create_tag(db: AsyncSession, tag: schemas.TagCreate) -> models.Tag:
    db_tag = models.Tag(name=tag.name)
    db.add(db_tag)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError(f"Tag with name '{tag.name}' already exists") from exc
    await db.refresh(db_tag)
    # Clear cache — feeds/sitemap include tag browse URLs.
    clear_tags_cache()
    clear_feeds_cache()
    return db_tag


async def update_tag(db: AsyncSession, tag_id: int, tag: schemas.TagCreate) -> models.Tag | None:
    db_tag = await get_tag(db, tag_id)
    if db_tag:
        db_tag.name = tag.name
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            raise ValueError(f"Tag with name '{tag.name}' already exists") from exc
        await db.refresh(db_tag)
        # Clear cache — and the POSTS-list + feed caches too: PostList embeds
        # this tag's name and the sitemap renders it, so the rename must not
        # leave /api/posts cards and /sitemap.xml showing the old name until the
        # 5-min TTL (same rationale as update_category).
        clear_tags_cache()
        clear_posts_list_cache()
    return db_tag


async def delete_tag(db: AsyncSession, tag_id: int) -> bool:
    db_tag = await get_tag(db, tag_id)
    if db_tag:
        # Check for posts referencing this tag (proactive FK check)
        post_count = (
            await db.execute(select(func.count(models.post_tags.c.post_id)).where(models.post_tags.c.tag_id == tag_id))
        ).scalar() or 0
        if post_count > 0:
            raise ReferencedTaxonomyError("tag", int(post_count))
        # TagFollow is an additive table with no ORM cascade from Tag:
        # purge the follow rows too, or a deleted tag leaves stale follows that,
        # on SQLite autoincrement id reuse, re-point at an unrelated later tag
        # (same orphan class as category follows + guest thread subs).
        await db.execute(delete(models.TagFollow).where(models.TagFollow.tag_id == tag_id))
        await db.delete(db_tag)
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            raise ValueError("Cannot delete tag: it is referenced by posts") from exc
        # Clear cache — feeds/sitemap include tag browse URLs.
        clear_tags_cache()
        clear_feeds_cache()
        return True
    return False
