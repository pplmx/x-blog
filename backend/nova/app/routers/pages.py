"""Static pages: admin-curated content served publicly at /pages/{slug}.

A self-hosted blog is expected to speak for itself — privacy policy, terms,
contact, changelog — but the only static page was a hardcoded ``/about``, so a
site owner needed a code change + redeploy for every such page. This router is
the CMS slice: an admin manager (list/create/update/delete + a ``published``
toggle + translation pairing) and a public read surface.

Public surface (no oracle): an unpublished or unknown slug answers the same
404, so the endpoints cannot enumerate drafts. The public list exposes only
identity (slug + title + language) so the footer can link published pages
without dumping their bodies, and the public detail returns the full markdown
body the frontend renders through the same pipeline as posts plus published
language translations only.
"""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.auth import User, get_current_admin
from app.cache import clear_feeds_cache
from app.conditional import conditional_json
from app.config import ContentLanguage
from app.database import get_db
from app.limiter import (
    RATE_LIMIT_PREVIEW_MINT,
    RATE_LIMIT_READ,
    RATE_LIMIT_WRITE,
    admin_preview_mint_rate_key,
    limiter,
)
from app.routers import upload as upload_module
from app.schemas import IdInt
from app.services import audit as audit_service
from app.services import markdown_export, markdown_import, page_preview, page_revisions, page_translations
from app.services import revision_diff as revision_diff_service
from app.services import series as series_service

router = APIRouter(prefix="/api/pages", tags=["pages"])
admin_router = APIRouter(prefix="/api/admin/pages", tags=["pages"])


def _admin_page_detail(
    page: models.Page,
    translations: list[dict[str, object]],
) -> schemas.AdminPageDetail:
    detail = schemas.AdminPageDetail.model_validate(page)
    detail.translations = [schemas.AdminPageTranslationItem.model_validate(item) for item in translations]
    detail.image_metadata = upload_module.image_metadata_for_content(page.content)
    return detail


async def _single_page_translations(db: AsyncSession, page: models.Page) -> list[dict[str, object]]:
    return await page_translations.admin_page_translations(db, page)


async def _read_page_import(file: UploadFile) -> str:
    raw = await file.read(markdown_import.MAX_IMPORT_BYTES + 1)
    if len(raw) > markdown_import.MAX_IMPORT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Markdown file is too large (max {markdown_import.MAX_IMPORT_BYTES} bytes)",
        )
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="Markdown file must be UTF-8") from exc


def _page_import_error_detail(error: markdown_import.ImportValidationError) -> str:
    return "; ".join(f"{field}: {message}" for field, message in error.errors)


async def _parse_and_resolve_page_import(
    file: UploadFile,
    db: AsyncSession,
) -> tuple[markdown_import.ParsedPageImport, markdown_import.ResolvedPageImport]:
    parsed = markdown_import.parse_page_markdown_import(await _read_page_import(file))
    resolved = await markdown_import.resolve_page_import(db, parsed)
    return parsed, resolved


def _validate_import_page(
    parsed: markdown_import.ParsedPageImport,
    resolved: markdown_import.ResolvedPageImport,
) -> schemas.PageCreate:
    try:
        return schemas.PageCreate(
            title=parsed.title,
            slug=parsed.slug,
            language=cast(ContentLanguage, parsed.language),
            content=parsed.content,
            published=False,
            translation_group_key=resolved.translation_group_key,
        )
    except ValidationError as exc:
        detail = "; ".join(
            f"{'.'.join(str(part) for part in err['loc']) or 'frontmatter'}: {err['msg']}" for err in exc.errors()
        )
        raise HTTPException(status_code=422, detail=detail) from exc


@router.get("", response_model=list[schemas.PageLink])
async def list_pages(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    language: Annotated[ContentLanguage | None, Query(description="narrow to one content language")] = None,
):
    """Published pages, identity only — the footer/discovery link list.

    Optional ``language`` narrows the list to one content language so a
    localized footer never repeats translation variants; it is still
    published-only either way.
    """
    stmt = select(models.Page).where(models.Page.published.is_(True))
    if language:
        stmt = stmt.where(models.Page.language == language)
    result = await db.execute(stmt.order_by(models.Page.title.asc()))
    pages = result.scalars().all()
    return conditional_json(
        [schemas.PageLink.model_validate(p).model_dump(mode="json") for p in pages],
        request,
    )


