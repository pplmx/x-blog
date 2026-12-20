"""Admin-only Webmention outbox: explicit send/retry and attempt history.

Every endpoint answers 404 while ``WEBMENTION_OUTBOX_ENABLED`` is false. Sends
are triggered only by an authenticated admin; results and failures are stored
for review/retry and written to the audit log.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app import auth, models
from app.auth import get_current_admin
from app.config import settings
from app.database import get_db
from app.limiter import RATE_LIMIT_READ, RATE_LIMIT_WRITE, limiter
from app.repositories._base import is_publicly_visible
from app.schemas import IdInt, PageInt
from app.services import audit as audit_service
from app.services.webmention_outbox import (
    WebmentionOutboxError,
    extract_external_link_targets,
    send_webmention,
)

OutboxStatus = Literal["pending", "sent", "failed"]


def _require_enabled() -> None:
    if not settings.webmention_outbox_enabled:
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(
    prefix="/api/admin/webmention-outbox",
    tags=["webmentions"],
    dependencies=[Depends(_require_enabled)],
)


class WebmentionSendRequest(BaseModel):
    post_id: Annotated[int, Field(gt=0)]
    target_url: Annotated[str, Field(min_length=1, max_length=2048)]


class WebmentionOutboxItem(BaseModel):
    id: int
    post_id: int
    post_slug: str | None
    post_title: str | None
    source_url: str
    target_url: str
    endpoint_url: str | None
    status: OutboxStatus
    attempts: int
    response_status: int | None
    last_error: str | None
    last_attempt_at: datetime | None
    created_at: datetime
    updated_at: datetime


class WebmentionOutboxListResponse(BaseModel):
    items: list[WebmentionOutboxItem]
    total: int
    page: int
    limit: int
    total_pages: int


class WebmentionOutboxResendResponse(BaseModel):
    post_id: int
    post_slug: str
    attempted: int
    sent: int
    failed: int
    items: list[WebmentionOutboxItem]


class WebmentionCandidateItem(BaseModel):
    target_url: str
    outbox_status: OutboxStatus | None = None
    attempts: int = 0


class WebmentionCandidatesResponse(BaseModel):
    post_id: int
    post_slug: str
    items: list[WebmentionCandidateItem]


def _item(
    row: models.WebmentionOutbox,
    post: models.Post | None = None,
) -> WebmentionOutboxItem:
    post_row = post or row.post
    return WebmentionOutboxItem(
        id=row.id,
        post_id=row.post_id,
        post_slug=post_row.slug if post_row is not None else None,
        post_title=post_row.title if post_row is not None else None,
        source_url=row.source_url,
        target_url=row.target_url,
        endpoint_url=row.endpoint_url,
        status=cast(OutboxStatus, row.status),
        attempts=row.attempts,
        response_status=row.response_status,
        last_error=row.last_error,
        last_attempt_at=row.last_attempt_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("", response_model=WebmentionOutboxListResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def list_webmention_outbox(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    outbox_status: Annotated[
        Literal["sent", "failed"] | None,
        Query(alias="status"),
    ] = None,
    post_id: Annotated[IdInt | None, Query(description="Filter by post id")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """Attempt history, newest-first with exact pagination."""
    stmt = select(models.WebmentionOutbox)
    if outbox_status is not None:
        stmt = stmt.where(models.WebmentionOutbox.status == outbox_status)
    if post_id is not None:
        stmt = stmt.where(models.WebmentionOutbox.post_id == post_id)
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0)
    rows = (
        (
            await db.execute(
                stmt.options(joinedload(models.WebmentionOutbox.post))
                .order_by(models.WebmentionOutbox.updated_at.desc(), models.WebmentionOutbox.id.desc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    total_pages = (total + limit - 1) // limit if total > 0 else 0
    return WebmentionOutboxListResponse(
        items=[_item(row) for row in rows],
        total=total,
        page=page,
        limit=limit,
        total_pages=total_pages,
    )


@router.get("/posts/{post_id}/candidates", response_model=WebmentionCandidatesResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def list_webmention_candidates(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """External links in a public post's Markdown with their outbox status."""
    post = await db.get(models.Post, post_id)
    if post is None or not is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    rows = (
        (await db.execute(select(models.WebmentionOutbox).where(models.WebmentionOutbox.post_id == post.id)))
        .scalars()
        .all()
    )
    rows_by_target = {row.target_url: row for row in rows}
    items: list[WebmentionCandidateItem] = []
    for target_url in extract_external_link_targets(post.content):
        row = rows_by_target.get(target_url)
        items.append(
            WebmentionCandidateItem(
                target_url=target_url,
                outbox_status=cast(OutboxStatus, row.status) if row is not None else None,
                attempts=row.attempts if row is not None else 0,
            )
        )
    return WebmentionCandidatesResponse(post_id=post.id, post_slug=post.slug, items=items)


