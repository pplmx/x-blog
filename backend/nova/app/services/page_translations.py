"""Static-page translation-group lifecycle and visibility helpers.

Mirrors the post translation pairing contract: a group key is stored on member
pages, the unique index ``uq_pages_translation_group_language`` enforces at
most one page per content language in a group (raw SQL included), and these
helpers own key validation, duplicate-language checks, singleton cleanup, and
public/admin visibility across every write path (admin editor, translation
draft creation, linking/unlinking, delete, and backup restore). The
model-independent mechanics live in ``translation_groups`` and are shared with
posts.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.services import translation_groups as groups
from app.services.translation_groups import (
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
    "new_translation_group_key",
    "prepare_translation_for_new_page",
    "public_page_translations",
    "unique_page_translation_slug",
    "unlink_page_translation",
]


async def ensure_language_available(
    db: AsyncSession,
    group_key: str,
    language: str,
    exclude_ids: set[int] | None = None,
) -> None:
    """Reject a second page in the same language within one translation group."""
    await groups.ensure_language_available(db, models.Page, "page", group_key, language, exclude_ids)


async def ensure_language_change_available(
    db: AsyncSession,
    page: models.Page,
    new_language: str | None,
) -> None:
    """Validate a page's target language against its group before mutating."""
    await groups.ensure_language_change_available(db, models.Page, "page", page, new_language)


def ensure_group_assignments_valid(
    assignments: Iterable[tuple[str, str | None]],
) -> None:
    """Reject duplicate languages within any group in a batch assignment."""
    groups.ensure_group_assignments_valid(assignments, noun="page")


async def prepare_translation_for_new_page(
    db: AsyncSession,
    source: models.Page,
    language: str,
) -> str:
    """Validate a new translation draft and return its group key.

    If the source is not paired yet, mint a key and attach it to the source so
    the new page joins the same group in the caller's transaction.
    """
    return await groups.prepare_translation_for_new_member(db, models.Page, "page", source, language)


async def link_existing_page_translation(
    db: AsyncSession,
    source: models.Page,
    target: models.Page,
) -> str:
    """Pair two existing pages as translations and commit the change."""
    return await groups.link_existing_translation(db, models.Page, "page", "pages", source, target)


async def link_page_translation_by_reference(
    db: AsyncSession,
    source_id: int,
    *,
    target_page_id: int | None = None,
    target_slug: str | None = None,
) -> tuple[models.Page, str]:
    """Resolve both pages and pair them atomically; missing pages are 422."""
    return await groups.link_translation_by_reference(
        db,
        models.Page,
        "page",
        "pages",
        source_id,
        target_id=target_page_id,
        target_slug=target_slug,
    )


async def clear_singleton_groups(
    db: AsyncSession,
    group_keys: Iterable[str] | None = None,
    *,
    exclude_ids: set[int] | None = None,
) -> None:
    """Clear group keys left on a single-member group (caller commits)."""
    await groups.clear_singleton_groups(db, models.Page, group_keys, exclude_ids=exclude_ids)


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
    await groups.cleanup_group_after_delete(db, models.Page, group_key, deleted_page_id)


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
    return await groups.has_group_peer(db, models.Page, page)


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
    return await groups.unique_translation_slug(db, models.Page, base_slug, language, fallback="page")
