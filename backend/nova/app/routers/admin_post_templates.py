"""Admin CRUD + apply endpoints for reusable post templates.

Any admin role (superuser or editor) may manage templates, matching the post
editor's authoring authorization. Create/update/delete record audit events
after the write commits; applied templates never publish a post and never
appear on a public route.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, schemas
from app.auth import get_current_admin
from app.core.database import get_db
from app.core.exceptions import AppException
from app.infra.limiter import RATE_LIMIT_WRITE, limiter
from app.schemas import IdInt
from app.services import audit as audit_service
from app.services import post_templates as template_service

router = APIRouter(prefix="/api/admin/post-templates", tags=["admin"])


@router.get("", response_model=list[schemas.PostTemplateRead])
async def admin_list_post_templates(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    return await template_service.list_templates(db)


@router.get("/{template_id}", response_model=schemas.PostTemplateRead)
async def admin_get_post_template(
    template_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    template = await template_service.get_template(db, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Post template not found")
    return template


@router.post("", response_model=schemas.PostTemplateRead, status_code=status.HTTP_201_CREATED)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_post_template(
    request: Request,  # noqa: ARG001
    body: schemas.PostTemplateCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        template = await template_service.create_template(db, body)
    except AppException as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_POST_TEMPLATE_CREATE,
        f"post template {template.name} (#{template.id})",
        {"template_id": template.id, "name": template.name},
    )
    return template


@router.put("/{template_id}", response_model=schemas.PostTemplateRead)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_update_post_template(
    request: Request,  # noqa: ARG001
    template_id: IdInt,
    body: schemas.PostTemplateCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        template = await template_service.update_template(db, template_id, body)
    except AppException as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_POST_TEMPLATE_UPDATE,
        f"post template {template.name} (#{template.id})",
        {"template_id": template.id, "name": template.name},
    )
    return template


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_post_template(
    request: Request,  # noqa: ARG001
    template_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    template = await template_service.get_template(db, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Post template not found")
    name = template.name
    if not await template_service.delete_template(db, template_id):
        raise HTTPException(status_code=404, detail="Post template not found")
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_POST_TEMPLATE_DELETE,
        f"post template {name} (#{template_id})",
        {"template_id": template_id, "name": name},
    )


@router.post("/{template_id}/apply", response_model=schemas.PostTemplateApplyResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_apply_post_template(
    request: Request,  # noqa: ARG001
    template_id: IdInt,
    body: schemas.PostTemplateApplyRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Resolve defaults or apply explicitly confirmed fields (never publishes)."""
    try:
        return await template_service.apply_template(db, template_id, body)
    except AppException as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
