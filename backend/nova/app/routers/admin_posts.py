"""Domain routes for the admin_posts module."""

from __future__ import annotations

import logging
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.auth import get_current_admin
from app.core.config import ContentLanguage, settings
from app.core.database import get_db
from app.core.exceptions import value_error_status
from app.infra.limiter import (
    RATE_LIMIT_AI,
    RATE_LIMIT_EXPORT,
    RATE_LIMIT_PREVIEW_MINT,
    RATE_LIMIT_WRITE,
    admin_preview_mint_rate_key,
)
from app.media.image_metadata import image_metadata_for_content
from app.routers._markdown_upload import read_markdown_upload
from app.routers._routing import admin_limit
from app.routers.admin_schemas import (
    AdminCalendarResponse,
    AdminPostDetail,
    AdminPostIdResponse,
    AdminPostListResponse,
    AdminPostTranslationsResponse,
    AIReviewResponse,
    AISummaryResponse,
    CreateTranslationDraftRequest,
    PostTranslationLinkRequest,
    TranslationHealthResponse,
)
from app.schemas import (
    IdInt,
    NonNulStr,
    Post,
    PostCreate,
    PostImportPreview,
    PostPreviewLinkListResponse,
    PostPreviewLinkResponse,
    PostPreviewLinkRevokeAllResponse,
    PostPreviewLinkSummary,
    PostRevisionDetail,
    PostRevisionDiff,
    PostRevisionSummary,
    PostUpdate,
)
from app.services import admin as admin_service
from app.services import ai_translation as ai_translation_service
from app.services import audit as audit_service
from app.services import markdown_export, markdown_import
from app.services import post_preview as post_preview_service
from app.services import posts as posts_service
from app.services import revision_diff as revision_diff_service
from app.services import translations as translations_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["admin"])


@router.get("/posts", response_model=AdminPostListResponse)
async def admin_list_posts(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    skip: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    q: Annotated[NonNulStr | None, Query(description="Search by title")] = None,
    status: Annotated[
        Literal["published", "draft", "scheduled"] | None,
        Query(description="published | draft | scheduled"),
    ] = None,
):
    return await admin_service.list_posts(db, skip, limit, q, status)


@router.get("/calendar", response_model=AdminCalendarResponse)
async def admin_calendar(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    month: Annotated[str, Query(pattern=r"^\d{4}-\d{2}$", description="Month to view, YYYY-MM")],
):
    """Month-bucketed posts for the editorial calendar.

    All calendar logic lives in admin_service.calendar_posts (classify + grid
    slicing + draft boundary handling); this route is the thin HTTP shell.
    """
    try:
        return await admin_service.calendar_posts(db, month)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e


