"""Anonymous read-only share page for an explicitly public reading list.

A reader opts a bookmark folder in via PATCH /api/reader/me/bookmarks/folders/
{folder_id}/visibility; the public page lists only publicly-visible posts in
that folder. Private folders, missing folders, and unknown owners all answer
the same 404 so the endpoint cannot be used as an existence oracle.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.core.database import get_db
from app.core.pagination import pagination_dict
from app.infra.limiter import RATE_LIMIT_READ, limiter
from app.schemas import IdInt, PageInt
from app.services import reader as reader_service

router = APIRouter(prefix="/api/reading-lists", tags=["reading-lists"])


class PublicReadingListOwner(BaseModel):
    """Public owner identity shown on the shared list page (never email)."""

    id: int
    display_name: str | None = None
    avatar_url: str | None = None


class PublicReadingListInfo(BaseModel):
    id: int
    name: str


class ReadingListPagination(BaseModel):
    total: int
    page: int
    limit: int
    total_pages: int


class PublicReadingListPage(BaseModel):
    owner: PublicReadingListOwner
    list: PublicReadingListInfo
    items: list[schemas.PostList]
    pagination: ReadingListPagination


@router.get("/{folder_id}", response_model=PublicReadingListPage)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def public_reading_list(
    folder_id: IdInt,
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_READ)
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """One public reading list with its publicly-visible posts, paginated."""
    folder = await reader_service.get_bookmark_folder_by_id(db, folder_id)
    if folder is None or not folder.is_public:
        raise HTTPException(status_code=404, detail="Not found")
    owner = await reader_service.get_reader_public_profile(db, folder.reader_id)
    if owner is None:
        raise HTTPException(status_code=404, detail="Not found")
    posts, total = await reader_service.list_reader_public_bookmarks(
        db, owner.id, page=page, limit=limit, folder_id=folder.id
    )
    return PublicReadingListPage(
        owner=PublicReadingListOwner(
            id=owner.id,
            display_name=owner.display_name,
            avatar_url=owner.avatar_url,
        ),
        list=PublicReadingListInfo(id=folder.id, name=folder.name),
        items=[schemas.PostList.model_validate(post) for post in posts],
        pagination=ReadingListPagination(**pagination_dict(total, page, limit)),
    )
