"""Static-page orchestration: public reads, admin CRUD and translation drafts.

Keeps ``routers.pages`` a thin HTTP shell: page queries and the multi-step
write paths (slug redirects, revision snapshots, preview-link revocation,
translation-group cleanup, feed-cache invalidation) live here so the public
and admin surfaces share one transaction boundary.
"""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.core.config import ContentLanguage
from app.infra.cache import clear_feeds_cache
from app.repositories import pages as pages_repo
from app.services import page_preview, page_revisions, page_translations
from app.services import series as series_service

__all__ = [
    "PageError",
    "count_published_pages",
    "create_imported_page",
    "create_page",
    "create_translation_draft",
    "delete_page",
    "get_public_page",
    "get_published_page",
    "list_admin_pages_with_translations",
    "list_public_pages",
    "require_page",
    "update_page",
]


class PageError(Exception):
    """Domain failure the router maps to a consistent HTTP error."""

    def __init__(
        self,
        detail: str,
        status_code: int = 400,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.headers = headers


async def list_public_pages(
    db: AsyncSession,
    language: ContentLanguage | None = None,
) -> list[models.Page]:
    return await pages_repo.list_published_pages(db, language)


async def count_published_pages(db: AsyncSession) -> int:
    return await pages_repo.count_published_pages(db)


async def get_published_page(db: AsyncSession, slug: str) -> models.Page | None:
    """Published static page by exact slug, or ``None`` (no redirect check)."""
    return await pages_repo.get_published_page_by_slug(db, slug)


async def get_public_page(db: AsyncSession, slug: str) -> models.Page:
    page = await pages_repo.get_published_page_by_slug(db, slug)
    if page is not None:
        return page
    # Slug-change redirect: a re-slugged page's old URL points at the canonical
    # target, but only while that target is publicly readable — a hidden/draft
    # target must not leak its slug through the redirect header (same no-oracle
    # 404 as an unknown slug).
    redirect_target = await series_service.resolve_slug_redirect(db, "page", slug)
    if redirect_target and await pages_repo.get_published_page_by_slug(db, redirect_target) is not None:
        raise PageError(
            "Page not found",
            status_code=404,
            headers={"X-Redirect-To": f"/pages/{redirect_target}"},
        )
    raise PageError("Page not found", status_code=404)


async def list_admin_pages_with_translations(
    db: AsyncSession,
    language: ContentLanguage | None = None,
) -> list[tuple[models.Page, list[dict[str, object]]]]:
    pages = await pages_repo.list_admin_pages(db, language)
    grouped = await page_translations.admin_translations_by_group(
        db,
        [p.translation_group_key for p in pages if p.translation_group_key],
    )
    return [
        (
            page,
            [item for item in grouped.get(page.translation_group_key or "", []) if item["id"] != page.id],
        )
        for page in pages
    ]


async def require_page(db: AsyncSession, page_id: int) -> models.Page:
    page = await pages_repo.get_page_by_id(db, page_id)
    if page is None:
        raise PageError("Page not found", status_code=404)
    return page


async def create_page(db: AsyncSession, page_in: schemas.PageCreate) -> models.Page:
    existing = await pages_repo.get_page_by_slug(db, page_in.slug)
    if existing is not None:
        raise PageError("Slug already in use", status_code=409)
    if page_in.translation_group_key:
        try:
            await page_translations.ensure_language_available(
                db,
                page_in.translation_group_key,
                page_in.language,
            )
        except page_translations.TranslationError as exc:
            raise PageError(str(exc), status_code=exc.status_code) from exc
    return await _persist_new_page(
        db,
        page_in,
        translation_conflict_status=422,
        translation_conflict_detail="Translation group already contains a matching language",
        slug_conflict_detail="Slug already in use",
    )


async def create_imported_page(db: AsyncSession, page_in: schemas.PageCreate) -> models.Page:
    return await _persist_new_page(
        db,
        page_in,
        translation_conflict_status=409,
        translation_conflict_detail="Translation group already contains a matching language",
        slug_conflict_detail=f"Slug '{page_in.slug}' already exists; edit the frontmatter slug and try again",
    )


async def _persist_new_page(
    db: AsyncSession,
    page_in: schemas.PageCreate,
    *,
    translation_conflict_status: int,
    translation_conflict_detail: str,
    slug_conflict_detail: str,
) -> models.Page:
    page = models.Page(**page_in.model_dump())
    db.add(page)
    await series_service.clear_stale_slug_redirect(db, "page", page.slug)
    try:
        await page_revisions.snapshot_page_revision(db, page)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "translation_group" in str(exc.orig).lower():
            raise PageError(translation_conflict_detail, status_code=translation_conflict_status) from exc
        raise PageError(slug_conflict_detail, status_code=409) from exc
    await db.refresh(page)
    # A page write changes what the sitemap must list: the cached sitemap
    # derives from the published page set, so bust just the feed cache.
    clear_feeds_cache()
    return page


async def update_page(
    db: AsyncSession,
    page_id: int,
    page_in: schemas.PageUpdate,
) -> models.Page:
    page = await require_page(db, page_id)
    previous_language = page.language
    previous_slug = page.slug
    previous_published = page.published
    data = page_in.model_dump(exclude_unset=True)
    if "slug" in data and data["slug"] is not None and data["slug"] != page.slug:
        clash = await pages_repo.get_page_by_slug(db, data["slug"])
        if clash is not None:
            raise PageError("Slug already in use", status_code=409)
    final_language = data.get("language", page.language)
    final_group = data.get("translation_group_key", page.translation_group_key)
    old_group = page.translation_group_key
    if final_group:
        try:
            await page_translations.ensure_language_available(db, final_group, final_language, {page.id})
        except page_translations.TranslationError as exc:
            raise PageError(str(exc), status_code=exc.status_code) from exc
    if "slug" in data and data["slug"] is not None and data["slug"] != page.slug:
        # Slug-change redirect: the old page URL that was shared/
        # linked keeps pointing at this page after the rename.
        await series_service.record_slug_redirect(db, "page", page.slug, data["slug"])
    for field, value in data.items():
        setattr(page, field, value)
    if old_group and old_group != final_group:
        await page_translations.clear_singleton_groups(db, {old_group}, exclude_ids={page.id})
    try:
        if (
            page.published != previous_published
            or page.published
            or page.language != previous_language
            or page.slug != previous_slug
        ):
            await page_preview.revoke_preview_links_for_page(db, page.id)
        await page_revisions.snapshot_page_revision(db, page)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "translation_group" in str(exc.orig).lower():
            raise PageError(
                "Translation group already contains a matching language",
                status_code=422,
            ) from exc
        raise PageError("Slug already in use", status_code=409) from exc
    await db.refresh(page)
    clear_feeds_cache()
    return page


async def delete_page(db: AsyncSession, page_id: int) -> tuple[str, str]:
    page = await require_page(db, page_id)
    group_key = page.translation_group_key
    page_slug, page_title = page.slug, page.title
    await pages_repo.delete_page_rows(db, page)
    await page_translations.cleanup_group_after_delete(db, group_key, page_id)
    await db.commit()
    clear_feeds_cache()
    return page_slug, page_title


async def create_translation_draft(
    db: AsyncSession,
    page_id: int,
    language: str | None,
) -> models.Page:
    source = await pages_repo.get_page_by_id(db, page_id)
    if source is None:
        raise PageError("Source page not found", status_code=422)
    target_language = language or ("en" if source.language == "zh" else "zh")
    if target_language == source.language:
        raise PageError(
            "A translation must use a different content language than its source",
            status_code=422,
        )
    try:
        group_key = await page_translations.prepare_translation_for_new_page(db, source, target_language)
    except page_translations.TranslationError as exc:
        raise PageError(str(exc), status_code=exc.status_code) from exc
    try:
        slug = await page_translations.unique_page_translation_slug(db, source.slug, target_language)
        page = models.Page(
            title=source.title,
            slug=slug,
            language=target_language,
            translation_group_key=group_key,
            content=source.content,
            published=False,
        )
        db.add(page)
        await page_revisions.snapshot_page_revision(db, page)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise PageError(
            "Translation group already contains a matching language",
            status_code=422,
        ) from exc
    except Exception:
        await db.rollback()
        raise
    await db.refresh(page)
    clear_feeds_cache()
    return page
