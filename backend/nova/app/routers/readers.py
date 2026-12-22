"""Public reader profile endpoint.

Reader-attributed comments serialize a verified reader profile
(id + display_name) on every public comment, but that identity was inert — the
display name was not clickable. This router gives a reader a public homepage:
GET /api/readers/{id} returns their public profile (display_name, join-date)
and their approved comments on publicly-visible posts, paginated. Deliberately
NO auth (public surface) and NO email (PII — same contract as
CommentReaderProfile).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, schemas
from app.core.database import get_db
from app.core.pagination import pagination_dict
from app.infra.limiter import RATE_LIMIT_READ, limiter
from app.schemas import PageInt
from app.services import reader as reader_service

router = APIRouter(prefix="/api/readers", tags=["readers"])


def _naive(dt: datetime | None) -> datetime | None:
    """Normalize an aware DB timestamp to naive UTC (the naive-UTC wire
    contract, matching the components that emit CommentPublic.created_at)."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


class ReaderPublicProfile(BaseModel):
    """The public face of a reader account (never the email — PII)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    display_name: str | None = None
    # Reader-written "about me" — plain text, it is their own
    # public self-description by definition, so it is intentionally public.
    bio: str | None = None
    # Profile picture — a public image URL, never PII.
    avatar_url: str | None = None
    # Opt-in public "Liked posts" tab: carrying the flag
    # on the profile lets the page render the tab only when the reader chose
    # to publish their likes (its likes endpoint 404s otherwise — no oracle
    # about what they like or why a tab is absent).
    public_likes: bool = False
    # Opt-in public "Saved posts" tab: the profile page
    # renders the tab only when the reader chose to publish their bookmarks
    # (the endpoint 404s otherwise — same no-oracle stance as public_likes).
    public_bookmarks: bool = False
    # Reader-to-reader follow: how many readers follow
    # this one — public, like an author-follow count. ``is_following`` is the
    # SIGNED-IN caller's own stance (false for guests / a caller not following),
    # so the profile header can render a Follow/Following button.
    follower_count: int = 0
    is_following: bool = False
    # Reader-block stance: whether the SIGNED-IN caller
    # has blocked this reader (false for guests / a caller who hasn't). Only
    # the caller's own block status — never the target's, never an inbox
    # graph — so the profile header can render a Block/Unblock toggle with the
    # same seeded-by-payload pattern as is_following.
    is_blocked: bool = False
    created_at: datetime | None = None

    @field_validator("created_at", mode="before")
    @classmethod
    def _normalize(cls, value: object) -> object:
        if isinstance(value, datetime):
            return _naive(value)
        return value


class ProfileCommentItem(schemas.CommentPublic):
    """A comment on the profile page plus the post it was left on, for
    navigation back (mirrors ReaderCommentItem in reader.py — the comment list
    is a comment history, and a post-less item is a dead-end)."""

    post: schemas.CommentPostBrief | None = None


class ReaderProfilePagination(BaseModel):
    total: int
    page: int
    limit: int
    total_pages: int


class ReaderProfilePage(BaseModel):
    profile: ReaderPublicProfile
    items: list[ProfileCommentItem]
    pagination: ReaderProfilePagination


class ReaderMentionSuggestion(BaseModel):
    """One '@'-mention picker suggestion — public identity only (never email)."""

    id: int
    display_name: str
    avatar_url: str | None = None


class PublicReadingListSummary(BaseModel):
    """A reader's published reading list (folder) and its public post count."""

    id: int
    name: str
    count: int = 0


class PublicReadingListsResponse(BaseModel):
    items: list[PublicReadingListSummary]
    total: int


@router.get("/suggest", response_model=list[ReaderMentionSuggestion])
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def suggest_mention_readers(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_READ)
    db: Annotated[AsyncSession, Depends(get_db)],
    query: Annotated[str, Query(max_length=50)] = "",
):
    """Reader suggestions for the comment box's '@' picker.

    Declared before ``/{reader_id}`` so "suggest" is never parsed as an id.
    Public like the profile: id + display name + avatar, never the email. An
    empty query returns the first few named active readers so a bare '@' still
    has something to show.
    """
    rows = await reader_service.suggest_mention_readers(db, query)
    return [ReaderMentionSuggestion(**row) for row in rows]