@router.get("/{slug}", response_model=schemas.PagePublic)
async def get_page(request: Request, slug: str, db: Annotated[AsyncSession, Depends(get_db)]):
    """A published page's full body. Unpublished and unknown slugs both 404
    (no-oracle): a draft is indistinguishable from a never-published page."""
    result = await db.execute(select(models.Page).where(models.Page.slug == slug, models.Page.published.is_(True)))
    page = result.scalar_one_or_none()
    if not page:
        # Slug-change redirect: a re-slugged page's old URL points at the
        # canonical target, but only while that target is publicly readable —
        # a hidden/draft target must not leak its slug through the redirect
        # header (same no-oracle 404 as an unknown slug).
        redirect_target = await series_service.resolve_slug_redirect(db, "page", slug)
        if redirect_target:
            visible_target = (
                await db.execute(
                    select(models.Page).where(
                        models.Page.slug == redirect_target,
                        models.Page.published.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if visible_target:
                raise HTTPException(
                    status_code=404,
                    detail="Page not found",
                    headers={"X-Redirect-To": f"/pages/{redirect_target}"},
                )
        raise HTTPException(status_code=404, detail="Page not found")
    detail = schemas.PagePublic.model_validate(page)
    detail.image_metadata = upload_module.image_metadata_for_content(page.content)
    detail.translations = [
        schemas.PublicTranslationLink.model_validate(translation)
        for translation in await page_translations.public_page_translations(db, page)
    ]
    return conditional_json(detail.model_dump(mode="json"), request)


@admin_router.get("", response_model=list[schemas.AdminPageDetail])
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_list_pages(
    request: Request,  # noqa: ARG001
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    language: Annotated[ContentLanguage | None, Query(description="narrow to one content language")] = None,
):
    """Every page (drafts included) with its body, newest-touched first — the
    manager list. Unlike the public list this includes content so the inline
    editor can start from what is saved (pages are few and admin-only)."""
    stmt = select(models.Page).order_by(models.Page.updated_at.desc(), models.Page.id.desc())
    if language:
        stmt = stmt.where(models.Page.language == language)
    result = await db.execute(stmt)
    pages = result.scalars().all()
    grouped = await page_translations.admin_translations_by_group(
        db, [p.translation_group_key for p in pages if p.translation_group_key]
    )
    return [
        _admin_page_detail(
            page,
            [item for item in grouped.get(page.translation_group_key or "", []) if item["id"] != page.id],
        )
        for page in pages
    ]


@admin_router.post("", response_model=schemas.AdminPageDetail, status_code=status.HTTP_201_CREATED)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_page(
    request: Request,  # noqa: ARG001
    page_in: schemas.PageCreate,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    result = await db.execute(select(models.Page).where(models.Page.slug == page_in.slug))
    existing = result.scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="Slug already in use")
    if page_in.translation_group_key:
        try:
            await page_translations.ensure_language_available(db, page_in.translation_group_key, page_in.language)
        except page_translations.TranslationError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    page = models.Page(**page_in.model_dump())
    db.add(page)
    await series_service.clear_stale_slug_redirect(db, "page", page.slug)
    try:
        await page_revisions.snapshot_page_revision(db, page)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "translation_group" in str(exc.orig).lower():
            raise HTTPException(
                status_code=422, detail="Translation group already contains a matching language"
            ) from exc
        raise HTTPException(status_code=409, detail="Slug already in use") from exc
    await db.refresh(page)
    translations = await _single_page_translations(db, page)
    # A page write changes what the sitemap must list: the cached
    # sitemap derives from the published page set, so bust just the feed cache.
    clear_feeds_cache()
    return _admin_page_detail(page, translations)


@admin_router.post("/import/preview", response_model=schemas.PageImportPreview)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_preview_page_import(
    request: Request,  # noqa: ARG001
    file: Annotated[UploadFile, File()],
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
):
    """Validate a page Markdown file and show the draft it would create."""
    try:
        parsed, resolved = await _parse_and_resolve_page_import(file, db)
    except markdown_import.ImportValidationError as exc:
        raise HTTPException(status_code=422, detail=_page_import_error_detail(exc)) from exc
    except markdown_import.ImportConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"{exc}; edit the frontmatter slug and try again",
        ) from exc
    except markdown_import.ImportGroupConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _validate_import_page(parsed, resolved)
    return schemas.PageImportPreview(
        title=parsed.title,
        slug=parsed.slug,
        content=parsed.content,
        language=cast(ContentLanguage, parsed.language),
        translation_group=resolved.translation_group_key,
        joins_existing_translation_group=resolved.joins_existing_translation_group,
    )


@admin_router.post(
    "/import",
    response_model=schemas.AdminPageIdResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_import_page_markdown(
    request: Request,  # noqa: ARG001
    file: Annotated[UploadFile, File()],
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
):
    """Create a draft page from a validated Markdown file; never publishes."""
    try:
        parsed, resolved = await _parse_and_resolve_page_import(file, db)
    except markdown_import.ImportValidationError as exc:
        raise HTTPException(status_code=422, detail=_page_import_error_detail(exc)) from exc
    except markdown_import.ImportConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"{exc}; edit the frontmatter slug and try again",
        ) from exc
    except markdown_import.ImportGroupConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    page_data = _validate_import_page(parsed, resolved)
    page = models.Page(**page_data.model_dump())
    db.add(page)
    await series_service.clear_stale_slug_redirect(db, "page", page.slug)
    try:
        await page_revisions.snapshot_page_revision(db, page)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "translation_group" in str(exc.orig).lower():
            raise HTTPException(
                status_code=409,
                detail="Translation group already contains a matching language",
            ) from exc
        raise HTTPException(
            status_code=409,
            detail=f"Slug '{parsed.slug}' already exists; edit the frontmatter slug and try again",
        ) from exc
    await db.refresh(page)
    clear_feeds_cache()
    return {"id": page.id, "language": page.language}


@admin_router.get("/{page_id}/export")
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_export_page_markdown(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
):
    """Download one static page as frontmatter + Markdown."""
    page = (await db.execute(select(models.Page).where(models.Page.id == page_id))).scalar_one_or_none()
    if not page:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")
    filename = markdown_export.page_markdown_filename(page)
    include_group = await page_translations.has_group_peer(db, page)
    return Response(
        content=markdown_export.render_page_markdown(page, include_translation_group=include_group),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@admin_router.patch("/{page_id}", response_model=schemas.AdminPageDetail)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_update_page(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    page_in: schemas.PageUpdate,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    result = await db.execute(select(models.Page).where(models.Page.id == page_id))
    page = result.scalar_one_or_none()
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    previous_language = page.language
    previous_slug = page.slug
    data = page_in.model_dump(exclude_unset=True)
    if "slug" in data and data["slug"] is not None and data["slug"] != page.slug:
        clash_result = await db.execute(select(models.Page).where(models.Page.slug == data["slug"]))
        clash = clash_result.scalar_one_or_none()
        if clash:
            raise HTTPException(status_code=409, detail="Slug already in use")
    final_language = data.get("language", page.language)
    final_group = data.get("translation_group_key", page.translation_group_key)
    old_group = page.translation_group_key
    if final_group:
        try:
            await page_translations.ensure_language_available(db, final_group, final_language, {page.id})
        except page_translations.TranslationError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    if "slug" in data and data["slug"] is not None and data["slug"] != page.slug:
        # Slug-change redirect: the old page URL that was shared/
        # linked keeps pointing at this page after the rename.
        await series_service.record_slug_redirect(db, "page", page.slug, data["slug"])
    for field, value in data.items():
        setattr(page, field, value)
    if old_group and old_group != final_group:
        await page_translations.clear_singleton_groups(db, {old_group}, exclude_ids={page.id})
    try:
        if page.published or page.language != previous_language or page.slug != previous_slug:
            await page_preview.revoke_preview_links_for_page(db, page.id)
        await page_revisions.snapshot_page_revision(db, page)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "translation_group" in str(exc.orig).lower():
            raise HTTPException(
                status_code=422, detail="Translation group already contains a matching language"
            ) from exc
        raise HTTPException(status_code=409, detail="Slug already in use") from exc
    await db.refresh(page)
    translations = await _single_page_translations(db, page)
    # A page write changes what the sitemap must list: the cached
    # sitemap derives from the published page set, so bust just the feed cache.
    clear_feeds_cache()
    return _admin_page_detail(page, translations)


@admin_router.delete("/{page_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_page(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    result = await db.execute(select(models.Page).where(models.Page.id == page_id))
    page = result.scalar_one_or_none()
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    group_key = page.translation_group_key
    page_slug, page_title = page.slug, page.title
    await db.execute(delete(models.PageRevision).where(models.PageRevision.page_id == page_id))
    await db.execute(delete(models.PagePreviewLink).where(models.PagePreviewLink.page_id == page_id))
    await db.delete(page)
    await page_translations.cleanup_group_after_delete(db, group_key, page.id)
    await db.commit()
    # A page delete removes a sitemap URL — bust the feed cache.
    clear_feeds_cache()
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PAGE_DELETE,
        f"page {page_slug} — {page_title} (#{page_id})",
        {"page_id": page_id, "slug": page_slug},
    )


@admin_router.get("/{page_id}/revisions", response_model=list[schemas.PageRevisionSummary])
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_list_page_revisions(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
):
    page = await db.get(models.Page, page_id)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    return await page_revisions.get_page_revisions(db, page_id)


@admin_router.get("/{page_id}/revisions/{revision_id}", response_model=schemas.PageRevisionDetail)
async def admin_get_page_revision(
    page_id: IdInt,
    revision_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
):
    revision = await page_revisions.get_page_revision(db, page_id, revision_id)
    if not revision:
        raise HTTPException(status_code=404, detail="Revision not found")
    return revision


@admin_router.get("/{page_id}/revisions/{revision_id}/diff", response_model=schemas.PageRevisionDiff)
async def admin_diff_page_revision(
    page_id: IdInt,
    revision_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    against_revision_id: Annotated[IdInt | None, Query()] = None,
):
    """Diff a saved page revision forward to the live page (or another revision)."""
    page = await db.get(models.Page, page_id)
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    revision = await page_revisions.get_page_revision(db, page_id, revision_id)
    if not revision:
        raise HTTPException(status_code=404, detail="Revision not found")
    if against_revision_id is not None:
        target = await page_revisions.get_page_revision(db, page_id, against_revision_id)
        if not target:
            raise HTTPException(status_code=404, detail="Revision not found")
        new_content = target.content
    else:
        new_content = page.content
    result = revision_diff_service.diff_content(revision.content, new_content)
    return schemas.PageRevisionDiff(
        revision_id=revision_id,
        against_revision_id=against_revision_id,
        added=result["added"],
        removed=result["removed"],
        truncated=result["truncated"],
        lines=[schemas.PageRevisionDiffLine(**line) for line in result["lines"]],
    )


@admin_router.post(
    "/{page_id}/revisions/{revision_id}/restore",
    response_model=schemas.AdminPageDetail,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_restore_page_revision(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    revision_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
):
    try:
        page = await page_revisions.restore_page_revision(db, page_id, revision_id)
    except page_translations.TranslationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        message = str(exc)
        code = 404 if "not found" in message else 409 if "Slug" in message else 400
        raise HTTPException(status_code=code, detail=message) from exc
    translations = await _single_page_translations(db, page)
    clear_feeds_cache()
    return _admin_page_detail(page, translations)


@admin_router.post("/{page_id}/preview-link", response_model=schemas.PagePreviewLinkResponse)
@limiter.limit(
    f"{RATE_LIMIT_PREVIEW_MINT}/minute",
    key_func=admin_preview_mint_rate_key,
)
async def admin_create_page_preview_link(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_admin)],
):
    """Mint a read-only preview link for a draft static page."""
    page = await db.get(models.Page, page_id)
    if not page:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")
    try:
        link, token, expires_at = await page_preview.create_preview_link(db, page, current_user)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PREVIEW_LINK_MINT,
        f"page {page.slug} preview link #{link.id}",
        {
            "page_id": page.id,
            "page_slug": page.slug,
            "link_id": link.id,
            "expires_at": expires_at.isoformat(),
        },
    )
    return {
        "id": link.id,
        "token": token,
        "path": f"/preview/pages/{token}",
        "expires_at": expires_at,
    }


@admin_router.get("/{page_id}/preview-links", response_model=schemas.PagePreviewLinkListResponse)
async def admin_list_page_preview_links(
    page_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
):
    """List active preview links for one page (newest first)."""
    page = await db.get(models.Page, page_id)
    if not page:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")
    links = await page_preview.list_active_preview_links(db, page)
    return {
        "items": [
            schemas.PagePreviewLinkSummary(
                id=link.id,
                created_at=link.created_at,
                expires_at=link.expires_at,
            )
            for link in links
        ]
    }


@admin_router.delete(
    "/{page_id}/preview-links/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_revoke_page_preview_link(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    link_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_admin)],
):
    """Revoke one preview link; links of another page are uniformly 404."""
    page = await db.get(models.Page, page_id)
    if not page:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")
    revoked = await page_preview.revoke_preview_link(db, page.id, link_id)
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preview link not found")
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PREVIEW_LINK_REVOKE,
        f"page {page.slug} preview link #{link_id}",
        {"page_id": page.id, "page_slug": page.slug, "link_id": link_id},
    )


@admin_router.delete(
    "/{page_id}/preview-links",
    response_model=schemas.PagePreviewLinkRevokeAllResponse,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_revoke_all_page_preview_links(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_admin)],
):
    """Revoke every outstanding preview link for one page."""
    page = await db.get(models.Page, page_id)
    if not page:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")
    revoked = await page_preview.revoke_all_preview_links(db, page.id)
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PREVIEW_LINK_REVOKE_ALL,
        f"page {page.slug} preview links ({revoked} revoked)",
        {"page_id": page.id, "page_slug": page.slug, "revoked": revoked},
    )
    return {"revoked": revoked}


