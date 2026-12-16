"""Admin-only slug redirect management.

Lists automatic and manual slug redirects with search/filter/pagination and
supports creating, editing, toggling, and deleting rows. Every mutation
invalidates public caches and writes an audit-log entry. Validation rejects
invalid slugs, unknown targets, live-slug conflicts, duplicates, redirect
self-loops, cycles, chains, and automatic-row duplicates.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.auth import User, get_current_admin
from app.cache import clear_posts_list_cache
from app.database import get_db
from app.limiter import RATE_LIMIT_READ, RATE_LIMIT_WRITE, limiter
from app.schemas import IdInt, NonNulStr, PageInt
from app.services import audit as audit_service
from app.services import redirects as redirects_service
from app.services.redirects import RedirectConflictError

router = APIRouter(prefix="/api/admin/redirects", tags=["admin"])

RedirectKind = Literal["post", "series", "page"]


def _http_error(exc: ValueError) -> HTTPException:
    if isinstance(exc, RedirectConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


def _redirect_summary(row: models.SlugRedirect) -> str:
    return f"{row.kind} {row.old_slug} -> {row.new_slug} (#{row.id})"


def _metadata(row: models.SlugRedirect, **extra: object) -> dict[str, object]:
    return {
        "kind": row.kind,
        "old_slug": row.old_slug,
        "new_slug": row.new_slug,
        "is_manual": bool(row.is_manual),
        "enabled": bool(row.enabled),
        **extra,
    }


@router.get("", response_model=schemas.SlugRedirectListResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def list_slug_redirects(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    kind: Annotated[RedirectKind | None, Query(description="Filter by redirect kind")] = None,
    q: Annotated[
        NonNulStr | None,
        Query(max_length=200, description="Case-insensitive search over old and new slugs"),
    ] = None,
    target: Annotated[
        NonNulStr | None,
        Query(max_length=200, description="Exact target slug filter"),
    ] = None,
    enabled: Annotated[bool | None, Query(description="Filter by enabled state")] = None,
    is_manual: Annotated[bool | None, Query(description="Filter by manual vs automatic origin")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100, description="Page size (1-100)")] = 20,
):
    rows, total = await redirects_service.list_redirects(
        db,
        kind=kind,
        q=q,
        target=target,
        enabled=enabled,
        is_manual=is_manual,
        page=page,
        limit=limit,
    )
    return schemas.SlugRedirectListResponse(
        items=[schemas.SlugRedirectRead.model_validate(row) for row in rows],
        pagination=schemas.PaginationMeta(
            total=total,
            page=page,
            limit=limit,
            total_pages=(total + limit - 1) // limit if total > 0 else 0,
        ),
    )


@router.get("/{redirect_id}", response_model=schemas.SlugRedirectRead)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_slug_redirect(
    request: Request,  # noqa: ARG001
    redirect_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
):
    row = await redirects_service.get_redirect(db, redirect_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Slug redirect not found")
    return row


@router.post("", response_model=schemas.SlugRedirectRead, status_code=status.HTTP_201_CREATED)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def create_slug_redirect(
    request: Request,  # noqa: ARG001
    payload: schemas.SlugRedirectCreate,
    current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        row = await redirects_service.create_redirect(
            db,
            kind=payload.kind,
            old_slug=payload.old_slug,
            new_slug=payload.new_slug,
            enabled=payload.enabled,
        )
    except ValueError as exc:
        raise _http_error(exc) from exc
    clear_posts_list_cache()
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_SLUG_REDIRECT_CREATE,
        _redirect_summary(row),
        _metadata(row),
    )
    return row


@router.patch("/{redirect_id}", response_model=schemas.SlugRedirectRead)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_slug_redirect(
    request: Request,  # noqa: ARG001
    redirect_id: IdInt,
    payload: schemas.SlugRedirectUpdate,
    current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    row = await redirects_service.get_redirect(db, redirect_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Slug redirect not found")
    previous = _metadata(row)
    try:
        row = await redirects_service.update_redirect(
            db,
            row,
            kind=payload.kind,
            old_slug=payload.old_slug,
            new_slug=payload.new_slug,
            enabled=payload.enabled,
        )
    except ValueError as exc:
        raise _http_error(exc) from exc
    clear_posts_list_cache()
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_SLUG_REDIRECT_UPDATE,
        _redirect_summary(row),
        _metadata(row, previous=previous),
    )
    return row


@router.post("/{redirect_id}/toggle", response_model=schemas.SlugRedirectRead)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def toggle_slug_redirect(
    request: Request,  # noqa: ARG001
    redirect_id: IdInt,
    current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    row = await redirects_service.get_redirect(db, redirect_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Slug redirect not found")
    previous_enabled = bool(row.enabled)
    try:
        row = await redirects_service.toggle_redirect(db, row)
    except ValueError as exc:
        raise _http_error(exc) from exc
    clear_posts_list_cache()
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_SLUG_REDIRECT_TOGGLE,
        _redirect_summary(row),
        _metadata(row, previous_enabled=previous_enabled),
    )
    return row


@router.delete("/{redirect_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_slug_redirect(
    request: Request,  # noqa: ARG001
    redirect_id: IdInt,
    current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    row = await redirects_service.get_redirect(db, redirect_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Slug redirect not found")
    summary = _redirect_summary(row)
    metadata = _metadata(row)
    await redirects_service.delete_redirect(db, row)
    clear_posts_list_cache()
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_SLUG_REDIRECT_DELETE,
        summary,
        metadata,
    )
