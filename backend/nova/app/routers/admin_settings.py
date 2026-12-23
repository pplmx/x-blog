"""Domain routes for the admin_settings module."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.auth import get_current_admin, get_current_superuser
from app.core.config import settings
from app.core.database import get_db
from app.infra.limiter import (
    RATE_LIMIT_WRITE,
)
from app.routers._routing import admin_limit
from app.routers.admin_schemas import (
    AdminDigestSendResponse,
    AdminReaderListResponse,
    AdminReaderStatusResponse,
    AdminReaderSummary,
    CommentBlockRule,
    CommentBlockRuleCreate,
    CommentBlockRuleListResponse,
    SettingRead,
    SettingUpdate,
)
from app.schemas import (
    IdInt,
    NonNulStr,
    PageInt,
)
from app.services import admin as admin_service
from app.services import audit as audit_service
from app.services import comment_blocklist as comment_blocklist_service

router = APIRouter(tags=["admin"])


async def _effective_boolean_setting(db: AsyncSession, key: str, env_default: bool) -> bool:
    return await admin_service.boolean_setting(db, key, env_default)


@router.get("/comment-block-rules", response_model=CommentBlockRuleListResponse)
async def admin_list_comment_block_rules(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """List every comment spam block rule (admin only)."""
    rules = await comment_blocklist_service.list_rules(db)
    return CommentBlockRuleListResponse(items=rules, total=len(rules))


@router.get("/comment-block-rules/{rule_id}", response_model=CommentBlockRule)
async def admin_get_comment_block_rule(
    rule_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Read one comment spam block rule (admin only)."""
    rule = await comment_blocklist_service.get_rule(db, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Block rule not found")
    return rule


@router.post(
    "/comment-block-rules",
    response_model=CommentBlockRule,
    status_code=status.HTTP_201_CREATED,
)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_comment_block_rule(
    request: Request,  # noqa: ARG001
    body: CommentBlockRuleCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Add a keyword/domain rule; duplicates 409, invalid values 422."""
    try:
        return await comment_blocklist_service.create_rule(db, body.kind, body.value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/comment-block-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_comment_block_rule(
    request: Request,  # noqa: ARG001
    rule_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Remove a comment spam block rule (admin only)."""
    if not await comment_blocklist_service.delete_rule(db, rule_id):
        raise HTTPException(status_code=404, detail="Block rule not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/settings/{key}", response_model=SettingRead)
async def get_site_setting_ep(
    key: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Read a runtime site setting (admin only). Unknown keys are 404."""
    if key not in admin_service.KNOWN_BOOLEAN_SETTINGS:
        raise HTTPException(status_code=404, detail="Unknown setting")
    effective = await _effective_boolean_setting(db, key, settings.auto_approve_reader_comments)
    return SettingRead(key=key, value="true" if effective else "false")


@router.put("/settings/{key}", response_model=SettingRead)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def put_site_setting_ep(
    request: Request,  # noqa: ARG001
    key: str,
    body: SettingUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Persist a runtime site setting (admin only). Unknown keys / bad values 404/422."""
    if key not in admin_service.KNOWN_BOOLEAN_SETTINGS:
        raise HTTPException(status_code=404, detail="Unknown setting")
    try:
        canonical = admin_service.canonical_boolean_setting(key, body.value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    existing = await admin_service.get_site_setting(db, key)
    previous = existing.value if existing is not None else None
    await admin_service.upsert_site_setting(db, key, canonical)
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_SITE_SETTING_UPDATE,
        key,
        {"key": key, "previous": previous, "value": canonical},
    )
    return SettingRead(key=key, value=canonical)


# ---------------------------------------------------------------------------
# Reader account moderation
# ---------------------------------------------------------------------------


@router.get("/readers", response_model=AdminReaderListResponse)
async def admin_list_readers(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    q: Annotated[NonNulStr | None, Query(description="Search email / display name")] = None,
):
    """List registered reader accounts with moderation aggregates (admin only).

    Any admin role (superuser or editor) may view readers — this is a
    moderation responsibility like the comment queue, not the superuser-only
    admin-users provisioning surface.
    """
    data = await admin_service.list_readers(db, page, limit, q)
    data["items"] = [AdminReaderSummary(**item) for item in data["items"]]
    return data


@router.post("/readers/{reader_id}/deactivate", response_model=AdminReaderStatusResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_deactivate_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Deactivate a reader account (admin only).

    Sets is_active=False and bumps token_version so every previously issued
    JWT dies immediately; the account can no longer sign in. Old tokens are
    rejected by get_current_reader and resolve to anonymous in optional-reader
    endpoints, so the trust-tier auto-approve path cannot be gamed
    through a deactivated account. Idempotent: an already-inactive reader is
    not re-bumped.
    """
    reader = await admin_service.deactivate_reader(db, reader_id)
    return AdminReaderStatusResponse(
        id=reader.id,
        email=reader.email,
        is_active=False,
        last_login_at=reader.last_login_at,
    )


@router.post("/readers/{reader_id}/activate", response_model=AdminReaderStatusResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_activate_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Reactivate a deactivated reader account (admin only).

    The account can sign in again; token_version stays bumped from the
    deactivation, so the reader must obtain a fresh token (old ones remain
    revoked).
    """
    reader = await admin_service.activate_reader(db, reader_id)
    return AdminReaderStatusResponse(
        id=reader.id,
        email=reader.email,
        is_active=True,
        last_login_at=reader.last_login_at,
    )


@router.post("/digests/send-weekly", response_model=AdminDigestSendResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_send_weekly_digest(
    request: Request,  # noqa: ARG001
    _current_user: Annotated[auth.User, Depends(get_current_superuser)],
    db: Annotated[AsyncSession, Depends(get_db)],
    dry_run: Annotated[
        bool, Query(description="Build + report without sending mail or stamping digest_sent_at")
    ] = False,
):
    """Trigger the weekly email digest job on demand.

    Emails every reader who opted into the weekly digest; superuser-only
    because it is a broadcast. ``?dry_run=true`` reports exactly who/what would
    go out without delivering anything — the operator and e2e/verification
    lever. Returned summary: readers, emails_sent, posts, skipped, reason.
    """
    from app.services.digest import send_weekly_digest

    return await send_weekly_digest(db, dry_run=dry_run)
