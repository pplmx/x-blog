"""Anonymous read-only share endpoint for public reader highlights.

Only explicitly-public highlights on publicly-visible posts resolve; private
and absent rows return the same 404 (no existence oracle). The private note is
never part of this contract — only the quoted passage, post link metadata and
the sharer's public identity.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_READ, limiter
from app.services import reader as reader_service

router = APIRouter(prefix="/api/highlights", tags=["highlights"])


@router.get("/{highlight_id}", response_model=schemas.PublicReaderHighlight)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def public_highlight(
    highlight_id: Annotated[int, Path(ge=1)],
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_READ)
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Public read-only view of an explicitly shared highlight (no auth)."""
    row = await reader_service.get_public_reader_highlight(db, highlight_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Highlight not found")
    hl, post, reader = row
    return schemas.PublicReaderHighlight(
        id=hl.id,
        text=hl.text,
        created_at=hl.created_at,
        post=schemas.ReaderHighlightPost(id=post.id, slug=post.slug, title=post.title),
        reader=schemas.PublicHighlightReader(
            id=reader.id,
            display_name=reader.display_name,
            avatar_url=reader.avatar_url,
        ),
    )
