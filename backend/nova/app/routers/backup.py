"""Full-blog backup & restore.

The admin CSV export is reporting-oriented (one filtered table per request).
This module exposes the whole blog as ONE portable JSON snapshot — categories,
tags, series, pages, slug redirects, site settings, comment block rules,
post templates, posts (with links + counts), comment threads, Webmention
moderation/outbox records, signed publication manifests, and optional
OpenTimestamps anchor proofs — and restores a snapshot into a fresh or existing
instance via natural-key upserts.

Both endpoints are superuser-only (restore is a bulk write and export carries
commenter PII), rate-limited like the CSV export, and deliberately never touch
auth/private data: admin/reader credentials, password resets, 2FA secrets,
push subscriptions, newsletter subscriber tokens, preview/session tokens, and
uploaded media files do not round-trip.
"""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app.auth import User, get_current_superuser
from app.cache import clear_upload_refs_cache
from app.database import get_db
from app.limiter import RATE_LIMIT_EXPORT, limiter
from app.routers import upload as upload_router
from app.schemas import BackupRestoreCounts, BackupRestorePreviewResponse, MediaArchiveRestoreResponse
from app.services import audit as audit_service
from app.services import backup as backup_service
from app.services import media_archive

router = APIRouter(prefix="/api/admin/backup", tags=["export"])

# A generous-but-bounded acceptance guard so an absurd body can't be buffered
# into an unbounded restore: 20k posts is far beyond a real blog (the CSV
# export cap is 100k rows), and each post may carry comments.
MAX_RESTORE_POSTS = 20_000
# A post's ``comments`` array is otherwise unbounded — one crafted post could
# sneak an arbitrary number of comment rows into a single import. Cap at the
# same order as the CSV export cap; real blogs never get close.
MAX_RESTORE_COMMENTS = 100_000
MAX_RESTORE_PAGES = 2_000
MAX_RESTORE_REDIRECTS = 20_000
MAX_RESTORE_SETTINGS = 500
MAX_RESTORE_MEDIA_METADATA = 20_000
MAX_RESTORE_BLOCK_RULES = 500
MAX_RESTORE_POST_TEMPLATES = 500
MAX_RESTORE_WEBMENTIONS = 20_000
MAX_RESTORE_WEBMENTION_OUTBOX = 20_000
MAX_RESTORE_POST_MANIFESTS = 20_000
MAX_RESTORE_POST_MANIFEST_ANCHORS = 20_000
# Multipart framing adds a little overhead over the archive bytes; the service
# owns the exact archive-byte cap and rejects larger files before staging.
MEDIA_ARCHIVE_BODY_LIMIT = media_archive.MAX_MEDIA_ARCHIVE_BYTES + 1024 * 1024


class BackupRestoreRequest(BaseModel):
    """The ``x-blog-backup`` v2 snapshot (extra keys tolerated)."""

    format: str
    version: int
    exported_at: str | None = None
    categories: list[dict] = Field(default_factory=list)
    tags: list[dict] = Field(default_factory=list)
    series: list[dict] = Field(default_factory=list)
    pages: list[dict] = Field(default_factory=list)
    slug_redirects: list[dict] = Field(default_factory=list)
    site_settings: list[dict] = Field(default_factory=list)
    media_metadata: list[dict] = Field(default_factory=list)
    comment_block_rules: list[dict] = Field(default_factory=list)
    post_templates: list[dict] = Field(default_factory=list)
    webmentions: list[dict] = Field(default_factory=list)
    webmention_outbox: list[dict] = Field(default_factory=list)
    post_manifests: list[dict] = Field(default_factory=list)
    post_manifest_anchors: list[dict] = Field(default_factory=list)
    posts: list[dict] = Field(default_factory=list)


@router.get("")
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def get_backup(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_superuser)],
):
    """The whole blog as a portable ``x-blog-backup`` v2 JSON snapshot."""
    return await backup_service.build_backup_snapshot(db)


def _validate_restore_caps(data: BackupRestoreRequest) -> None:
    """Reject oversized snapshot sections before either preview or restore."""
    if len(data.posts) > MAX_RESTORE_POSTS:
        raise HTTPException(status_code=422, detail=f"Too many posts (max {MAX_RESTORE_POSTS})")
    total_comments = 0
    for index, post in enumerate(data.posts):
        comments = post.get("comments")
        if comments is None:
            continue
        if not isinstance(comments, list):
            raise HTTPException(status_code=422, detail=f"posts[{index}].comments must be a list")
        total_comments += len(comments)
    if total_comments > MAX_RESTORE_COMMENTS:
        raise HTTPException(status_code=422, detail=f"Too many comments (max {MAX_RESTORE_COMMENTS})")
    if len(data.pages) > MAX_RESTORE_PAGES:
        raise HTTPException(status_code=422, detail=f"Too many pages (max {MAX_RESTORE_PAGES})")
    if len(data.slug_redirects) > MAX_RESTORE_REDIRECTS:
        raise HTTPException(
            status_code=422,
            detail=f"Too many slug redirects (max {MAX_RESTORE_REDIRECTS})",
        )
    if len(data.site_settings) > MAX_RESTORE_SETTINGS:
        raise HTTPException(
            status_code=422,
            detail=f"Too many site settings (max {MAX_RESTORE_SETTINGS})",
        )
    if len(data.media_metadata) > MAX_RESTORE_MEDIA_METADATA:
        raise HTTPException(
            status_code=422,
            detail=f"Too many media metadata entries (max {MAX_RESTORE_MEDIA_METADATA})",
        )
    if len(data.comment_block_rules) > MAX_RESTORE_BLOCK_RULES:
        raise HTTPException(
            status_code=422,
            detail=f"Too many comment block rules (max {MAX_RESTORE_BLOCK_RULES})",
        )
    if len(data.post_templates) > MAX_RESTORE_POST_TEMPLATES:
        raise HTTPException(
            status_code=422,
            detail=f"Too many post templates (max {MAX_RESTORE_POST_TEMPLATES})",
        )
    if len(data.webmentions) > MAX_RESTORE_WEBMENTIONS:
        raise HTTPException(
            status_code=422,
            detail=f"Too many webmentions (max {MAX_RESTORE_WEBMENTIONS})",
        )
    if len(data.webmention_outbox) > MAX_RESTORE_WEBMENTION_OUTBOX:
        raise HTTPException(
            status_code=422,
            detail=f"Too many webmention outbox entries (max {MAX_RESTORE_WEBMENTION_OUTBOX})",
        )
    if len(data.post_manifests) > MAX_RESTORE_POST_MANIFESTS:
        raise HTTPException(
            status_code=422,
            detail=f"Too many publication manifests (max {MAX_RESTORE_POST_MANIFESTS})",
        )
    if len(data.post_manifest_anchors) > MAX_RESTORE_POST_MANIFEST_ANCHORS:
        raise HTTPException(
            status_code=422,
            detail=f"Too many publication manifest anchors (max {MAX_RESTORE_POST_MANIFEST_ANCHORS})",
        )


