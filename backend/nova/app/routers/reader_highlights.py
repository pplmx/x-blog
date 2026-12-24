"""Domain routes for the reader_highlights module."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, schemas
from app.core.database import get_db
from app.core.pagination import pagination_dict
from app.infra.limiter import RATE_LIMIT_WRITE
from app.routers._routing import reader_limit
from app.schemas import (
    IdInt,
    PageInt,
)
from app.services import reader as reader_service

router = APIRouter(tags=["reader"])


@router.get("/me/highlights", response_model=schemas.ReaderHighlightListResponse)
async def list_my_highlights(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    post_id: Annotated[IdInt | None, Query(description="Narrow to one post's highlights")] = None,
):
    """The reader's saved passages (newest first), each with its post link.

    Private to the reader (unlike the public_likes axis). Bounded
    paging like the bookmark list so setup/merge calls never load every row.
    Pass ``post_id`` to fetch only one post's passages (the article page does
    this to render in-context highlights without pulling the whole list).
    """
    rows, total = await reader_service.list_reader_highlights(
        db, current_reader.id, page=page, limit=limit, post_id=post_id
    )
    return schemas.ReaderHighlightListResponse(
        items=[schemas.ReaderHighlightItem.from_highlight(hl, post) for hl, post in rows],
        **pagination_dict(total, page, limit),
    )


@router.post("/me/highlights", response_model=schemas.ReaderHighlightItem, status_code=201)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def add_highlight(
    request: Request,  # noqa: ARG001
    payload: schemas.ReaderHighlightCreate,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Save a passage from a public post. Idempotent: 201 on first save, 200
    when the reader already highlighted that exact text on the post.
    """
    post = await reader_service.get_public_post(db, payload.post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    hl, created = await reader_service.add_reader_highlight(
        db, current_reader.id, post.id, payload.text.strip(), payload.note
    )
    response.status_code = 201 if created else 200
    return schemas.ReaderHighlightItem.from_highlight(hl, post)


@router.patch("/me/highlights/{highlight_id}", response_model=schemas.ReaderHighlightItem)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_highlight(
    request: Request,  # noqa: ARG001
    highlight_id: IdInt,
    payload: schemas.ReaderHighlightUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update a highlight's private note and/or public sharing switch (owner-only)."""
    hl = await reader_service.update_reader_highlight(
        db,
        current_reader.id,
        highlight_id,
        note=payload.note,
        note_provided="note" in payload.model_fields_set,
        is_public=payload.is_public,
        public_provided="is_public" in payload.model_fields_set,
    )
    if hl is None:
        raise HTTPException(status_code=404, detail="Highlight not found")
    post = await reader_service.get_post_by_id(db, hl.post_id)
    return schemas.ReaderHighlightItem.from_highlight(hl, post)


@router.delete("/me/highlights/{highlight_id}", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_highlight(
    request: Request,  # noqa: ARG001
    highlight_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete a highlight (owner-only; 204 no-op if absent/not owned)."""
    await reader_service.delete_reader_highlight(db, current_reader.id, highlight_id)
