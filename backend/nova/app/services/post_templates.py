"""Reusable post-template CRUD and explicit-confirmation apply logic.

Templates are editorial scaffolding, never posts: nothing here publishes or
creates a post, and applying to an existing post requires an explicit list of
fields so no existing value is replaced silently. Taxonomy defaults are stored
as natural keys and resolved to current ids on read/apply.
"""

from __future__ import annotations

import json
import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.content.post_templates import TEMPLATE_APPLY_FIELDS, TemplateApplyField
from app.core.exceptions import AppException, ErrorCode
from app.infra.cache import clear_upload_refs_cache
from app.services import admin as admin_service

logger = logging.getLogger(__name__)


def _availability(template: models.PostTemplate) -> list[TemplateApplyField]:
    """Template fields that actually carry a value to apply."""
    available: list[TemplateApplyField] = ["body"]
    if template.title:
        available.append("title")
    if template.slug:
        available.append("slug")
    if template.category_name:
        available.append("category")
    if template.tags:
        available.append("tags")
    if template.series_slug:
        available.append("series")
    return [field for field in TEMPLATE_APPLY_FIELDS if field in available]


async def _validate_taxonomy_references(db: AsyncSession, data: schemas.PostTemplateCreate) -> None:
    """Reject template taxonomy defaults that do not resolve to existing rows."""
    if data.category_name:
        category = (
            await db.execute(select(models.Category).where(models.Category.name == data.category_name))
        ).scalar_one_or_none()
        if category is None:
            raise ValueError(f"Category '{data.category_name}' not found")
    if data.tags:
        found = set((await db.execute(select(models.Tag.name).where(models.Tag.name.in_(data.tags)))).scalars().all())
        missing = [name for name in data.tags if name not in found]
        if missing:
            raise ValueError(f"Tag(s) not found: {', '.join(missing)}")
    if data.series_slug:
        series = (
            await db.execute(select(models.Series).where(models.Series.slug == data.series_slug))
        ).scalar_one_or_none()
        if series is None:
            raise ValueError(f"Series '{data.series_slug}' not found")


async def _duplicate_name(db: AsyncSession, name: str, *, exclude_id: int | None = None) -> None:
    stmt = select(models.PostTemplate.id).where(models.PostTemplate.name == name)
    if exclude_id is not None:
        stmt = stmt.where(models.PostTemplate.id != exclude_id)
    if (await db.execute(stmt)).first() is not None:
        raise AppException(
            ErrorCode.DUPLICATE_NAME,
            f"Post template with name '{name}' already exists",
            status_code=409,
        )


async def list_templates(db: AsyncSession) -> list[models.PostTemplate]:
    return list((await db.execute(select(models.PostTemplate).order_by(models.PostTemplate.name))).scalars().all())


async def get_template(db: AsyncSession, template_id: int) -> models.PostTemplate | None:
    return await db.get(models.PostTemplate, template_id)


async def create_template(db: AsyncSession, data: schemas.PostTemplateCreate) -> models.PostTemplate:
    await _validate_taxonomy_references(db, data)
    await _duplicate_name(db, data.name)
    template = models.PostTemplate(
        name=data.name,
        description=data.description,
        title=data.title,
        slug=data.slug,
        body=data.body,
        category_name=data.category_name,
        tags_json=json.dumps(data.tags, ensure_ascii=False),
        series_slug=data.series_slug,
    )
    db.add(template)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise AppException(
            ErrorCode.DUPLICATE_NAME,
            f"Post template with name '{data.name}' already exists",
            status_code=409,
        ) from exc
    await db.refresh(template)
    clear_upload_refs_cache()
    return template


async def update_template(db: AsyncSession, template_id: int, data: schemas.PostTemplateCreate) -> models.PostTemplate:
    template = await get_template(db, template_id)
    if template is None:
        raise AppException(ErrorCode.NOT_FOUND, "Post template not found", status_code=404)
    await _validate_taxonomy_references(db, data)
    await _duplicate_name(db, data.name, exclude_id=template_id)
    template.name = data.name
    template.description = data.description
    template.title = data.title
    template.slug = data.slug
    template.body = data.body
    template.category_name = data.category_name
    template.tags_json = json.dumps(data.tags, ensure_ascii=False)
    template.series_slug = data.series_slug
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise AppException(
            ErrorCode.DUPLICATE_NAME,
            f"Post template with name '{data.name}' already exists",
            status_code=409,
        ) from exc
    await db.refresh(template)
    clear_upload_refs_cache()
    return template


