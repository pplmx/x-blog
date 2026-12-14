from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, schemas
from app.database import get_db
from app.services import posts as posts_service

router = APIRouter(prefix="/api/preview", tags=["preview"])


@router.get("/posts/{token}", response_model=schemas.Post)
async def get_preview_post(
    token: Annotated[str, Path(min_length=1, max_length=4096)],
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Render a draft/scheduled post through a read-only preview token.

    Every failure mode — expired, tampered, deleted, published, or a status
    transition since minting — is the same 404 so callers cannot use this
    endpoint as a post-existence oracle.
    """
    decoded = auth.decode_post_preview_token(token)
    if decoded is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preview not found")

    post_id, token_status = decoded
    post = await posts_service.get_post(db, post_id)
    if post is None or posts_service.post_status(post) != token_status:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preview not found")

    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "no-referrer"
    return post
