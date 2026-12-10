"""Full-blog backup & restore.

The admin CSV export is reporting-oriented (one filtered table per request).
This module exposes the whole blog as ONE portable JSON snapshot — categories,
tags, series, posts (with links + counts) and comment threads — and restores a
snapshot into a fresh or existing instance via natural-key upserts.

Both endpoints are superuser-only (restore is a bulk write and export carries
commenter PII), rate-limited like the CSV export, and deliberately never touch
auth data: reader accounts / admin users / password hashes / browser push
subscriptions do not round-trip.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import User, get_current_superuser
from app.database import get_db
from app.limiter import RATE_LIMIT_EXPORT, limiter
from app.services import backup as backup_service

router = APIRouter(prefix="/api/admin/backup", tags=["export"])

# A generous-but-bounded acceptance guard so an absurd body can't be buffered
# into an unbounded restore: 20k posts is far beyond a real blog (the CSV
# export cap is 100k rows), and each post may carry comments.
MAX_RESTORE_POSTS = 20_000
# A post's ``comments`` array is otherwise unbounded — one crafted post could
# sneak an arbitrary number of comment rows into a single import. Cap at the
# same order as the CSV export cap; real blogs never get close.
MAX_RESTORE_COMMENTS = 100_000


class BackupRestoreRequest(BaseModel):
    """The ``x-blog-backup`` v1 snapshot (extra keys tolerated)."""

    format: str
    version: int
    exported_at: str | None = None
    categories: list[dict] = Field(default_factory=list)
    tags: list[dict] = Field(default_factory=list)
    series: list[dict] = Field(default_factory=list)
    posts: list[dict] = Field(default_factory=list)


@router.get("")
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def get_backup(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_superuser)],
):
    """The whole blog as a portable ``x-blog-backup`` v1 JSON snapshot."""
    return await backup_service.build_backup_snapshot(db)


@router.post("/restore")
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def restore_backup(
    request: Request,  # noqa: ARG001
    data: BackupRestoreRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_superuser)],
):
    """Import an ``x-blog-backup`` snapshot (natural-key upserts, idempotent).

    Categories/tags by name, series by slug, posts by slug, comments by
    (post, import_key). Returns per-entity created/updated/skipped counts.
    """
    if len(data.posts) > MAX_RESTORE_POSTS:
        raise HTTPException(status_code=422, detail=f"Too many posts (max {MAX_RESTORE_POSTS})")
    total_comments = sum(len(p.get("comments") or []) for p in data.posts)
    if total_comments > MAX_RESTORE_COMMENTS:
        raise HTTPException(status_code=422, detail=f"Too many comments (max {MAX_RESTORE_COMMENTS})")
    try:
        return await backup_service.restore_backup(db, data.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
