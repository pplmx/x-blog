"""Domain routes for the admin_taxonomy module."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.auth import get_current_admin
from app.core.database import get_db
from app.core.exceptions import value_error_status
from app.infra.limiter import (
    RATE_LIMIT_WRITE,
)
from app.routers._routing import admin_limit
from app.routers.admin_schemas import (
    NameRequest,
    TaxonomyMergeRequest,
)
from app.schemas import (
    AdminTaxonomyItem,
    AdminTaxonomyListItem,
    IdInt,
    TaxonomyMergeSummary,
)
from app.services import admin as admin_service
from app.services import audit as audit_service
from app.services import categories as categories_service
from app.services import tags as tags_service

router = APIRouter(tags=["admin"])


@router.get("/categories", response_model=list[AdminTaxonomyListItem])
async def admin_list_categories(
    db: Annotated[AsyncSession, Depends(get_db)], _current_user: Annotated[auth.User, Depends(get_current_admin)]
):
    return await categories_service.list_categories_with_post_counts(db)


@router.post("/categories", response_model=AdminTaxonomyItem)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_category(
    request: Request,  # noqa: ARG001
    body: NameRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.create_category(db, body.name)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e


@router.put("/categories/{category_id}", response_model=AdminTaxonomyItem)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_update_category(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    body: NameRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.update_category(db, category_id, body.name)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e


@router.delete("/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_category(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        await admin_service.delete_category(db, category_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/categories/{category_id}/merge", response_model=TaxonomyMergeSummary)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_merge_category(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    body: TaxonomyMergeRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Merge one duplicate category into another, moving posts and follows."""
    try:
        result = await admin_service.merge_category(db, category_id, body.target_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_CATEGORY_MERGE,
        f"category {result['source_name']} -> {result['target_name']} "
        f"(#{result['source_id']} -> #{result['target_id']})",
        {
            "source_id": result["source_id"],
            "source_name": result["source_name"],
            "target_id": result["target_id"],
            "target_name": result["target_name"],
            "moved_posts": result["moved_posts"],
            "deduplicated_posts": result["deduplicated_posts"],
            "moved_follows": result["moved_follows"],
            "deduplicated_follows": result["deduplicated_follows"],
        },
    )
    return result


@router.get("/tags", response_model=list[AdminTaxonomyListItem])
async def admin_list_tags(
    db: Annotated[AsyncSession, Depends(get_db)], _current_user: Annotated[auth.User, Depends(get_current_admin)]
):
    return await tags_service.list_tags_with_post_counts(db)


@router.post("/tags", response_model=AdminTaxonomyItem)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_tag(
    request: Request,  # noqa: ARG001
    body: NameRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.create_tag(db, body.name)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e


@router.put("/tags/{tag_id}", response_model=AdminTaxonomyItem)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_update_tag(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    body: NameRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.update_tag(db, tag_id, body.name)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e


@router.delete("/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_tag(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        await admin_service.delete_tag(db, tag_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/tags/{tag_id}/merge", response_model=TaxonomyMergeSummary)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_merge_tag(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    body: TaxonomyMergeRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Merge one duplicate tag into another, moving posts and follows."""
    try:
        result = await admin_service.merge_tag(db, tag_id, body.target_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_TAG_MERGE,
        f"tag {result['source_name']} -> {result['target_name']} (#{result['source_id']} -> #{result['target_id']})",
        {
            "source_id": result["source_id"],
            "source_name": result["source_name"],
            "target_id": result["target_id"],
            "target_name": result["target_name"],
            "moved_posts": result["moved_posts"],
            "deduplicated_posts": result["deduplicated_posts"],
            "moved_follows": result["moved_follows"],
            "deduplicated_follows": result["deduplicated_follows"],
        },
    )
    return result
