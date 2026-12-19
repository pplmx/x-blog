"""Static-page translation-group lifecycle and visibility helpers.

Mirrors the post translation pairing contract: a group key is stored on member
pages, the unique index ``uq_pages_translation_group_language`` enforces at
most one page per content language in a group (raw SQL included), and these
helpers own key validation, duplicate-language checks, singleton cleanup, and
public/admin visibility across every write path (admin editor, translation
draft creation, linking/unlinking, delete, and backup restore).
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.services.translations import (
    TranslationError,
    is_valid_translation_group_key,
    new_translation_group_key,
)

__all__ = [
    "TranslationError",
    "admin_page_translations",
    "admin_translations_by_group",
    "cleanup_group_after_delete",
    "clear_singleton_groups",
    "ensure_group_assignments_valid",
    "ensure_language_available",
    "ensure_language_change_available",
    "is_valid_translation_group_key",
    "link_existing_page_translation",
    "link_page_translation_by_reference",
    "prepare_translation_for_new_page",
    "public_page_translations",
    "unique_page_translation_slug",
    "unlink_page_translation",
]


async def _group_member_languages(
    db: AsyncSession,
    group_key: str,
    exclude_ids: set[int] | None = None,
) -> list[str]:
    stmt = select(models.Page.language).where(models.Page.translation_group_key == group_key)
    if exclude_ids:
        stmt = stmt.where(models.Page.id.not_in(exclude_ids))
    return list((await db.execute(stmt)).scalars().all())


async def ensure_language_available(
    db: AsyncSession,
    group_key: str,
    language: str,
    exclude_ids: set[int] | None = None,
) -> None:
    """Reject a second page in the same language within one translation group."""
    languages = await _group_member_languages(db, group_key, exclude_ids)
    if language in languages:
        raise TranslationError(f"Translation group already contains a page in language '{language}'")


async def ensure_language_change_available(
    db: AsyncSession,
    page: models.Page,
    new_language: str | None,
) -> None:
    """Validate a page's target language against its group before mutating."""
    if not new_language or new_language == page.language or not page.translation_group_key:
        return
    await ensure_language_available(db, page.translation_group_key, new_language, {page.id})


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
            raise TranslationError(f"Translation group already contains a page in language '{language}'")
        seen.add(pair)