@router.get("/translations/health", response_model=TranslationHealthResponse)
async def admin_translation_health(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Bilingual completeness, status mismatch, and drift report for admins.

    All report logic lives in translations.translation_health; this route is the
    authenticated HTTP shell. Unpublished posts appear only here, never on a
    public endpoint.
    """
    return await translations_service.translation_health(db)


@router.get("/posts/{post_id}", response_model=AdminPostDetail)
async def admin_get_post(
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    post = await admin_service.get_admin_post(db, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    translations = await translations_service.admin_translations(db, post)
    return {
        "id": post.id,
        "title": post.title,
        "slug": post.slug,
        "language": post.language,
        "ai_assisted": bool(post.ai_assisted or False),
        "content": post.content,
        "excerpt": post.excerpt,
        "published": bool(post.published or False),
        # Coalesce raw-import NULLs parity: a pinned/views
        # NULL row is a real edge on import; the editor must see false/0 like
        # the public page, not null.
        "pinned": bool(post.pinned or False),
        "comments_enabled": post.comments_enabled,
        "publish_at": post.publish_at.isoformat() if post.publish_at else None,
        "cover_image": post.cover_image,
        "category_id": post.category_id,
        "series_id": post.series_id,
        "series_order": post.series_order,
        "series_title": post.series.title if post.series else None,
        "series_slug": post.series.slug if post.series else None,
        # Author attribution: the editor loads the current
        # author of a post from the admin detail so it can pre-select the
        # author picker (admin-only surface, so no no-oracle concern).
        "author_id": post.author_id,
        "tag_ids": [t.id for t in post.tags],
        "created_at": post.created_at.isoformat() if post.created_at else None,
        "updated_at": post.updated_at.isoformat() if post.updated_at else None,
        "translation_group_key": post.translation_group_key,
        "translations": translations,
        "image_metadata": image_metadata_for_content(post.content),
    }


def _import_error_detail(error: markdown_import.ImportValidationError | str) -> str:
    if isinstance(error, str):
        return error
    return "; ".join(f"{field}: {message}" for field, message in error.errors)


async def _parse_and_resolve_import(
    file: UploadFile,
    db: AsyncSession,
) -> tuple[markdown_import.ParsedImport, markdown_import.ResolvedImport]:
    text = await read_markdown_upload(file)
    parsed = markdown_import.parse_markdown_import(text)
    resolved = await markdown_import.resolve_import(db, parsed)
    return parsed, resolved


def _validate_import_post(
    parsed: markdown_import.ParsedImport,
    resolved: markdown_import.ResolvedImport,
) -> PostCreate:
    """Validate the draft through PostCreate so preview and import agree.

    The parser checks the frontmatter contract, but PostCreate owns the final
    schema rules (NonNulStr, slug pattern, tag length caps).
    Converting any ValidationError to a 422 field message keeps preview and
    import on identical validation instead of letting POST /import 500.
    """
    try:
        return PostCreate(
            title=parsed.title,
            slug=parsed.slug,
            language=cast(ContentLanguage, parsed.language),
            content=parsed.content,
            published=False,
            category_id=resolved.category_id,
            series_id=resolved.series_id,
            tags=resolved.tags,
        )
    except ValidationError as exc:
        detail = "; ".join(
            f"{'.'.join(str(part) for part in err['loc']) or 'frontmatter'}: {err['msg']}" for err in exc.errors()
        )
        raise HTTPException(status_code=422, detail=detail) from exc


@router.post("/posts/import/preview", response_model=PostImportPreview)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_preview_post_import(
    request: Request,  # noqa: ARG001
    file: Annotated[UploadFile, File()],
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Validate a Markdown file and show the draft it would create."""
    try:
        parsed, resolved = await _parse_and_resolve_import(file, db)
    except markdown_import.ImportValidationError as exc:
        raise HTTPException(status_code=422, detail=_import_error_detail(exc)) from exc
    except markdown_import.ImportConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"{exc}; edit the frontmatter slug and try again",
        ) from exc
    except markdown_import.ImportGroupConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _validate_import_post(parsed, resolved)
    return PostImportPreview(
        title=parsed.title,
        slug=parsed.slug,
        content=parsed.content,
        category=parsed.category,
        tags=parsed.tags,
        series=parsed.series,
        language=cast(ContentLanguage, parsed.language),
        translation_group=resolved.translation_group_key,
        joins_existing_translation_group=resolved.joins_existing_translation_group,
    )