@admin_router.post(
    "/{page_id}/translations/new",
    response_model=schemas.AdminPageIdResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_page_translation_draft(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    body: schemas.CreatePageTranslationDraftRequest,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a draft in the source page's translation group."""
    source = await db.get(models.Page, page_id)
    if not source:
        raise HTTPException(status_code=422, detail="Source page not found")
    target_language = body.language or ("en" if source.language == "zh" else "zh")
    if target_language == source.language:
        raise HTTPException(
            status_code=422,
            detail="A translation must use a different content language than its source",
        )
    try:
        group_key = await page_translations.prepare_translation_for_new_page(db, source, target_language)
    except page_translations.TranslationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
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
        raise HTTPException(status_code=422, detail="Translation group already contains a matching language") from exc
    except Exception:
        await db.rollback()
        raise
    await db.refresh(page)
    clear_feeds_cache()
    return {"id": page.id, "language": page.language}


@admin_router.post("/{page_id}/translations", response_model=schemas.AdminPageTranslationsResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_link_page_translation(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    body: schemas.PageTranslationLinkRequest,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        source, group_key = await page_translations.link_page_translation_by_reference(
            db,
            page_id,
            target_page_id=body.target_page_id,
            target_slug=body.target_slug,
        )
    except page_translations.TranslationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    clear_feeds_cache()
    return {
        "translation_group_key": group_key,
        "translations": await page_translations.admin_page_translations(db, source),
    }


@admin_router.delete("/{page_id}/translations", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_unlink_page_translation(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        await page_translations.unlink_page_translation(db, page_id)
    except page_translations.TranslationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    clear_feeds_cache()