@router.post("/preview", response_model=BackupRestorePreviewResponse)
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def preview_backup(
    request: Request,  # noqa: ARG001
    data: BackupRestoreRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_superuser)],
):
    """Validate a backup snapshot and report planned counts without writing.

    Runs the same format/entity/translation/redirect/settings/cap rules as
    restore, returns the same 422 errors, and performs no writes, cache
    invalidation, notification fan-out, or preview-link revocation.
    """
    _validate_restore_caps(data)
    try:
        return await backup_service.preview_backup(db, data.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.post("/restore", response_model=BackupRestoreCounts)
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def restore_backup(
    request: Request,  # noqa: ARG001
    data: BackupRestoreRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_superuser)],
):
    """Import an ``x-blog-backup`` v2 snapshot (natural-key upserts, idempotent).

    Upserts by natural key: categories/tags by name, series/pages/posts by
    slug, redirects by (kind, old_slug), settings by key, media metadata by
    upload URL, block rules by (kind, value), post templates by name, comments
    by (post, import_key), Webmentions by (post, source_url), outbox rows by
    (post, target_url), publication manifests by (post, version) with immutable
    conflict checks, and manifest anchors by (manifest, provider) preserving
    stronger Bitcoin-attested proofs over pending ones. Returns per-entity
    created/updated/skipped/restored counts.
    """
    _validate_restore_caps(data)
    try:
        result = await backup_service.restore_backup(db, data.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_BACKUP_RESTORE,
        (
            f"content snapshot restore (posts +{result.get('posts_created', 0)}, "
            f"pages +{result.get('pages_created', 0)}, "
            f"templates +{result.get('templates_created', 0)})"
        ),
        {"counts": result},
    )
    return result


def _remove_temp_file(path: Path) -> None:
    path.unlink(missing_ok=True)


@router.get(
    "/media",
    response_class=Response,
    responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}},
)
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def download_media_archive(
    request: Request,  # noqa: ARG001
    _current_user: Annotated[User, Depends(get_current_superuser)],
):
    """Download every managed upload (originals + derivatives) as a ZIP archive.

    The ZIP carries a versioned ``x-blog-media-archive`` v1 manifest with each
    file's path, byte size, and SHA-256 checksum. Database rows, credentials,
    avatars, and unrelated static files are never included.
    """
    fd, temp_name = tempfile.mkstemp(prefix="x-blog-media-export-", suffix=".zip")
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        await run_in_threadpool(media_archive.write_media_archive, upload_router.STATIC_DIR, temp_path)
    except BaseException:
        _remove_temp_file(temp_path)
        raise
    filename = f"x-blog-media-{datetime.now(UTC).strftime('%Y-%m-%d')}.zip"
    return FileResponse(
        temp_path,
        media_type="application/zip",
        filename=filename,
        background=BackgroundTask(_remove_temp_file, temp_path),
    )


@router.post(
    "/media/restore",
    response_model=MediaArchiveRestoreResponse,
    max_body_size=MEDIA_ARCHIVE_BODY_LIMIT,
)
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def restore_media_archive(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_superuser)],
    file: Annotated[UploadFile, File()],
):
    """Restore a portable media archive after full validation and staging.

    Rejects invalid manifests/versions, absolute/traversal/symlink/unexpected
    files, bad checksums, and oversized archives/counts before writing. Files
    already present with identical bytes are skipped; differing existing files
    abort the whole restore with 409 and no partial writes. A successful commit
    invalidates the upload-reference cache so restored media become visible.
    """
    limit = media_archive.MAX_MEDIA_ARCHIVE_BYTES
    archive_bytes = await file.read(limit + 1)
    if len(archive_bytes) > limit:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Media archive too large (max {limit} bytes)",
        )
    try:
        result = await run_in_threadpool(
            media_archive.restore_media_archive,
            archive_bytes,
            upload_router.STATIC_DIR,
        )
    except media_archive.MediaArchiveConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except media_archive.MediaArchiveValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    clear_upload_refs_cache()
    response = MediaArchiveRestoreResponse(**result.as_dict())
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_MEDIA_ARCHIVE_RESTORE,
        f"media archive restore ({response.restored} restored, {response.skipped} skipped)",
        response.model_dump(),
    )
    return response
