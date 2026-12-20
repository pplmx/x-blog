"""Shared translation-group primitives for posts and static pages.

Posts and pages store translation pairing the same way: an opaque group key on
each member row plus a unique ``(translation_group_key, language)`` index.
These helpers own the shared validation, duplicate-language checks, singleton
cleanup, linking, and slug derivation so the post and page wrappers cannot
drift apart.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any, TypeGuard
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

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


async def group_member_languages(
    db: AsyncSession,
    model: Any,
    group_key: str,
    exclude_ids: set[int] | None = None,
) -> list[str]:
    stmt = select(model.language).where(model.translation_group_key == group_key)
    if exclude_ids:
        stmt = stmt.where(model.id.not_in(exclude_ids))
    return list((await db.execute(stmt)).scalars().all())


async def ensure_language_available(
    db: AsyncSession,
    model: Any,
    noun: str,
    group_key: str,
    language: str,
    exclude_ids: set[int] | None = None,
) -> None:
    """Reject a second member in the same language within one group."""
    languages = await group_member_languages(db, model, group_key, exclude_ids)
    if language in languages:
        raise TranslationError(f"Translation group already contains a {noun} in language '{language}'")


async def ensure_language_change_available(
    db: AsyncSession,
    model: Any,
    noun: str,
    member: Any,
    new_language: str | None,
) -> None:
    """Validate a member's target language against its group before mutating."""
    if not new_language or new_language == member.language or not member.translation_group_key:
        return
    await ensure_language_available(db, model, noun, member.translation_group_key, new_language, {member.id})


def ensure_group_assignments_valid(
    assignments: Iterable[tuple[str, str | None]],
    *,
    noun: str,
) -> None:
    """Reject duplicate languages within any group in a batch assignment."""
    seen: set[tuple[str, str]] = set()
    for language, group_key in assignments:
        if not group_key:
            continue
        pair = (group_key, language)
        if pair in seen:
            raise TranslationError(f"Translation group already contains a {noun} in language '{language}'")
        seen.add(pair)


async def prepare_translation_for_new_member(
    db: AsyncSession,
    model: Any,
    noun: str,
    source: Any,
    language: str,
) -> str:
    """Validate a new translation draft and return its group key.

    If the source is not paired yet, mint a key and attach it to the source so
    the new member joins the same group in the caller's transaction.
    """
    if source.language == language:
        raise TranslationError("A translation must use a different content language than its source")
    group_key = source.translation_group_key
    if not group_key:
        group_key = new_translation_group_key()
        source.translation_group_key = group_key
        return group_key
    await ensure_language_available(db, model, noun, group_key, language, {source.id})
    return group_key


async def link_existing_translation(
    db: AsyncSession,
    model: Any,
    noun: str,
    noun_plural: str,
    source: Any,
    target: Any,
    *,
    after_commit: Callable[[], None] | None = None,
) -> str:
    """Pair two existing members as translations and commit the change."""
    if source.id == target.id:
        raise TranslationError(f"A {noun} cannot be linked as a translation of itself")
    if source.language == target.language:
        raise TranslationError("Translations must use different content languages")

    source_key = source.translation_group_key
    target_key = target.translation_group_key
    if source_key and target_key and source_key != target_key:
        raise TranslationError(f"One of these {noun_plural} already belongs to a different translation group")

    group_key = source_key or target_key or new_translation_group_key()
    if source_key or target_key:
        for language in {source.language, target.language}:
            await ensure_language_available(db, model, noun, group_key, language, {source.id, target.id})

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
    if after_commit is not None:
        after_commit()
    return group_key


async def link_translation_by_reference(
    db: AsyncSession,
    model: Any,
    noun: str,
    noun_plural: str,
    source_id: int,
    *,
    target_id: int | None = None,
    target_slug: str | None = None,
    after_commit: Callable[[], None] | None = None,
) -> tuple[Any, str]:
    """Resolve both members and pair them atomically; missing rows are 422."""
    source = await db.get(model, source_id)
    if source is None:
        raise TranslationError(f"Source {noun} not found")
    if target_id is not None:
        target = await db.get(model, target_id)
    else:
        target = (await db.execute(select(model).where(model.slug == target_slug))).scalar_one_or_none()
    if target is None:
        raise TranslationError(f"Target {noun} not found")
    group_key = await link_existing_translation(
        db,
        model,
        noun,
        noun_plural,
        source,
        target,
        after_commit=after_commit,
    )
    return source, group_key


async def clear_singleton_groups(
    db: AsyncSession,
    model: Any,
    group_keys: Iterable[str] | None = None,
    *,
    exclude_ids: set[int] | None = None,
) -> None:
    """Clear group keys left on a single-member group (caller commits)."""
    keys = None if group_keys is None else {key for key in group_keys if key}
    if keys is not None and not keys:
        return
    stmt = select(model).where(model.translation_group_key.isnot(None))
    if keys is not None:
        stmt = stmt.where(model.translation_group_key.in_(keys))
    if exclude_ids:
        stmt = stmt.where(model.id.not_in(exclude_ids))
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


async def cleanup_group_after_delete(
    db: AsyncSession,
    model: Any,
    group_key: str | None,
    deleted_id: int,
) -> None:
    """Clear a group key from the last remaining member (caller commits)."""
    if not group_key:
        return
    await clear_singleton_groups(db, model, {group_key}, exclude_ids={deleted_id})


async def has_group_peer(db: AsyncSession, model: Any, member: Any) -> bool:
    """True when another member shares this member's translation group."""
    if not member.translation_group_key:
        return False
    peer = (
        await db.execute(
            select(model.id)
            .where(
                model.translation_group_key == member.translation_group_key,
                model.id != member.id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return peer is not None


async def unique_translation_slug(
    db: AsyncSession,
    model: Any,
    base_slug: str,
    language: str,
    *,
    fallback: str,
) -> str:
    """Derive an unused ``<slug>-<lang>[-N]`` slug within the 200-char limit."""
    suffix = f"-{language}"
    stem = base_slug[: 200 - len(suffix)].rstrip("-") or fallback
    candidate = f"{stem}{suffix}"
    counter = 2
    while (await db.execute(select(model.id).where(model.slug == candidate))).scalar_one_or_none() is not None:
        counter_suffix = f"-{language}-{counter}"
        stem = base_slug[: 200 - len(counter_suffix)].rstrip("-") or fallback
        candidate = f"{stem}{counter_suffix}"
        counter += 1
    return candidate