@router.get("/{reader_id}", response_model=ReaderProfilePage)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def reader_profile(
    reader_id: Annotated[int, Path(ge=1)],
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_READ)
    current_reader: Annotated[auth.ReaderAccount | None, Depends(auth.get_optional_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """A reader's public homepage: display name, join date, and their approved
    comments on publicly-visible posts.

    Unknown reader -> 404 (a profile is only reachable by id that a comment
    actually carried, so a missing id is a broken link, not an empty page).
    The optional auth resolution is what lets the header render the caller's
    own Follow/Following state while the page stays fully public.
    """
    reader = await reader_service.get_reader_public_profile(db, reader_id)
    if reader is None:
        raise HTTPException(status_code=404, detail="Reader not found")

    comments, total = await reader_service.list_reader_public_comments(db, reader_id, page=page, limit=limit)
    items = []
    for c in comments:
        base = schemas.CommentPublic.model_validate(c).model_dump()
        post = c.post  # joinedload in list_reader_public_comments
        items.append(
            ProfileCommentItem(
                **base,
                post=(schemas.CommentPostBrief(id=post.id, title=post.title, slug=post.slug) if post else None),
            )
        )
    profile_data = ReaderPublicProfile.model_validate(reader).model_dump()
    profile_data["follower_count"] = await reader_service.count_reader_followers(db, reader_id)
    profile_data["is_following"] = current_reader is not None and await reader_service.is_following_reader(
        db, current_reader.id, reader_id
    )
    profile_data["is_blocked"] = (
        current_reader is not None
        and await reader_service.get_reader_block(db, current_reader.id, reader_id) is not None
    )
    return ReaderProfilePage(
        profile=ReaderPublicProfile(**profile_data),
        items=items,
        pagination=ReaderProfilePagination(**pagination_dict(total, page, limit)),
    )


@router.get("/{reader_id}/likes", response_model=schemas.PostListResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def reader_public_likes(
    reader_id: Annotated[int, Path(ge=1)],
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_READ)
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """A reader's liked posts, when they opted to publish them.

    The first reader-to-reader discovery surface: the profile page renders a
    "Liked posts" tab off this when ReaderPublicProfile.public_likes is true.
    Reuses the /me/likes listing (publicly-visible posts only, newest like
    first) but scoped to WWW (no auth). Opt-out = 404 for both unknown readers
    AND readers who didn't opt in — one indistinguishable answer, so the
    endpoint is not an oracle for "does this reader exist" or "what do they
    like" (same non-leak stance as the profile's missing-reader 404).
    """
    reader = await reader_service.get_reader_public_profile(db, reader_id)
    if reader is None or not reader.public_likes:
        raise HTTPException(status_code=404, detail="Not found")
    posts, total = await reader_service.list_reader_post_likes(db, reader_id, page=page, limit=limit)
    return schemas.PostListResponse.model_validate(
        {
            "items": [schemas.PostList.model_validate(p) for p in posts],
            "pagination": pagination_dict(total, page, limit),
        }
    )


@router.get("/{reader_id}/bookmarks", response_model=schemas.PostListResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def reader_public_bookmarks(
    reader_id: Annotated[int, Path(ge=1)],
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_READ)
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """A reader's saved posts, when they opted to publish them.

    The curated-reading counterpart to the liked-posts discovery surface: the
    profile page renders a "Saved posts" tab off this when
    ReaderPublicProfile.public_bookmarks is true. Bookmarks are an INTENTIONAL
    signal (a deliberate save — unlike passively auto-recorded reading
    history, which the private /history stays), so publishing them is
    privacy-clean when default off. Lists publicly-visible posts only (never a
    draft/scheduled post on a read path), newest save first. Opt-out = 404 for
    both unknown readers AND readers who didn't opt in — one indistinguishable
    answer (same non-leak stance as the likes endpoint).
    """
    reader = await reader_service.get_reader_public_profile(db, reader_id)
    if reader is None or not reader.public_bookmarks:
        raise HTTPException(status_code=404, detail="Not found")
    posts, total = await reader_service.list_reader_public_bookmarks(db, reader_id, page=page, limit=limit)
    return schemas.PostListResponse.model_validate(
        {
            "items": [schemas.PostList.model_validate(p) for p in posts],
            "pagination": pagination_dict(total, page, limit),
        }
    )


@router.get("/{reader_id}/lists", response_model=PublicReadingListsResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def reader_public_lists(
    reader_id: Annotated[int, Path(ge=1)],
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_READ)
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """A reader's explicitly published reading-list folders.

    Each folder has its own default-off public flag; only public folders are
    listed, and ``count`` excludes drafts/scheduled posts. Unknown readers 404
    like their profile; a known reader with no public folders returns an empty
    list.
    """
    reader = await reader_service.get_reader_public_profile(db, reader_id)
    if reader is None:
        raise HTTPException(status_code=404, detail="Reader not found")
    folders = await reader_service.list_public_bookmark_folders(db, reader_id)
    return PublicReadingListsResponse(
        items=[PublicReadingListSummary(id=folder.id, name=folder.name, count=count) for folder, count in folders],
        total=len(folders),
    )
