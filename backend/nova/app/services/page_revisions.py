"""Per-page immutable revision snapshots for the static pages CMS.

Mirrors the post revision contract: snapshots are captured on create, import,
translation-draft creation, and update, plus before a restore so restoring is
itself undoable. Only editable content fields are stored; translation group
pairing remains structural metadata managed by ``page_translations``.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.repositories.posts import record_slug_redirect
from app.services import page_preview as page_preview_service
from app.services import page_translations

MAX_REVISIONS_PER_PAGE = 100


async def snapshot_page_revision(db: AsyncSession, page: models.Page) -> None:
    """Persist the page's current editable state as a revision (caller commits).

    The initial flush assigns ``page.id`` on create and surfaces constraint
    errors before the revision row is added. History is capped per page so
    repeated edits cannot grow it without bound.
    """
    await db.flush()
    db.add(
        models.PageRevision(
            page_id=page.id,
            title=page.title,
            slug=page.slug,
            language=page.language,
            content=page.content,
            published=bool(page.published),
        )
    )
    await db.flush()
    overflow_ids = (
        (
            await db.execute(
                select(models.PageRevision.id)
                .where(models.PageRevision.page_id == page.id)
                .order_by(models.PageRevision.id.desc())
                .offset(MAX_REVISIONS_PER_PAGE)
            )
        )
        .scalars()
        .all()
    )
    if overflow_ids:
        await db.execute(delete(models.PageRevision).where(models.PageRevision.id.in_(overflow_ids)))


async def get_page_revisions(
    db: AsyncSession,
    page_id: int,
    limit: int = 100,
) -> list[models.PageRevision]:
    """Newest-first revision history for a page, bounded by ``limit``."""
    return list(
        (
            await db.execute(
                select(models.PageRevision)
                .where(models.PageRevision.page_id == page_id)
                .order_by(models.PageRevision.id.desc())
                .limit(limit)
            )
        ).scalars()
    )


async def get_page_revision(
    db: AsyncSession,
    page_id: int,
    revision_id: int,
) -> models.PageRevision | None:
    return (
        (
            await db.execute(
                select(models.PageRevision).where(
                    models.PageRevision.id == revision_id,
                    models.PageRevision.page_id == page_id,
                )
            )
        )
        .scalars()
        .first()
    )


async def restore_page_revision(
    db: AsyncSession,
    page_id: int,
    revision_id: int,
) -> models.Page:
    """Apply a stored revision to the live page, snapshotting the current state
    first so the restore itself is part of the history (undoable)."""
    page = await db.get(models.Page, page_id)
    if not page:
        raise ValueError("Page not found")
    target = await get_page_revision(db, page_id, revision_id)
    if not target:
        raise ValueError("Revision not found")

    # A restore can change the content language; validate against the current
    # translation group before snapshotting or mutating anything.
    await page_translations.ensure_language_change_available(db, page, target.language)

    if target.slug != page.slug:
        clash = (
            await db.execute(
                select(models.Page.id).where(
                    models.Page.slug == target.slug,
                    models.Page.id != page.id,
                )
            )
        ).scalar_one_or_none()
        if clash is not None:
            raise ValueError("Slug already in use")

    previous_published = bool(page.published)
    await snapshot_page_revision(db, page)
    if bool(target.published) or previous_published or target.slug != page.slug or target.language != page.language:
        await page_preview_service.revoke_preview_links_for_page(db, page.id)
    if target.slug != page.slug:
        await record_slug_redirect(db, "page", page.slug, target.slug)
    page.title = target.title
    page.slug = target.slug
    page.language = target.language
    page.content = target.content
    page.published = bool(target.published)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "translation_group" in str(exc.orig).lower():
            raise page_translations.TranslationError("Translation group already contains a matching language") from exc
        raise ValueError("Slug already in use") from exc
    await db.refresh(page)
    return page
