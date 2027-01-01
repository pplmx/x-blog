"""Domain routes for the reader_activity module."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models, schemas
from app.core.config import settings
from app.core.database import get_db
from app.core.pagination import pagination_dict
from app.infra.limiter import RATE_LIMIT_READ, RATE_LIMIT_WRITE
from app.routers._routing import reader_limit
from app.routers.reader_schemas import (
    NotificationClearReadResponse,
    NotificationDigestLanguageUpdate,
    NotificationItem,
    NotificationListResponse,
    NotificationPrefs,
    NotificationPrefUpdate,
    ParticipatedDiscussionItem,
    ParticipatedDiscussionListResponse,
    ReaderCommentEdit,
    ReaderCommentItem,
    ReaderCommentListResponse,
    ReaderLocaleUpdate,
)
from app.schemas import (
    IdInt,
    NonNulStr,
    NotificationReadAllResponse,
    PageInt,
)
from app.services import comment_blocklist
from app.services import reader as reader_service
from app.services.comments import _notify_comment_approved

router = APIRouter(tags=["reader"])


def _comment_status(c: models.Comment) -> Literal["pending", "approved", "rejected"]:
    if c.is_approved:
        return "approved"
    if c.reviewed_at is not None:
        return "rejected"
    return "pending"


# Statuses accepted by GET /api/reader/me/comments.
VALID_READER_COMMENT_STATUSES = ("all", "pending", "approved", "rejected")


@router.get("/me/comments", response_model=ReaderCommentListResponse)
@reader_limit(f"{RATE_LIMIT_READ}/minute")
async def list_my_comments(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    status: Annotated[str, Query(description="all | pending | approved | rejected")] = "all",
    q: Annotated[NonNulStr | None, Query(max_length=200, description="content keyword filter")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """The reader's own comment history with a status filter + pagination.

    A moderated blog hides pending/rejected comments from everyone but their
    author; this endpoint shows the caller's own comments with a derived
    status (pending / approved / rejected) plus the post they were left on so
    the frontend can link back. Anonymous readers have no history. ``status``
    is whitelisted and unknown values are rejected with 422;
    ``q`` (optional) filters to comments whose content matches the term
    (escape-aware, same pattern as history recall-search).
    """
    if status not in VALID_READER_COMMENT_STATUSES:
        raise HTTPException(status_code=422, detail=f"status must be one of {list(VALID_READER_COMMENT_STATUSES)}")
    comments, total, posts_by_id = await reader_service.get_reader_comments_with_posts(
        db, current_reader.id, status=status, page=page, limit=limit, q=q
    )
    items = []
    for c in comments:
        base = schemas.CommentPublic.model_validate(c).model_dump()
        post = posts_by_id.get(c.post_id)
        items.append(
            ReaderCommentItem(
                **base,
                status=_comment_status(c),
                post=(
                    schemas.CommentPostBrief(
                        id=post.id,
                        title=post.title,
                        slug=post.slug,
                    )
                    if post
                    else None
                ),
            )
        )
    return ReaderCommentListResponse(items=items, **pagination_dict(total, page, limit))


@router.get("/me/discussions", response_model=ParticipatedDiscussionListResponse)
async def list_my_discussions(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """Threads this reader participated in (publicly-visible posts only)."""
    rows, total = await reader_service.list_reader_participated_discussions(
        db, current_reader.id, page=page, limit=limit
    )
    return ParticipatedDiscussionListResponse(
        items=[
            ParticipatedDiscussionItem(
                post=schemas.CommentPostBrief(id=post.id, title=post.title, slug=post.slug),
                my_comment_count=my_count,
                approved_comment_count=approved_count,
                last_activity_at=last_activity,
                subscribed=subscribed,
            )
            for post, my_count, approved_count, last_activity, subscribed in rows
        ],
        **pagination_dict(total, page, limit),
    )


@router.delete("/me/comments/{comment_id}", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_my_comment(
    request: Request,  # noqa: ARG001
    comment_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete one of the reader's own comments (any status).

    Scoped to the caller: another reader's comment (or a missing id) is a 404,
    indistinguishable from a non-existent resource so comment ids are not
    enumerable. Admin delete (DELETE /api/comments/{id}) is unchanged. When the
    comment has replies they are reparented (reader_service.delete_reader_comment) so the
    thread stays coherent.
    """
    try:
        deleted = await reader_service.delete_reader_comment(db, comment_id, current_reader.id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not deleted:
        raise HTTPException(status_code=404, detail="Comment not found")
    return None


@router.patch("/me/comments/{comment_id}", response_model=schemas.CommentPublic)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def edit_my_comment(
    request: Request,  # noqa: ARG001
    comment_id: IdInt,
    edit: ReaderCommentEdit,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Edit one of the reader's own comments (any status).

    Ownership-scoped exactly like delete: another reader's comment (or a
    missing id) is a 404 so comment ids are not enumerable. Only ``content``
    may change (post_id/parent_id/identity are preserved); the body is stored
    raw and re-rendered through the sanitized markdown pipeline, and
    ``edited_at`` is stamped.

    Moderation re-entry (security review): the edit resets approval because it
    replaces public content; the second return value reports whether the
    comment was public before the edit. Re-apply the same verified-reader trust
    tier as comment create — with auto-approve enabled an edited
    comment republishes immediately (consistent with how that tier treats new
    comments), otherwise it waits for a moderator exactly like a fresh comment.
    Approval notifications fire only when the edit genuinely brings the comment
    onto the public surface for the first time: a comment that was already
    approved never left it, so its subscribers were notified on the original
    publication and a mere edit must not re-fan out reply + thread
    notifications.
    """
    updated, was_public = await reader_service.update_reader_comment(db, comment_id, current_reader.id, edit.content)
    if not updated:
        raise HTTPException(status_code=404, detail="Comment not found")
    if (
        not await comment_blocklist.content_is_blocked(db, updated.content)
        and updated.reader_id is not None
        and await reader_service.boolean_setting(
            db, "auto_approve_reader_comments", settings.auto_approve_reader_comments
        )
    ):
        approved = await reader_service.approve_comment(db, updated.id, approved=True)
        if approved is not None:
            if not was_public:
                await _notify_comment_approved(db, approved)
            return approved
    return updated


# Reader notification inbox
# ---------------------------------------------------------------------------


NotificationKind = Literal["new_post", "series_new_part", "reply", "thread_comment", "mention", "reader_comment"]


@router.get("/me/notifications", response_model=NotificationListResponse)
async def list_my_notifications(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    unread: Annotated[bool, Query(description="filter to unread notifications only")] = False,
    kind: Annotated[NotificationKind | None, Query(description="filter to one notification kind")] = None,
):
    """The signed-in reader's durable notification inbox, newest first.

    Unlike the fire-and-forget browser push, these rows are persisted at the
    same dispatch points (new post in a followed series/category, reply to the
    reader's comment, new comment on a followed thread) so a reader can review
    activity they missed. ``unread`` filters to not-yet-read rows; ``kind``
    narrows to one notification source; ``unread`` in the response is the total
    unread count for the badge regardless of the filter. Auth-scoped; the global
    middleware defaults these to no-store.

    """
    items, total = await reader_service.list_reader_notifications(
        db, current_reader.id, page=page, limit=limit, unread_only=unread, kind=kind
    )
    unread_count = await reader_service.unread_notification_count(db, current_reader.id)
    return NotificationListResponse(
        items=[
            NotificationItem(
                id=n.id,
                kind=n.kind,
                title=n.title,
                body=n.body,
                url=n.url,
                read=n.read_at is not None,
                created_at=n.created_at,
            )
            for n in items
        ],
        unread=unread_count,
        **pagination_dict(total, page, limit),
    )


@router.post("/me/notifications/{notification_id}/read", response_model=NotificationItem)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def mark_notification_read(
    request: Request,  # noqa: ARG001
    notification_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Mark one of the reader's notifications read. 404 if not theirs."""
    ok = await reader_service.mark_reader_notification_read(db, current_reader.id, notification_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Notification not found")
    row = await reader_service.get_reader_notification(db, notification_id)
    if row is None:
        # mark_reader_notification_read reported an owned row but it vanished in
        # the same session (concurrent clear); surface 404 instead of an
        # unhandled assert.
        raise HTTPException(status_code=404, detail="Notification not found")
    return NotificationItem(
        id=row.id,
        kind=row.kind,
        title=row.title,
        body=row.body,
        url=row.url,
        read=row.read_at is not None,
        created_at=row.created_at,
    )


@router.delete("/me/notifications/read", response_model=NotificationClearReadResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def clear_read_notifications(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete all already-read notifications for the signed-in reader."""
    deleted = await reader_service.clear_read_reader_notifications(db, current_reader.id)
    return NotificationClearReadResponse(deleted=deleted)


@router.delete("/me/notifications/{notification_id}", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_notification(
    request: Request,  # noqa: ARG001
    notification_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete one of the reader's inbox rows. 404 if not theirs.

    The inbox is durable but consumers had no way to prune it — mark
    read/read-all clear the badge, rows accumulate forever. This removes exactly
    one of the reader's own notifications (reader_id-scoped like every reader
    table), so an unknown or another reader's id is a 404, never a cross-reader
    delete.
    """
    ok = await reader_service.delete_reader_notification(db, current_reader.id, notification_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Notification not found")


@router.post("/me/notifications/read-all", response_model=NotificationReadAllResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def mark_all_notifications_read(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Mark every unread notification read; returns the count updated."""
    updated = await reader_service.mark_all_reader_notifications_read(db, current_reader.id)
    return {"updated": updated}


# Reader notification preferences
# ---------------------------------------------------------------------------


def _notification_prefs_payload(prefs: models.ReaderNotificationPref) -> NotificationPrefs:
    digest_language: Literal["zh", "en"] | None = None
    if prefs.digest_language in ("zh", "en"):
        digest_language = prefs.digest_language
    return NotificationPrefs(
        new_post=prefs.new_post,
        reply=prefs.reply,
        thread_comment=prefs.thread_comment,
        mention=prefs.mention,
        reader_comment=prefs.reader_comment,
        email_new_post=prefs.email_new_post,
        email_reply=prefs.email_reply,
        email_thread_comment=prefs.email_thread_comment,
        email_mention=prefs.email_mention,
        email_weekly_digest=prefs.email_weekly_digest,
        email_monthly_recap=prefs.email_monthly_recap,
        digest_language=digest_language,
    )


@router.put("/me/notification-preferences/digest-language", response_model=NotificationPrefs)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_my_notification_digest_language(
    request: Request,  # noqa: ARG001
    payload: NotificationDigestLanguageUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Set or clear the reader's weekly-digest content-language filter."""
    prefs = await reader_service.set_reader_digest_language(db, current_reader.id, payload.language)
    return _notification_prefs_payload(prefs)


@router.get("/me/notification-preferences", response_model=NotificationPrefs)
async def get_my_notification_prefs(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The signed-in reader's per-kind notification opt-outs, all-on by default.

    Auth-scoped like the inbox; the global middleware defaults these to no-store
    (per-reader data). Materializes an all-on row on first read so the response
    is always the full object.
    """
    prefs = await reader_service.get_reader_notification_prefs(db, current_reader.id)
    return _notification_prefs_payload(prefs)


@router.patch("/me/notification-preferences", response_model=NotificationPrefs)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_my_notification_pref(
    request: Request,  # noqa: ARG001
    payload: NotificationPrefUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle one notification kind for the signed-in reader. 422 on unknown kind.

    A kind turned off stops it at every dispatch point — the reader gets neither
    a durable inbox row nor a browser push for that kind. Returns the full
    updated preferences.
    """
    prefs = await reader_service.set_reader_notification_kind(db, current_reader.id, payload.kind, payload.enabled)
    if prefs is None:
        raise HTTPException(status_code=422, detail=f"Unknown notification kind: {payload.kind}")
    return _notification_prefs_payload(prefs)


@router.put("/me/locale", response_model=ReaderLocaleUpdate)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_my_reader_locale(
    request: Request,  # noqa: ARG001
    payload: ReaderLocaleUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Set the reader's notification-copy language.

    The fan-out picks the reader's durable inbox titles + email copy from this
    stored value (default zh when never set). The UI language switcher calls
    this when a signed-in reader changes their language, so an English reader
    stops receiving 新文章发布 / 系列更新 rows and emails immediately.
    """
    await reader_service.set_reader_locale(db, current_reader.id, payload.locale)
    return payload
