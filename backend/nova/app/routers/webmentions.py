"""Default-off Webmention receiver, public read API, and admin moderation queue.

All endpoints answer 404 while ``WEBMENTION_ENABLED`` is false. The receiver
verifies source links before inserting a ``pending`` row; nothing is published
until an admin approves it, and moderation actions are written to the audit log.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app import auth, models
from app.auth import get_current_admin
from app.config import settings
from app.database import get_db
from app.limiter import (
    RATE_LIMIT_READ,
    RATE_LIMIT_WEBMENTION,
    RATE_LIMIT_WRITE,
    client_rate_key,
    limiter,
)
from app.repositories._base import is_publicly_visible, utc_now_naive
from app.schemas import IdInt, PageInt
from app.services import audit as audit_service
from app.services.webmentions import (
    WebmentionError,
    WebmentionStatus,
    accept_webmention,
)


def _require_enabled() -> None:
    if not settings.webmention_enabled:
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(
    prefix="/api/webmentions",
    tags=["webmentions"],
    dependencies=[Depends(_require_enabled)],
)
admin_router = APIRouter(
    prefix="/api/admin/webmentions",
    tags=["webmentions"],
    dependencies=[Depends(_require_enabled)],
)


class WebmentionAcceptedResponse(BaseModel):
    id: int
    status: WebmentionStatus
    duplicate: bool


class PublicWebmentionItem(BaseModel):
    id: int
    source_url: str
    target_url: str
    source_title: str | None
    created_at: datetime


class PublicWebmentionListResponse(BaseModel):
    items: list[PublicWebmentionItem]
    total: int


class AdminWebmentionItem(BaseModel):
    id: int
    post_id: int
    post_slug: str | None
    post_title: str | None
    source_url: str
    target_url: str
    source_title: str | None
    source_ip: str | None
    status: WebmentionStatus
    reject_reason: str | None
    created_at: datetime
    reviewed_at: datetime | None


class AdminWebmentionListResponse(BaseModel):
    items: list[AdminWebmentionItem]
    total: int
    page: int
    limit: int
    total_pages: int


class WebmentionModerationBody(BaseModel):
    action: Literal["approve", "reject"]
    reason: Annotated[str | None, Field(max_length=200)] = None


def _admin_item(row: models.Webmention) -> AdminWebmentionItem:
    post = row.post
    return AdminWebmentionItem(
        id=row.id,
        post_id=row.post_id,
        post_slug=post.slug if post is not None else None,
        post_title=post.title if post is not None else None,
        source_url=row.source_url,
        target_url=row.target_url,
        source_title=row.source_title,
        source_ip=row.source_ip,
        status=cast(WebmentionStatus, row.status),
        reject_reason=row.reject_reason,
        created_at=row.created_at,
        reviewed_at=row.reviewed_at,
    )


@router.post("", response_model=WebmentionAcceptedResponse, status_code=status.HTTP_202_ACCEPTED)
@limiter.limit(f"{RATE_LIMIT_WEBMENTION}/minute")
async def receive_webmention(
    request: Request,
    source: Annotated[str, Form()],
    target: Annotated[str, Form()],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Accept and synchronously verify a Webmention for a public post."""
    try:
        row, duplicate = await accept_webmention(
            db,
            source=source,
            target=target,
            source_ip=client_rate_key(request),
        )
    except WebmentionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return WebmentionAcceptedResponse(
        id=row.id,
        status=cast(WebmentionStatus, row.status),
        duplicate=duplicate,
    )


@router.get("/post/{post_id}", response_model=PublicWebmentionListResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def list_post_webmentions(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    """Approved mentions for a public post (never pending/rejected or PII)."""
    post = await db.get(models.Post, post_id)
    if post is None or not is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    approved = (models.Webmention.post_id == post_id) & (models.Webmention.status == "approved")
    total = int((await db.execute(select(func.count()).select_from(models.Webmention).where(approved))).scalar() or 0)
    rows = (
        (
            await db.execute(
                select(models.Webmention)
                .where(approved)
                .order_by(models.Webmention.created_at.desc(), models.Webmention.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return PublicWebmentionListResponse(
        items=[
            PublicWebmentionItem(
                id=row.id,
                source_url=row.source_url,
                target_url=row.target_url,
                source_title=row.source_title,
                created_at=row.created_at,
            )
            for row in rows
        ],
        total=total,
    )


@admin_router.get("", response_model=AdminWebmentionListResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def list_admin_webmentions(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    review_status: Annotated[WebmentionStatus | None, Query(alias="status")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """Moderation queue, newest-first with exact pagination."""
    stmt = select(models.Webmention)
    if review_status is not None:
        stmt = stmt.where(models.Webmention.status == review_status)
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0)
    rows = (
        (
            await db.execute(
                stmt.options(joinedload(models.Webmention.post))
                .order_by(models.Webmention.created_at.desc(), models.Webmention.id.desc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    total_pages = (total + limit - 1) // limit if total > 0 else 0
    return AdminWebmentionListResponse(
        items=[_admin_item(row) for row in rows],
        total=total,
        page=page,
        limit=limit,
        total_pages=total_pages,
    )


@admin_router.post("/{webmention_id}/moderate", response_model=AdminWebmentionItem)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def moderate_webmention(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    webmention_id: IdInt,
    body: WebmentionModerationBody,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Approve or reject a pending mention; approval is required for publication."""
    row = (
        await db.execute(
            select(models.Webmention)
            .options(joinedload(models.Webmention.post))
            .where(models.Webmention.id == webmention_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Webmention not found")
    approved = body.action == "approve"
    row.status = "approved" if approved else "rejected"
    row.reject_reason = None if approved else ((body.reason or "").strip() or None)
    row.reviewed_at = utc_now_naive()
    await db.commit()
    slug = row.post.slug if row.post is not None else None
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_WEBMENTION_APPROVE if approved else audit_service.ACTION_WEBMENTION_REJECT,
        f"webmention #{row.id} on post {slug or '#'} from {row.source_url}",
        {
            "webmention_id": row.id,
            "post_id": row.post_id,
            "action": body.action,
            "reason": row.reject_reason,
        },
    )
    await db.refresh(row)
    return _admin_item(row)
