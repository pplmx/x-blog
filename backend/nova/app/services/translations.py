"""Post translation-group lifecycle and visibility helpers.

A translation group is an opaque key stored on member posts. The unique index
``uq_posts_translation_group_language`` enforces at most one post per content
language in a group (raw SQL included), while the helpers here layer the
field-level validation, canonical group cleanup, and visibility rules used by
the admin editor and public article detail.
"""

from __future__ import annotations

import re
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.repositories._base import is_publicly_visible, post_status
from app.services import post_lifecycle

TRANSLATION_GROUP_KEY_RE = re.compile(r"^[0-9a-f]{32}$")


class TranslationError(ValueError):
    """Field-level translation pairing failure with an HTTP status."""

    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


def new_translation_group_key() -> str:
    return uuid4().hex


async def ensure_language_available(
    db: AsyncSession,
    group_key: str,
    language: str,
    exclude_ids: set[int] | None = None,
) -> None:
    """Reject a second post in the same language within one translation group."""
    stmt = select(models.Post).where(
        models.Post.translation_group_key == group_key,
        models.Post.language == language,
    )
    if exclude_ids:
        stmt = stmt.where(models.Post.id.not_in(exclude_ids))
    existing = (await db.execute(stmt)).scalars().first()
    if existing is not None:
        raise TranslationError(f"Translation group already contains a post in language '{language}'")


async def prepare_translation_for_new_post(
    db: AsyncSession,
    source: models.Post,
    language: str,
) -> str:
    """Validate a new translation draft and return its group key.

    If the source is not paired yet, mint a key and attach it to the source so
    the new post joins the same group in the caller's transaction.
    """
    if source.language == language:
        raise TranslationError("A translation must use a different content language than its source")
    group_key = source.translation_group_key
    if not group_key:
        group_key = new_translation_group_key()
        source.translation_group_key = group_key
        return group_key
    await ensure_language_available(db, group_key, language, {source.id})
    return group_key


async def link_existing_translation(
    db: AsyncSession,
    source: models.Post,
    target: models.Post,
) -> str:
    """Pair two existing posts as translations and commit the change."""
    if source.id == target.id:
        raise TranslationError("A post cannot be linked as a translation of itself")
    if source.language == target.language:
        raise TranslationError("Translations must use different content languages")

    source_key = source.translation_group_key
    target_key = target.translation_group_key
    if source_key and target_key and source_key != target_key:
        raise TranslationError("One of these posts already belongs to a different translation group")

    group_key = source_key or target_key or new_translation_group_key()
    if source_key or target_key:
        for language in {source.language, target.language}:
            await ensure_language_available(db, group_key, language, {source.id, target.id})

    source.translation_group_key = group_key
    target.translation_group_key = group_key
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise TranslationError("Translation group already contains a matching language") from exc
    await db.refresh(source)
    await db.refresh(target)
    post_lifecycle.invalidate_post_caches()
    return group_key


async def unlink_translation(db: AsyncSession, post: models.Post) -> None:
    """Remove one post from its translation group.

    A group is meaningful only while at least two posts share its key, so when
    at most one member remains its key is cleared as well (no orphan groups).
    """
    group_key = post.translation_group_key
    if not group_key:
        return
    post.translation_group_key = None
    others = (
        (
            await db.execute(
                select(models.Post).where(
                    models.Post.translation_group_key == group_key,
                    models.Post.id != post.id,
                )
            )
        )
        .scalars()
        .all()
    )
    if len(others) <= 1:
        for other in others:
            other.translation_group_key = None
    await db.commit()
    await db.refresh(post)
    post_lifecycle.invalidate_post_caches()


async def cleanup_group_after_delete(
    db: AsyncSession,
    group_key: str | None,
    deleted_post_id: int,
) -> None:
    """Clear a group key from the last remaining member (caller commits)."""
    if not group_key:
        return
    others = (
        (
            await db.execute(
                select(models.Post).where(
                    models.Post.translation_group_key == group_key,
                    models.Post.id != deleted_post_id,
                )
            )
        )
        .scalars()
        .all()
    )
    if len(others) <= 1:
        for other in others:
            other.translation_group_key = None


async def has_group_peer(db: AsyncSession, post: models.Post) -> bool:
    """True when another post shares this post's translation group."""
    if not post.translation_group_key:
        return False
    peer = (
        await db.execute(
            select(models.Post.id)
            .where(
                models.Post.translation_group_key == post.translation_group_key,
                models.Post.id != post.id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return peer is not None


async def public_translations(db: AsyncSession, post: models.Post) -> list[dict[str, str]]:
    """Published language variants of ``post`` (never draft/scheduled/preview)."""
    if not post.translation_group_key:
        return []
    rows = (
        (
            await db.execute(
                select(models.Post)
                .where(
                    models.Post.translation_group_key == post.translation_group_key,
                    models.Post.id != post.id,
                )
                .order_by(models.Post.language, models.Post.id)
            )
        )
        .scalars()
        .all()
    )
    return [
        {"language": row.language, "slug": row.slug, "title": row.title} for row in rows if is_publicly_visible(row)
    ]


async def admin_translations(
    db: AsyncSession,
    post: models.Post,
    *,
    include_self: bool = False,
) -> list[dict[str, object]]:
    """All group members (including drafts/scheduled) for the admin editor."""
    if not post.translation_group_key:
        return []
    rows = (
        (
            await db.execute(
                select(models.Post)
                .where(models.Post.translation_group_key == post.translation_group_key)
                .order_by(models.Post.language, models.Post.id)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": row.id,
            "title": row.title,
            "slug": row.slug,
            "language": row.language,
            "status": post_status(row),
        }
        for row in rows
        if include_self or row.id != post.id
    ]


async def unique_translation_slug(db: AsyncSession, base_slug: str, language: str) -> str:
    """Derive an unused ``<slug>-<lang>[-N]`` slug within the 200-char limit."""
    suffix = f"-{language}"
    stem = base_slug[: 200 - len(suffix)].rstrip("-") or "post"
    candidate = f"{stem}{suffix}"
    counter = 2
    while (
        await db.execute(select(models.Post.id).where(models.Post.slug == candidate))
    ).scalar_one_or_none() is not None:
        counter_suffix = f"-{language}-{counter}"
        stem = base_slug[: 200 - len(counter_suffix)].rstrip("-") or "post"
        candidate = f"{stem}{counter_suffix}"
        counter += 1
    return candidate
