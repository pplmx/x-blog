"""Admin-only audit log API: paginated, filterable, newest-first."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.auth import User, get_current_admin
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_READ, limiter
from app.schemas import IdInt, NonNulStr, PageInt
from app.services import audit as audit_service

router = APIRouter(prefix="/api/admin/audit-logs", tags=["admin"])


@router.get("", response_model=schemas.AuditLogListResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def list_audit_logs(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    action: Annotated[NonNulStr | None, Query(max_length=80, description="Exact action key filter")] = None,
    target: Annotated[
        NonNulStr | None,
        Query(max_length=200, description="Case-insensitive substring filter on target summary"),
    ] = None,
    actor_id: Annotated[IdInt | None, Query(description="Filter by actor admin user id")] = None,
    actor: Annotated[IdInt | None, Query(description="Alias for actor_id")] = None,
    date_from: Annotated[
        str | None,
        Query(max_length=40, description="ISO date filter: created_at >= date_from"),
    ] = None,
    date_to: Annotated[
        str | None,
        Query(max_length=40, description="ISO date filter: created_at <= date_to (bare date includes the whole day)"),
    ] = None,
    page: PageInt = 1,
    limit: Annotated[int | None, Query(ge=1, le=100, description="Page size (1-100)")] = None,
    page_size: Annotated[int | None, Query(ge=1, le=100, description="Alias for limit")] = None,
):
    """List audit events newest-first with exact pagination and filters."""
    effective_limit = limit if limit is not None else (page_size if page_size is not None else 20)
    return await audit_service.list_audit_logs(
        db,
        action=action,
        target=target,
        actor_id=actor_id if actor_id is not None else actor,
        date_from=date_from,
        date_to=date_to,
        page=page,
        limit=effective_limit,
    )


@router.get("/export", response_model=schemas.AuditLogExportResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def export_audit_logs(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    action: Annotated[NonNulStr | None, Query(max_length=80, description="Exact action key filter")] = None,
    target: Annotated[
        NonNulStr | None,
        Query(max_length=200, description="Case-insensitive substring filter on target summary"),
    ] = None,
    actor_id: Annotated[IdInt | None, Query(description="Filter by actor admin user id")] = None,
    actor: Annotated[IdInt | None, Query(description="Alias for actor_id")] = None,
    date_from: Annotated[
        str | None,
        Query(max_length=40, description="ISO date filter: created_at >= date_from"),
    ] = None,
    date_to: Annotated[
        str | None,
        Query(max_length=40, description="ISO date filter: created_at <= date_to (bare date includes the whole day)"),
    ] = None,
):
    """Export filtered audit events newest-first as a bounded JSON payload."""
    return await audit_service.export_audit_logs(
        db,
        action=action,
        target=target,
        actor_id=actor_id if actor_id is not None else actor,
        date_from=date_from,
        date_to=date_to,
    )