@router.post("", response_model=WebmentionOutboxItem)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def send_webmention_outbox(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    body: WebmentionSendRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Explicitly discover the target endpoint and send/retry a Webmention."""
    post = await db.get(models.Post, body.post_id)
    if post is None or not is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    try:
        row = await send_webmention(db, post=post, target_url=body.target_url)
    except WebmentionOutboxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_WEBMENTION_SEND,
        f"webmention outbox #{row.id} post {post.slug} -> {row.target_url}",
        {
            "outbox_id": row.id,
            "post_id": post.id,
            "target_url": row.target_url,
            "status": row.status,
            "attempts": row.attempts,
            "response_status": row.response_status,
        },
    )
    return _item(row, post)


@router.delete("/{outbox_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_webmention_outbox_entry(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    outbox_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Remove one local outbox attempt record (does not send a remote request)."""
    row = await db.get(models.WebmentionOutbox, outbox_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Webmention outbox entry not found")
    details = {
        "outbox_id": row.id,
        "post_id": row.post_id,
        "target_url": row.target_url,
        "status": row.status,
        "attempts": row.attempts,
    }
    summary = f"webmention outbox #{row.id} post {row.post_id} -> {row.target_url}"
    await db.delete(row)
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_WEBMENTION_DELETE,
        summary,
        details,
    )


@router.post("/posts/{post_id}/delete-notices", response_model=WebmentionOutboxResendResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def send_webmention_delete_notices(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Explicitly notify previously sent targets after a post is unpublished.

    Receivers re-fetch the source URL, see 404/410, and apply delete semantics.
    """
    post = await db.get(models.Post, post_id)
    if post is None:
        raise HTTPException(status_code=404, detail="Post not found")
    if is_publicly_visible(post):
        raise HTTPException(
            status_code=422,
            detail="Unpublish the post before sending deletion notices",
        )
    targets = list(
        (
            await db.execute(
                select(models.WebmentionOutbox.target_url)
                .where(
                    models.WebmentionOutbox.post_id == post.id,
                    models.WebmentionOutbox.status == "sent",
                )
                .order_by(models.WebmentionOutbox.id.asc())
            )
        )
        .scalars()
        .all()
    )
    items: list[WebmentionOutboxItem] = []
    for target_url in targets:
        row = await send_webmention(db, post=post, target_url=target_url)
        await audit_service.record_audit_event(
            db,
            current_user,
            audit_service.ACTION_WEBMENTION_SEND,
            f"webmention outbox #{row.id} post {post.slug} -> {row.target_url}",
            {
                "outbox_id": row.id,
                "post_id": post.id,
                "target_url": row.target_url,
                "status": row.status,
                "attempts": row.attempts,
                "response_status": row.response_status,
                "delete_notice": True,
            },
        )
        items.append(_item(row, post))
    sent = sum(1 for item in items if item.status == "sent")
    return WebmentionOutboxResendResponse(
        post_id=post.id,
        post_slug=post.slug,
        attempted=len(items),
        sent=sent,
        failed=len(items) - sent,
        items=items,
    )


@router.post("/posts/{post_id}/retry-failed", response_model=WebmentionOutboxResendResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def retry_failed_webmentions_for_post(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Explicitly retry every currently failed target for a public post."""
    post = await db.get(models.Post, post_id)
    if post is None or not is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    targets = list(
        (
            await db.execute(
                select(models.WebmentionOutbox.target_url)
                .where(
                    models.WebmentionOutbox.post_id == post.id,
                    models.WebmentionOutbox.status == "failed",
                )
                .order_by(models.WebmentionOutbox.id.asc())
            )
        )
        .scalars()
        .all()
    )
    items: list[WebmentionOutboxItem] = []
    for target_url in targets:
        row = await send_webmention(db, post=post, target_url=target_url)
        await audit_service.record_audit_event(
            db,
            current_user,
            audit_service.ACTION_WEBMENTION_SEND,
            f"webmention outbox #{row.id} post {post.slug} -> {row.target_url}",
            {
                "outbox_id": row.id,
                "post_id": post.id,
                "target_url": row.target_url,
                "status": row.status,
                "attempts": row.attempts,
                "response_status": row.response_status,
                "retry_failed": True,
            },
        )
        items.append(_item(row, post))
    sent = sum(1 for item in items if item.status == "sent")
    return WebmentionOutboxResendResponse(
        post_id=post.id,
        post_slug=post.slug,
        attempted=len(items),
        sent=sent,
        failed=len(items) - sent,
        items=items,
    )


@router.post("/posts/{post_id}/resend", response_model=WebmentionOutboxResendResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def resend_webmentions_for_post(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Explicitly re-notify every previously sent target after a post update."""
    post = await db.get(models.Post, post_id)
    if post is None or not is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    targets = list(
        (
            await db.execute(
                select(models.WebmentionOutbox.target_url)
                .where(
                    models.WebmentionOutbox.post_id == post.id,
                    models.WebmentionOutbox.status == "sent",
                )
                .order_by(models.WebmentionOutbox.id.asc())
            )
        )
        .scalars()
        .all()
    )
    items: list[WebmentionOutboxItem] = []
    for target_url in targets:
        row = await send_webmention(db, post=post, target_url=target_url)
        await audit_service.record_audit_event(
            db,
            current_user,
            audit_service.ACTION_WEBMENTION_SEND,
            f"webmention outbox #{row.id} post {post.slug} -> {row.target_url}",
            {
                "outbox_id": row.id,
                "post_id": post.id,
                "target_url": row.target_url,
                "status": row.status,
                "attempts": row.attempts,
                "response_status": row.response_status,
                "resend": True,
            },
        )
        items.append(_item(row, post))
    sent = sum(1 for item in items if item.status == "sent")
    return WebmentionOutboxResendResponse(
        post_id=post.id,
        post_slug=post.slug,
        attempted=len(items),
        sent=sent,
        failed=len(items) - sent,
        items=items,
    )