async def delete_template(db: AsyncSession, template_id: int) -> bool:
    template = await get_template(db, template_id)
    if template is None:
        return False
    await db.delete(template)
    await db.commit()
    clear_upload_refs_cache()
    return True


async def _resolve_taxonomy(
    db: AsyncSession,
    template: models.PostTemplate,
    fields: list[TemplateApplyField],
) -> tuple[int | None, list[int], int | None]:
    """Resolve template natural keys for the requested taxonomy fields only."""
    category_id: int | None = None
    if "category" in fields and template.category_name:
        category = (
            await db.execute(select(models.Category).where(models.Category.name == template.category_name))
        ).scalar_one_or_none()
        if category is None:
            raise ValueError(f"Category '{template.category_name}' not found")
        category_id = category.id

    tag_ids: list[int] = []
    if "tags" in fields and template.tags:
        tag_names = template.tags
        rows = (await db.execute(select(models.Tag.id, models.Tag.name).where(models.Tag.name.in_(tag_names)))).all()
        by_name = {name: tag_id for tag_id, name in rows}
        missing = [name for name in tag_names if name not in by_name]
        if missing:
            raise ValueError(f"Tag(s) not found: {', '.join(missing)}")
        tag_ids = [by_name[name] for name in tag_names]

    series_id: int | None = None
    if "series" in fields and template.series_slug:
        series = (
            await db.execute(select(models.Series).where(models.Series.slug == template.series_slug))
        ).scalar_one_or_none()
        if series is None:
            raise ValueError(f"Series '{template.series_slug}' not found")
        series_id = series.id
    return category_id, tag_ids, series_id


async def apply_template(
    db: AsyncSession,
    template_id: int,
    request: schemas.PostTemplateApplyRequest,
) -> schemas.PostTemplateApplyResponse:
    """Resolve new-post defaults or apply explicitly confirmed fields to a post.

    With no ``post_id`` this is read-only and returns the template's defaults
    (taxonomy natural keys resolved to current ids). With a ``post_id`` the
    caller must explicitly list ``fields``; only those fields replace the
    post's values and ``published`` is never touched.
    """
    template = await get_template(db, template_id)
    if template is None:
        raise AppException(ErrorCode.NOT_FOUND, "Post template not found", status_code=404)
    available = _availability(template)

    if request.post_id is None:
        if request.fields is not None:
            unavailable = [field for field in request.fields if field not in available]
            if unavailable:
                raise ValueError(f"Template does not define field(s): {', '.join(unavailable)}")
            chosen = [field for field in available if field in request.fields]
        else:
            chosen = available
        category_id, tag_ids, series_id = await _resolve_taxonomy(db, template, chosen)
        return schemas.PostTemplateApplyResponse(
            template_id=template.id,
            post_id=None,
            applied_fields=chosen,
            title=template.title if "title" in chosen else None,
            slug=template.slug if "slug" in chosen else None,
            body=template.body if "body" in chosen else None,
            category_name=template.category_name if "category" in chosen else None,
            category_id=category_id,
            tags=list(template.tags) if "tags" in chosen else [],
            tag_ids=tag_ids,
            series_slug=template.series_slug if "series" in chosen else None,
            series_id=series_id,
        )

    if not request.fields:
        raise ValueError("fields is required when applying a template to an existing post")
    unavailable = [field for field in request.fields if field not in available]
    if unavailable:
        raise ValueError(f"Template does not define field(s): {', '.join(unavailable)}")
    requested = set(request.fields)
    chosen = [field for field in TEMPLATE_APPLY_FIELDS if field in requested]
    category_id, tag_ids, series_id = await _resolve_taxonomy(db, template, chosen)
    payload: dict[str, object] = {}
    if "title" in chosen:
        payload["title"] = template.title
    if "slug" in chosen:
        payload["slug"] = template.slug
    if "body" in chosen:
        payload["content"] = template.body
    if "category" in chosen:
        payload["category_id"] = category_id
    if "tags" in chosen:
        payload["tag_ids"] = tag_ids
    if "series" in chosen:
        payload["series_id"] = series_id

    await admin_service.update_post(db, request.post_id, payload, logger)
    return schemas.PostTemplateApplyResponse(
        template_id=template.id,
        post_id=request.post_id,
        applied_fields=chosen,
        title=template.title if "title" in chosen else None,
        slug=template.slug if "slug" in chosen else None,
        body=template.body if "body" in chosen else None,
        category_name=template.category_name if "category" in chosen else None,
        category_id=category_id,
        tags=list(template.tags) if "tags" in chosen else [],
        tag_ids=tag_ids,
        series_slug=template.series_slug if "series" in chosen else None,
        series_id=series_id,
    )
