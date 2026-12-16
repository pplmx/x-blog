"""Post translation-group lifecycle and visibility helpers.

A translation group is an opaque key stored on member posts. The unique index
``uq_posts_translation_group_language`` enforces at most one post per content
language in a group (raw SQL included), while the helpers here layer the
field-level validation, canonical group cleanup, and visibility rules used by
every write path (admin editor, public post writes, Markdown import, backup
restore, revision restore, and delete) plus the public article detail.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import TypeGuard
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


def is_valid_translation_group_key(value: object) -> TypeGuard[str]:
    """True for a canonical 32-char lowercase hex translation-group key."""
    return isinstance(value, str) and TRANSLATION_GROUP_KEY_RE.fullmatch(value) is not None


def validate_translation_group_key(value: object) -> str:
    """Return a canonical group key or raise a 422 field error."""
    if not is_valid_translation_group_key(value):
        raise TranslationError("Translation group key must be a 32-character lowercase hex key")
    return value


def new_translation_group_key() -> str:
    return uuid4().hex


async def _group_member_languages(
    db: AsyncSession,
    group_key: str,
    exclude_ids: set[int] | None = None,
) -> list[str]:
    stmt = select(models.Post.language).where(models.Post.translation_group_key == group_key)
    if exclude_ids:
        stmt = stmt.where(models.Post.id.not_in(exclude_ids))
    return list((await db.execute(stmt)).scalars().all())


async def resolve_group_for_new_member(
    db: AsyncSession,
    group_key: str,
    language: str,
    exclude_ids: set[int] | None = None,
) -> bool:
    """Validate a post joining ``group_key`` and report whether peers exist.

    The single canonical duplicate-language check: every path that assigns a
    language to a grouped post (link, new translation, language change, import,
    and restore) resolves through this rule.
    """
    languages = await _group_member_languages(db, group_key, exclude_ids)
    if language in languages:
        raise TranslationError(f"Translation group already contains a post in language '{language}'")
    return bool(languages)


async def ensure_language_available(
    db: AsyncSession,
    group_key: str,
    language: str,
    exclude_ids: set[int] | None = None,
) -> None:
    """Reject a second post in the same language within one translation group."""
    await resolve_group_for_new_member(db, group_key, language, exclude_ids)


async def ensure_language_change_available(
    db: AsyncSession,
    post: models.Post,
    new_language: str | None,
) -> None:
    """Validate a post's target language against its group before mutating."""
    if not new_language or new_language == post.language or not post.translation_group_key:
        return
    await ensure_language_available(db, post.translation_group_key, new_language, {post.id})


def ensure_group_assignments_valid(
    assignments: Iterable[tuple[str, str | None]],
) -> None:
    """Reject duplicate languages within any group in a batch assignment."""
    seen: set[tuple[str, str]] = set()
    for language, group_key in assignments:
        if not group_key:
            continue
        pair = (group_key, language)
        if pair in seen:
            raise TranslationError(f"Translation group already contains a post in language '{language}'")
        seen.add(pair)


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
    except Exception:
        await db.rollback()
        raise
    await db.refresh(source)
    await db.refresh(target)
    post_lifecycle.invalidate_post_caches()
    return group_key


async def link_translation_by_reference(
    db: AsyncSession,
    source_id: int,
    *,
    target_post_id: int | None = None,
    target_slug: str | None = None,
) -> tuple[models.Post, str]:
    """Resolve both posts and pair them atomically; missing posts are 422."""
    source = await db.get(models.Post, source_id)
    if source is None:
        raise TranslationError("Source post not found")
    if target_post_id is not None:
        target = await db.get(models.Post, target_post_id)
    else:
        target = (await db.execute(select(models.Post).where(models.Post.slug == target_slug))).scalar_one_or_none()
    if target is None:
        raise TranslationError("Target post not found")
    group_key = await link_existing_translation(db, source, target)
    return source, group_key


async def _clear_singleton_groups(
    db: AsyncSession,
    group_keys: set[str] | None = None,
    *,
    exclude_ids: set[int] | None = None,
) -> None:
    if group_keys is not None and not group_keys:
        return
    stmt = select(models.Post).where(models.Post.translation_group_key.isnot(None))
    if group_keys is not None:
        stmt = stmt.where(models.Post.translation_group_key.in_(group_keys))
    if exclude_ids:
        stmt = stmt.where(models.Post.id.not_in(exclude_ids))
    members = list((await db.execute(stmt)).scalars().all())
    counts: dict[str, int] = {}
    for member in members:
        key = member.translation_group_key
        if key is not None:
            counts[key] = counts.get(key, 0) + 1
    for member in members:
        key = member.translation_group_key
        if key is not None and counts.get(key, 0) < 2:
            member.translation_group_key = None


async def clear_singleton_groups(
    db: AsyncSession,
    group_keys: Iterable[str] | None = None,
) -> None:
    """Clear group keys left on a single-member group (caller commits).

    With ``group_keys=None`` every keyed group is normalized; backup restore
    uses that after rewriting snapshot assignments so a member moved out of a
    pair never leaves its former peer with an orphaned key.
    """
    keys = None if group_keys is None else {key for key in group_keys if key}
    await _clear_singleton_groups(db, keys)


async def unlink_translation(db: AsyncSession, post: models.Post) -> None:
    """Remove one post from its translation group.

    A group is meaningful only while at least two posts share its key, so when
    at most one member remains its key is cleared as well (no orphan groups).
    """
    group_key = post.translation_group_key
    if not group_key:
        return
    post.translation_group_key = None
    await clear_singleton_groups(db, {group_key})
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise TranslationError("Could not unlink translation") from exc
    except Exception:
        await db.rollback()
        raise
    await db.refresh(post)
    post_lifecycle.invalidate_post_caches()


async def unlink_post_translation(db: AsyncSession, post_id: int) -> None:
    """Unpair a post by id; a missing post is a 422 conflict."""
    post = await db.get(models.Post, post_id)
    if post is None:
        raise TranslationError("Post not found")
    await unlink_translation(db, post)


async def cleanup_group_after_delete(
    db: AsyncSession,
    group_key: str | None,
    deleted_post_id: int,
) -> None:
    """Clear a group key from the last remaining member (caller commits)."""
    if not group_key:
        return
    # Exclude the deleted row explicitly so it never counts as a remaining
    # peer even before the caller's DELETE is flushed.
    await _clear_singleton_groups(db, {group_key}, exclude_ids={deleted_post_id})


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