@router.post(
    "/posts/import",
    response_model=AdminPostIdResponse,
    status_code=status.HTTP_201_CREATED,
)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_import_post_markdown(
    request: Request,  # noqa: ARG001
    file: Annotated[UploadFile, File()],
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Create a draft from a validated Markdown file; never publishes."""
    try:
        parsed, resolved = await _parse_and_resolve_import(file, db)
    except markdown_import.ImportValidationError as exc:
        raise HTTPException(status_code=422, detail=_import_error_detail(exc)) from exc
    except markdown_import.ImportConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"{exc}; edit the frontmatter slug and try again",
        ) from exc
    except markdown_import.ImportGroupConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    post_data = _validate_import_post(parsed, resolved)
    try:
        post = await posts_service.create_post(
            db,
            post_data,
            author_id=_current_user.id,
            translation_group_key=resolved.translation_group_key,
        )
    except ValueError as exc:
        # A concurrent create can win the slug or group/language race after
        # the pre-check.
        if "Translation group" in str(exc):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if "already exists" in str(exc):
            raise HTTPException(
                status_code=409,
                detail=f"{exc}; edit the frontmatter slug and try again",
            ) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"id": post.id, "language": post.language}


@router.get(
    "/posts/{post_id}/export",
    response_class=Response,
    responses={200: {"content": {"text/markdown": {"schema": {"type": "string"}}}}},
)
@admin_limit(f"{RATE_LIMIT_EXPORT}/minute")
async def admin_export_post_markdown(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Download one post as portable frontmatter + Markdown."""
    post = await posts_service.get_post(db, post_id)
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")

    filename = markdown_export.post_markdown_filename(post)
    include_group = await translations_service.has_group_peer(db, post)
    return Response(
        content=markdown_export.render_post_markdown(post, include_translation_group=include_group),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/posts/{post_id}/preview-link", response_model=PostPreviewLinkResponse)
@admin_limit(
    f"{RATE_LIMIT_PREVIEW_MINT}/minute",
    key_func=admin_preview_mint_rate_key,
)
async def admin_create_post_preview_link(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Mint a read-only preview link for a draft or scheduled post."""
    post = await admin_service.get_admin_post(db, post_id, eager_series=False)
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    try:
        link, token, expires_at = await post_preview_service.create_preview_link(db, post, current_user)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PREVIEW_LINK_MINT,
        f"post {post.slug} preview link #{link.id}",
        {
            "post_id": post.id,
            "post_slug": post.slug,
            "link_id": link.id,
            "expires_at": expires_at.isoformat(),
        },
    )
    return {
        "id": link.id,
        "token": token,
        "path": f"/preview/{token}",
        "expires_at": expires_at,
    }


@router.get("/posts/{post_id}/preview-links", response_model=PostPreviewLinkListResponse)
async def admin_list_post_preview_links(
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """List active preview links for one post (newest first)."""
    post = await admin_service.get_admin_post(db, post_id, eager_series=False)
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    links = await post_preview_service.list_active_preview_links(db, post)
    return {
        "items": [
            PostPreviewLinkSummary(
                id=link.id,
                created_at=link.created_at,
                expires_at=link.expires_at,
            )
            for link in links
        ]
    }


@router.delete(
    "/posts/{post_id}/preview-links/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_revoke_post_preview_link(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    link_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Revoke one preview link; links of another post are uniformly 404."""
    post = await admin_service.get_admin_post(db, post_id, eager_series=False)
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    revoked = await post_preview_service.revoke_preview_link(db, post.id, link_id)
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preview link not found")
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PREVIEW_LINK_REVOKE,
        f"post {post.slug} preview link #{link_id}",
        {"post_id": post.id, "post_slug": post.slug, "link_id": link_id},
    )


@router.delete(
    "/posts/{post_id}/preview-links",
    response_model=PostPreviewLinkRevokeAllResponse,
)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_revoke_all_post_preview_links(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Revoke every outstanding preview link for one post."""
    post = await admin_service.get_admin_post(db, post_id, eager_series=False)
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    revoked = await post_preview_service.revoke_all_preview_links(db, post.id)
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PREVIEW_LINK_REVOKE_ALL,
        f"post {post.slug} preview links ({revoked} revoked)",
        {"post_id": post.id, "post_slug": post.slug, "revoked": revoked},
    )
    return {"revoked": revoked}


@router.post("/posts", response_model=AdminPostIdResponse, status_code=status.HTTP_201_CREATED)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_post(
    request: Request,  # noqa: ARG001
    post_data: PostCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        # Author attribution: default to the writing admin;
        # an editor may explicitly attribute the post to another admin.
        post = await admin_service.create_post(db, post_data, author_id=post_data.author_id or _current_user.id)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e
    return {"id": post.id, "language": post.language}


@router.post("/posts/{post_id}/clone", response_model=AdminPostIdResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_clone_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Duplicate a post into a fresh draft: same content +
    taxonomy + attribution, a new unique slug, and every publication-
    metadata field cleared (unpublished, unscheduled, unpinned, zeroed
    views/likes) — so an editor can seed a sibling post from a template
    without the copy-paste dance and without leaking a live post."""
    # Eager-load the source's relationships: clone_post copies source.tags
    # (and reads category/series), and a bare select leaves them as lazy
    # attrs that fire an async lazy-load -> MissingGreenlet 500.
    source = await admin_service.get_admin_post(db, post_id)
    if not source:
        raise HTTPException(status_code=404, detail="Post not found")
    try:
        post = await admin_service.clone_post(db, source)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e
    return {"id": post.id, "language": post.language}


@router.put("/posts/{post_id}", response_model=AdminPostIdResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_update_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    post_data: PostUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.update_post(db, post_id, post_data.model_dump(exclude_unset=True), logger)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e


@router.post(
    "/posts/{post_id}/translations/new",
    response_model=AdminPostIdResponse,
    status_code=status.HTTP_201_CREATED,
)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_translation_draft(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    body: CreateTranslationDraftRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Create a draft in the source post's translation group."""
    source = await posts_service.get_post(db, post_id)
    if not source:
        raise HTTPException(status_code=422, detail="Source post not found")
    target_language = body.language or ("en" if source.language == "zh" else "zh")
    if target_language == source.language:
        raise HTTPException(
            status_code=422,
            detail="A translation must use a different content language than its source",
        )
    slug = await translations_service.unique_translation_slug(db, source.slug, target_language)
    payload = PostCreate(
        title=source.title,
        slug=slug,
        language=target_language,
        content=source.content,
        excerpt=source.excerpt or None,
        published=False,
        pinned=False,
        publish_at=None,
        category_id=source.category_id,
        series_id=source.series_id,
        series_order=source.series_order,
        cover_image=source.cover_image or None,
        tags=[tag.name for tag in source.tags],
        translation_of_id=source.id,
    )
    try:
        post = await admin_service.create_post(db, payload, author_id=source.author_id or _current_user.id)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e
    return {"id": post.id, "language": post.language}


@router.post("/posts/{post_id}/ai-summary", response_model=AISummaryResponse)
@admin_limit(f"{RATE_LIMIT_AI}/minute")
async def admin_generate_ai_summary(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Suggest an excerpt through the configured remote API without modifying the post."""
    if not settings.ai_summary_enabled:
        raise HTTPException(status_code=404, detail="AI summary is disabled")
    post = await posts_service.get_post(db, post_id)
    if not post:
        raise HTTPException(status_code=422, detail="Source post not found")
    try:
        excerpt = await ai_translation_service.generate_summary_draft(post)
    except ai_translation_service.AITranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_AI_SUMMARY_GENERATE,
        f"post {post.slug} (#{post.id})",
        {
            "post_id": post.id,
            "language": post.language,
            "model": settings.ai_translation_model.strip(),
        },
    )
    return {"excerpt": excerpt}


@router.post("/posts/{post_id}/ai-review", response_model=AIReviewResponse)
@admin_limit(f"{RATE_LIMIT_AI}/minute")
async def admin_generate_ai_review(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Return editorial suggestions from the configured remote API without modifying the post."""
    if not settings.ai_review_enabled:
        raise HTTPException(status_code=404, detail="AI review is disabled")
    post = await posts_service.get_post(db, post_id)
    if not post:
        raise HTTPException(status_code=422, detail="Source post not found")
    try:
        review = await ai_translation_service.generate_review_draft(post)
    except ai_translation_service.AITranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_AI_REVIEW_GENERATE,
        f"post {post.slug} (#{post.id})",
        {
            "post_id": post.id,
            "language": post.language,
            "model": settings.ai_translation_model.strip(),
            "suggestion_count": len(review.suggestions),
        },
    )
    return {
        "summary": review.summary,
        "suggestions": [
            {
                "category": item.category,
                "priority": item.priority,
                "issue": item.issue,
                "suggestion": item.suggestion,
            }
            for item in review.suggestions
        ],
    }


@router.post(
    "/posts/{post_id}/translations/ai-draft",
    response_model=AdminPostIdResponse,
    status_code=status.HTTP_201_CREATED,
)
@admin_limit(f"{RATE_LIMIT_AI}/minute")
async def admin_create_ai_translation_draft(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    body: CreateTranslationDraftRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Create an unpublished AI-translated draft through the configured remote API.

    Human review is required: the endpoint never publishes, sends only the
    source post title/excerpt/content, and creates a normal draft in the
    source post's translation group. Provider credentials stay server-side.
    """
    if not settings.ai_translation_enabled:
        raise HTTPException(status_code=404, detail="AI translation is disabled")
    source = await posts_service.get_post(db, post_id)
    if not source:
        raise HTTPException(status_code=422, detail="Source post not found")
    target_language = body.language or ("en" if source.language == "zh" else "zh")
    if target_language == source.language:
        raise HTTPException(
            status_code=422,
            detail="A translation must use a different content language than its source",
        )
    try:
        draft = await ai_translation_service.generate_translation_draft(source, target_language)
    except ai_translation_service.AITranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail) from e
    slug = await translations_service.unique_translation_slug(db, source.slug, target_language)
    payload = PostCreate(
        title=draft.title,
        slug=slug,
        language=target_language,
        content=draft.content,
        excerpt=draft.excerpt,
        published=False,
        pinned=False,
        publish_at=None,
        category_id=source.category_id,
        series_id=source.series_id,
        series_order=source.series_order,
        cover_image=source.cover_image or None,
        tags=[tag.name for tag in source.tags],
        translation_of_id=source.id,
    )
    try:
        post = await admin_service.create_post(
            db, payload, author_id=source.author_id or current_user.id, ai_assisted=True
        )
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_AI_TRANSLATION_GENERATE,
        f"post {post.slug} (#{post.id}) from post {source.slug} (#{source.id})",
        {
            "source_post_id": source.id,
            "draft_post_id": post.id,
            "target_language": target_language,
            "model": settings.ai_translation_model.strip(),
        },
    )
    return {"id": post.id, "language": post.language}


@router.post("/posts/{post_id}/translations", response_model=AdminPostTranslationsResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_link_post_translation(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    body: PostTranslationLinkRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        source, group_key = await translations_service.link_translation_by_reference(
            db,
            post_id,
            target_post_id=body.target_post_id,
            target_slug=body.target_slug,
        )
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    return {
        "translation_group_key": group_key,
        "translations": await translations_service.admin_translations(db, source),
    }


@router.delete("/posts/{post_id}/translations", status_code=status.HTTP_204_NO_CONTENT)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_unlink_post_translation(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        await translations_service.unlink_post_translation(db, post_id)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e


@router.delete("/posts/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    # admin_service.delete_post purges the child tables (bookmarks/history/
    # subscriptions/daily views) along with the post and its cascaded comments
    # and revisions — keep the admin route on the same code path.
    post = await admin_service.get_admin_post(db, post_id, eager_series=False)
    post_slug = post.slug if post is not None else None
    post_title = post.title if post is not None else None
    try:
        success = await admin_service.delete_post(db, post_id)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e
    if not success:
        raise HTTPException(status_code=404, detail="Post not found")
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_POST_DELETE,
        f"post {post_slug or '#'} — {post_title or ''} (#{post_id})",
        {"post_id": post_id, "slug": post_slug},
    )


@router.get("/posts/{post_id}/revisions", response_model=list[PostRevisionSummary])
async def admin_list_post_revisions(
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    post = await admin_service.get_admin_post(db, post_id, eager_series=False)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return await admin_service.get_post_revisions(db, post_id)


@router.get("/posts/{post_id}/revisions/{revision_id}", response_model=PostRevisionDetail)
async def admin_get_post_revision(
    post_id: IdInt,
    revision_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    revision = await admin_service.get_post_revision(db, post_id, revision_id)
    if not revision:
        raise HTTPException(status_code=404, detail="Revision not found")
    return revision


@router.get("/posts/{post_id}/revisions/{revision_id}/diff", response_model=PostRevisionDiff)
async def admin_diff_post_revision(
    post_id: IdInt,
    revision_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    against_revision_id: Annotated[IdInt | None, Query()] = None,
):
    """Diff a saved revision forward to the live post (or another revision)."""
    post = await admin_service.get_admin_post(db, post_id, eager_series=False)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    revision = await admin_service.get_post_revision(db, post_id, revision_id)
    if not revision:
        raise HTTPException(status_code=404, detail="Revision not found")

    if against_revision_id is not None:
        target = await admin_service.get_post_revision(db, post_id, against_revision_id)
        if not target:
            raise HTTPException(status_code=404, detail="Revision not found")
        new_content = target.content
    else:
        new_content = post.content

    result = revision_diff_service.diff_content(revision.content, new_content)
    return PostRevisionDiff(
        revision_id=revision_id,
        against_revision_id=against_revision_id,
        added=result["added"],
        removed=result["removed"],
        truncated=result["truncated"],
        lines=result["lines"],
    )


@router.post("/posts/{post_id}/revisions/{revision_id}/restore", response_model=Post)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_restore_post_revision(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    revision_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.restore_post_revision(db, post_id, revision_id)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except ValueError as e:
        msg = str(e)
        code = 404 if "not found" in msg else value_error_status(e)
        raise HTTPException(status_code=code, detail=msg) from e