async def prepare_translation_for_new_page(
    db: AsyncSession,
    source: models.Page,
    language: str,
) -> str:
    """Validate a new translation draft and return its group key.

    If the source is not paired yet, mint a key and attach it to the source so
    the new page joins the same group in the caller's transaction.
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


async def link_existing_page_translation(
    db: AsyncSession,
    source: models.Page,
    target: models.Page,
) -> str:
    """Pair two existing pages as translations and commit the change."""
    if source.id == target.id:
        raise TranslationError("A page cannot be linked as a translation of itself")
    if source.language == target.language:
        raise TranslationError("Translations must use different content languages")

    source_key = source.translation_group_key
    target_key = target.translation_group_key
    if source_key and target_key and source_key != target_key:
        raise TranslationError("One of these pages already belongs to a different translation group")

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
    return group_key


async def link_page_translation_by_reference(
    db: AsyncSession,
    source_id: int,
    *,
    target_page_id: int | None = None,
    target_slug: str | None = None,
) -> tuple[models.Page, str]:
    """Resolve both pages and pair them atomically; missing pages are 422."""
    source = await db.get(models.Page, source_id)
    if source is None:
        raise TranslationError("Source page not found")
    if target_page_id is not None:
        target = await db.get(models.Page, target_page_id)
    else:
        target = (await db.execute(select(models.Page).where(models.Page.slug == target_slug))).scalar_one_or_none()
    if target is None:
        raise TranslationError("Target page not found")
    group_key = await link_existing_page_translation(db, source, target)
    return source, group_key


async def _clear_singleton_groups(
    db: AsyncSession,
    group_keys: set[str] | None = None,
    *,
    exclude_ids: set[int] | None = None,
) -> None:
    if group_keys is not None and not group_keys:
        return
    stmt = select(models.Page).where(models.Page.translation_group_key.isnot(None))
    if group_keys is not None:
        stmt = stmt.where(models.Page.translation_group_key.in_(group_keys))
    if exclude_ids:
        stmt = stmt.where(models.Page.id.not_in(exclude_ids))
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
    *,
    exclude_ids: set[int] | None = None,
) -> None:
    """Clear group keys left on a single-member group (caller commits)."""
    keys = None if group_keys is None else {key for key in group_keys if key}
    await _clear_singleton_groups(db, keys, exclude_ids=exclude_ids)


async def unlink_page_translation(db: AsyncSession, page_id: int) -> None:
    """Remove one page from its translation group; a missing page is 422."""
    page = await db.get(models.Page, page_id)
    if page is None:
        raise TranslationError("Page not found")
    group_key = page.translation_group_key
    if not group_key:
        return
    page.translation_group_key = None
    await clear_singleton_groups(db, {group_key})
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise TranslationError("Could not unlink translation") from exc
    except Exception:
        await db.rollback()
        raise
    await db.refresh(page)


async def cleanup_group_after_delete(
    db: AsyncSession,
    group_key: str | None,
    deleted_page_id: int,
) -> None:
    """Clear a group key from the last remaining member (caller commits)."""
    if not group_key:
        return
    await _clear_singleton_groups(db, {group_key}, exclude_ids={deleted_page_id})


def _admin_item(page: models.Page) -> dict[str, object]:
    return {
        "id": page.id,
        "title": page.title,
        "slug": page.slug,
        "language": page.language,
        "status": "published" if page.published else "draft",
    }


async def admin_translations_by_group(
    db: AsyncSession,
    group_keys: Iterable[str],
) -> dict[str, list[dict[str, object]]]:
    """All group members (drafts included), keyed by translation group key."""
    keys = {key for key in group_keys if key}
    if not keys:
        return {}
    rows = (
        (
            await db.execute(
                select(models.Page)
                .where(models.Page.translation_group_key.in_(keys))
                .order_by(models.Page.language, models.Page.id)
            )
        )
        .scalars()
        .all()
    )
    grouped: dict[str, list[dict[str, object]]] = {key: [] for key in keys}
    for row in rows:
        if row.translation_group_key is not None:
            grouped[row.translation_group_key].append(_admin_item(row))
    return grouped


async def admin_page_translations(
    db: AsyncSession,
    page: models.Page,
    *,
    include_self: bool = False,
) -> list[dict[str, object]]:
    """All group members (including drafts) for the admin manager."""
    if not page.translation_group_key:
        return []
    grouped = await admin_translations_by_group(db, [page.translation_group_key])
    items = grouped.get(page.translation_group_key, [])
    return [item for item in items if include_self or item["id"] != page.id]


async def has_group_peer(db: AsyncSession, page: models.Page) -> bool:
    """True when another page shares this page's translation group."""
    if not page.translation_group_key:
        return False
    peer = (
        await db.execute(
            select(models.Page.id)
            .where(
                models.Page.translation_group_key == page.translation_group_key,
                models.Page.id != page.id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return peer is not None


async def public_page_translations(db: AsyncSession, page: models.Page) -> list[dict[str, str]]:
    """Published language variants of ``page`` (draft translations never leak)."""
    if not page.translation_group_key:
        return []
    rows = (
        (
            await db.execute(
                select(models.Page)
                .where(
                    models.Page.translation_group_key == page.translation_group_key,
                    models.Page.id != page.id,
                )
                .order_by(models.Page.language, models.Page.id)
            )
        )
        .scalars()
        .all()
    )
    return [{"language": row.language, "slug": row.slug, "title": row.title} for row in rows if row.published]


async def unique_page_translation_slug(db: AsyncSession, base_slug: str, language: str) -> str:
    """Derive an unused ``<slug>-<lang>[-N]`` slug within the 200-char limit."""
    suffix = f"-{language}"
    stem = base_slug[: 200 - len(suffix)].rstrip("-") or "page"
    candidate = f"{stem}{suffix}"
    counter = 2
    while (
        await db.execute(select(models.Page.id).where(models.Page.slug == candidate))
    ).scalar_one_or_none() is not None:
        counter_suffix = f"-{language}-{counter}"
        stem = base_slug[: 200 - len(counter_suffix)].rstrip("-") or "page"
        candidate = f"{stem}{counter_suffix}"
        counter += 1
    return candidate
