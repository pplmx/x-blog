"""Domain routes for the admin_comments module."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.auth import get_current_admin, get_current_superuser
from app.core.config import settings
from app.core.database import get_db
from app.infra.limiter import (
    RATE_LIMIT_AUTH,
    RATE_LIMIT_WRITE,
    client_rate_key,
)
from app.routers._routing import admin_limit
from app.routers.admin_schemas import (
    AdminCommentBatchApproveResponse,
    AdminCommentBatchDeleteResponse,
    AdminCommentFlagsDismissResponse,
    AdminCommentListResponse,
    AdminPostBatchStatusResponse,
    AdminPostBatchTaxonomyResponse,
    AdminReplyRequest,
    BatchApproveRequest,
    BatchDeleteRequest,
    BatchPostStatusRequest,
    BulkPostTaxonomyRequest,
    CommentFeatureRequest,
    PasswordChangeRequest,
)
from app.schemas import (
    Comment,
    IdInt,
    MessageResponse,
    NonNulStr,
    PageInt,
)
from app.services import admin as admin_service
from app.services import audit as audit_service
from app.services import comments as comments_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["admin"])


@router.get("/comments", response_model=AdminCommentListResponse)
async def admin_list_comments(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    post_id: IdInt | None = None,
    is_approved: Annotated[bool | None, Query(description="Filter by moderation status")] = None,
    q: Annotated[NonNulStr | None, Query(description="Search nickname/email/content")] = None,
    date_from: Annotated[str | None, Query(max_length=40, description="ISO date filter: created >= date_from")] = None,
    date_to: Annotated[
        str | None,
        Query(max_length=40, description="ISO date filter: created <= date_to (a bare date includes the whole day)"),
    ] = None,
    flagged: Annotated[bool | None, Query(description="Filter to comments that have reader flags")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """List comments with pagination + filters (bounded response, issue #20)."""
    return await admin_service.list_comments(db, post_id, is_approved, q, date_from, date_to, flagged, page, limit)


@router.post("/comments/batch-approve", response_model=AdminCommentBatchApproveResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_batch_approve_comments(
    request: Request,  # noqa: ARG001
    body: BatchApproveRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    # Superuser-only by design (test_role_tiers: "a non-superuser editor CANNOT
    # ... batch-approve"): bulk-approve touches many comments at once and is a
    # privileged bulk action, unlike the point moderation peers.
    _current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    return await admin_service.batch_approve_comments(db, body.ids, body.approved)


@router.post("/posts/bulk/status", response_model=AdminPostBatchStatusResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_bulk_post_status(
    request: Request,  # noqa: ARG001
    body: BatchPostStatusRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Publish or draft up to 100 selected posts atomically."""
    try:
        result = await admin_service.bulk_set_post_status(db, body.ids, body.status, logger)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    slugs = await admin_service.get_post_slugs(db, body.ids)
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_POST_BULK_STATUS,
        f"{len(slugs)} posts {body.status}: {', '.join(slugs)}",
        {
            "status": body.status,
            "updated": result["updated"],
            "published": result["published"],
            "drafted": result["drafted"],
            "post_ids": body.ids,
            "slugs": slugs,
        },
    )
    return result


@router.post("/posts/bulk/taxonomy", response_model=AdminPostBatchTaxonomyResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_bulk_post_taxonomy(
    request: Request,  # noqa: ARG001
    body: BulkPostTaxonomyRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Set category and add/remove tags on up to 100 posts atomically."""
    try:
        result = await admin_service.bulk_update_post_taxonomy(
            db,
            body.ids,
            category_provided="category_id" in body.model_fields_set,
            category_id=body.category_id,
            add_tag_ids=body.add_tag_ids,
            remove_tag_ids=body.remove_tag_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    slugs = await admin_service.get_post_slugs(db, body.ids)
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_POST_BULK_TAXONOMY,
        f"{len(slugs)} posts taxonomy: {', '.join(slugs)}",
        {
            "updated": result["updated"],
            "category_provided": "category_id" in body.model_fields_set,
            "category_id": body.category_id,
            "add_tag_ids": body.add_tag_ids,
            "remove_tag_ids": body.remove_tag_ids,
            "post_ids": body.ids,
            "slugs": slugs,
        },
    )
    return result


@router.post("/comments/batch-delete", response_model=AdminCommentBatchDeleteResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_batch_delete_comments(
    request: Request,  # noqa: ARG001
    body: BatchDeleteRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Bulk-delete selected comments (own-user, spam cleanup)..

    Surviving replies are reparented consistently (admin_service.bulk_delete_comments)
    so the thread is never orphaned. Returns the number deleted.
    """
    try:
        deleted = await admin_service.bulk_delete_comments(db, body.ids)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"deleted": deleted}


# Password management
@router.delete("/comments/{comment_id}/flags", response_model=AdminCommentFlagsDismissResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def dismiss_comment_flags(
    request: Request,  # noqa: ARG001
    comment_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Clear all reader flags on a comment (moderator dismissed the reports)."""
    try:
        return await admin_service.dismiss_comment_flags(db, comment_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/password", response_model=MessageResponse)
@admin_limit(f"{RATE_LIMIT_AUTH}/minute")
async def change_password(
    request: Request,  # noqa: ARG001
    body: PasswordChangeRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.change_password(
            db,
            current_user,
            body.current_password,
            body.new_password,
            code=body.code,
            step_up_token=body.step_up_token,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_comment(
    request: Request,  # noqa: ARG001
    comment_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        await admin_service.delete_comment(db, comment_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.patch("/comments/{comment_id}/feature", response_model=Comment)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_feature_comment(
    request: Request,  # noqa: ARG001
    comment_id: IdInt,
    body: CommentFeatureRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Feature or unfeature an approved comment on the public thread."""
    try:
        comment = await comments_service.set_comment_featured(db, comment_id, body.featured)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    if comment is None:
        raise HTTPException(status_code=404, detail="Comment not found")
    return comment


@router.post("/comments/{comment_id}/reply", response_model=Comment, status_code=status.HTTP_201_CREATED)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_reply_comment(
    request: Request,
    comment_id: IdInt,
    body: AdminReplyRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Reply to a comment as the blog author.

    Lets the owner answer a commenter right from the moderation queue instead
    of publishing a whole post reply. The reply is an immediately-approved
    comment (the author needs no moderation) flagged ``is_author_reply`` so the
    public thread can render the "author" badge, and it fires the same
    notifications as an approved comment — the replied-to reader plus the
    thread's followers (``_notify_comment_approved``). Content width matches
    CommentBase; rendering sanitization stays where it is for every comment
    (render-time).
    """
    try:
        return await admin_service.reply_comment(
            db, comment_id, body.content, client_rate_key(request), settings.author_reply_nickname
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
