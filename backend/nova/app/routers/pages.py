"""Static pages: admin-curated content served publicly at /pages/{slug}.

A self-hosted blog is expected to speak for itself — privacy policy, terms,
contact, changelog — but the only static page was a hardcoded ``/about``, so a
site owner needed a code change + redeploy for every such page. This router is
the CMS slice: an admin manager (list/create/update/delete + a ``published``
toggle) and a public read surface.

Public surface (no oracle): an unpublished or unknown slug answers the same
404, so the endpoints cannot enumerate drafts. The public list exposes only
identity (slug + title) so the footer can link published pages without
dumping their bodies, and the public detail returns the full markdown body the
frontend renders through the same pipeline as posts.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.auth import User, get_current_admin
from app.cache import clear_feeds_cache
from app.conditional import conditional_json
from app.database import get_db
from app.limiter import RATE_LIMIT_READ, RATE_LIMIT_WRITE, limiter
from app.schemas import IdInt
from app.services import series as series_service

router = APIRouter(prefix="/api/pages", tags=["pages"])
admin_router = APIRouter(prefix="/api/admin/pages", tags=["pages"])


@router.get("", response_model=list[schemas.PageLink])
async def list_pages(request: Request, db: Annotated[AsyncSession, Depends(get_db)]):
    """Published pages, identity only — the footer/discovery link list."""
    result = await db.execute(
        select(models.Page).where(models.Page.published.is_(True)).order_by(models.Page.title.asc())
    )
    pages = result.scalars().all()
    return conditional_json(
        [schemas.PageLink.model_validate(p).model_dump(mode="json") for p in pages],
        request,
    )


@router.get("/{slug}", response_model=schemas.PagePublic)
async def get_page(request: Request, slug: str, db: Annotated[AsyncSession, Depends(get_db)]):
    """A published page's full body. Unpublished and unknown slugs both 404
    (no-oracle): a draft is indistinguishable from a never-published page."""
    result = await db.execute(select(models.Page).where(models.Page.slug == slug, models.Page.published.is_(True)))
    page = result.scalar_one_or_none()
    if not page:
        # Slug-change redirect: a re-slugged page's old URL points at the
        # canonical target, but only while that target is publicly readable —
        # a hidden/draft target must not leak its slug through the redirect
        # header (same no-oracle 404 as an unknown slug).
        redirect_target = await series_service.resolve_slug_redirect(db, "page", slug)
        if redirect_target:
            visible_target = (
                await db.execute(
                    select(models.Page).where(
                        models.Page.slug == redirect_target,
                        models.Page.published.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if visible_target:
                raise HTTPException(
                    status_code=404,
                    detail="Page not found",
                    headers={"X-Redirect-To": f"/pages/{redirect_target}"},
                )
        raise HTTPException(status_code=404, detail="Page not found")
    return conditional_json(
        schemas.PagePublic.model_validate(page).model_dump(mode="json"),
        request,
    )


@admin_router.get("", response_model=list[schemas.AdminPageDetail])
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_list_pages(
    request: Request,  # noqa: ARG001
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Every page (drafts included) with its body, newest-touched first — the
    manager list. Unlike the public list this includes content so the inline
    editor can start from what is saved (pages are few and admin-only)."""
    result = await db.execute(select(models.Page).order_by(models.Page.updated_at.desc(), models.Page.id.desc()))
    pages = result.scalars().all()
    return pages


@admin_router.post("", response_model=schemas.AdminPageDetail, status_code=status.HTTP_201_CREATED)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_page(
    request: Request,  # noqa: ARG001
    page_in: schemas.PageCreate,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    result = await db.execute(select(models.Page).where(models.Page.slug == page_in.slug))
    existing = result.scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="Slug already in use")
    page = models.Page(**page_in.model_dump())
    db.add(page)
    await series_service.clear_stale_slug_redirect(db, "page", page.slug)
    await db.commit()
    await db.refresh(page)
    # A page write changes what the sitemap must list: the cached
    # sitemap derives from the published page set, so bust just the feed cache.
    clear_feeds_cache()
    return page


@admin_router.patch("/{page_id}", response_model=schemas.AdminPageDetail)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_update_page(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    page_in: schemas.PageUpdate,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    result = await db.execute(select(models.Page).where(models.Page.id == page_id))
    page = result.scalar_one_or_none()
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    data = page_in.model_dump(exclude_unset=True)
    if "slug" in data and data["slug"] is not None and data["slug"] != page.slug:
        clash_result = await db.execute(select(models.Page).where(models.Page.slug == data["slug"]))
        clash = clash_result.scalar_one_or_none()
        if clash:
            raise HTTPException(status_code=409, detail="Slug already in use")
        # Slug-change redirect: the old page URL that was shared/
        # linked keeps pointing at this page after the rename.
        await series_service.record_slug_redirect(db, "page", page.slug, data["slug"])
    for field, value in data.items():
        setattr(page, field, value)
    await db.commit()
    await db.refresh(page)
    # A page write changes what the sitemap must list: the cached
    # sitemap derives from the published page set, so bust just the feed cache.
    clear_feeds_cache()
    return page


@admin_router.delete("/{page_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_page(
    request: Request,  # noqa: ARG001
    page_id: IdInt,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    result = await db.execute(select(models.Page).where(models.Page.id == page_id))
    page = result.scalar_one_or_none()
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    await db.delete(page)
    await db.commit()
    # A page delete removes a sitemap URL — bust the feed cache.
    clear_feeds_cache()
