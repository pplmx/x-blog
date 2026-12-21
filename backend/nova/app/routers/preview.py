from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_PREVIEW_OPEN, limiter, preview_open_rate_key
from app.routers import upload as upload_module
from app.services import page_preview as page_preview_service
from app.services import post_preview as post_preview_service

router = APIRouter(prefix="/api/preview", tags=["preview"])


@router.get("/pages/{token}", response_model=schemas.PagePublic)
@limiter.limit(f"{RATE_LIMIT_PREVIEW_OPEN}/minute", key_func=preview_open_rate_key)
async def get_preview_page(
    request: Request,  # noqa: ARG001
    token: Annotated[str, Path(min_length=1, max_length=4096)],
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Render a draft static page through a read-only preview token."""
    page = await page_preview_service.resolve_preview_link(db, token)
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preview not found")

    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "no-referrer"
    detail = schemas.PagePublic.model_validate(page)
    detail.image_metadata = upload_module.image_metadata_for_content(page.content)
    return detail


@router.get("/posts/{token}", response_model=schemas.Post)
@limiter.limit(f"{RATE_LIMIT_PREVIEW_OPEN}/minute", key_func=preview_open_rate_key)
async def get_preview_post(
    request: Request,  # noqa: ARG001
    token: Annotated[str, Path(min_length=1, max_length=4096)],
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Render a draft/scheduled post through a read-only preview token.

    Every failure mode — expired, tampered, revoked, deleted, published,
    creator credential/role change, or a status transition since minting — is
    the same 404 so callers cannot use this endpoint as a post-existence
    oracle. The limiter keys by the token hash before any DB lookup.
    """
    post = await post_preview_service.resolve_preview_link(db, token)
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preview not found")

    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "no-referrer"
    detail = schemas.Post.model_validate(post)
    detail.image_metadata = upload_module.image_metadata_for_content(post.content)
    return detail
