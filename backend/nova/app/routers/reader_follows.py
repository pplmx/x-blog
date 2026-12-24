"""Domain routes for the reader_follows module."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_WRITE
from app.routers._routing import reader_limit
from app.routers.reader_schemas import (
    AuthorFollowNotifyUpdate,
    AuthorFollowResponse,
    BlockedReaderItem,
    BlockedReaderListResponse,
    CategoryFollowNotifyUpdate,
    CategoryFollowResponse,
    FollowedAuthorItem,
    FollowedAuthorListResponse,
    FollowedCategoryItem,
    FollowedCategoryListResponse,
    FollowedReaderItem,
    FollowedReaderListResponse,
    FollowedSeriesItem,
    FollowedSeriesListResponse,
    FollowedTagItem,
    FollowedTagListResponse,
    ReaderFollowResponse,
    SeriesFollowNotifyUpdate,
    SeriesFollowResponse,
    SeriesProgressResponse,
    TagFollowNotifyUpdate,
    TagFollowResponse,
)
from app.schemas import (
    IdInt,
)
from app.services import reader as reader_service

router = APIRouter(tags=["reader"])


@router.get("/me/series-follows", response_model=FollowedSeriesListResponse)
async def list_series_follows(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The series the reader follows, with per-follow notification state."""
    follows = await reader_service.list_reader_series_follows(db, current_reader.id)
    series_list = [f.series for f in follows if f.series is not None]
    progress_by_slug = await reader_service.reader_followed_series_progress(db, current_reader.id, series_list)

    def build_progress(f) -> SeriesProgressResponse | None:
        if f.series is None:
            return None
        prog = progress_by_slug.get(f.series.slug)
        if prog is None:
            return None
        return SeriesProgressResponse(
            series_slug=f.series.slug,
            series_title=f.series.title,
            **prog,
        )

    return FollowedSeriesListResponse(
        items=[
            FollowedSeriesItem(
                id=f.series_id,
                title=f.series.title if f.series else str(f.series_id),
                slug=f.series.slug if f.series else "",
                description=f.series.description if f.series else None,
                notify=f.notify,
                progress=build_progress(f),
            )
            for f in follows
        ],
        total=len(follows),
    )


@router.put("/me/series/{series_id}/follow", response_model=SeriesFollowResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def follow_series(
    request: Request,  # noqa: ARG001
    series_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Follow a series for new-part push (idempotent: 201 on first, 200 on re-follow)."""
    series = await reader_service.get_series(db, series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    follow, created = await reader_service.add_series_follow(db, current_reader.id, series_id)
    response.status_code = 201 if created else 200
    return SeriesFollowResponse(series_id=series.id, series_slug=series.slug, following=True, notify=follow.notify)


@router.patch("/me/series/{series_id}/follow", response_model=SeriesFollowResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_series_follow_notify(
    request: Request,  # noqa: ARG001
    series_id: IdInt,
    payload: SeriesFollowNotifyUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle new-part notifications for a followed series. 404 if not following."""
    series = await reader_service.get_series(db, series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    follow = await reader_service.set_series_follow_notify(db, current_reader.id, series_id, payload.notify)
    if not follow:
        raise HTTPException(status_code=404, detail="Not following this series")
    return SeriesFollowResponse(series_id=series.id, series_slug=series.slug, following=True, notify=follow.notify)


@router.delete("/me/series/{series_id}/follow", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def unfollow_series(
    request: Request,  # noqa: ARG001
    series_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfollow a series. Idempotent 204."""
    await reader_service.remove_series_follow(db, current_reader.id, series_id)
    return None


@router.get("/me/category-follows", response_model=FollowedCategoryListResponse)
async def list_category_follows(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The categories the reader follows, with per-follow notification state."""
    follows = await reader_service.list_reader_category_follows(db, current_reader.id)
    return FollowedCategoryListResponse(
        items=[
            FollowedCategoryItem(
                id=f.category_id,
                name=f.category.name if f.category else str(f.category_id),
                notify=f.notify,
            )
            for f in follows
        ],
        total=len(follows),
    )


@router.put("/me/categories/{category_id}/follow", response_model=CategoryFollowResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def follow_category(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Follow a category for new-post push (idempotent: 201 on first, 200 on re-follow)."""
    category = await reader_service.get_category(db, category_id)
    if not category:
        raise HTTPException(status_code=404, detail="Category not found")
    follow, created = await reader_service.add_category_follow(db, current_reader.id, category_id)
    response.status_code = 201 if created else 200
    return CategoryFollowResponse(
        category_id=category.id,
        category_name=category.name,
        following=True,
        notify=follow.notify,
    )


@router.patch("/me/categories/{category_id}/follow", response_model=CategoryFollowResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_category_follow_notify(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    payload: CategoryFollowNotifyUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle new-post notifications for a followed category. 404 if not following."""
    category = await reader_service.get_category(db, category_id)
    if not category:
        raise HTTPException(status_code=404, detail="Category not found")
    follow = await reader_service.set_category_follow_notify(db, current_reader.id, category_id, payload.notify)
    if not follow:
        raise HTTPException(status_code=404, detail="Not following this category")
    return CategoryFollowResponse(
        category_id=category.id,
        category_name=category.name,
        following=True,
        notify=follow.notify,
    )


@router.delete("/me/categories/{category_id}/follow", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def unfollow_category(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfollow a category. Idempotent 204."""
    await reader_service.remove_category_follow(db, current_reader.id, category_id)
    return None


@router.get("/me/tag-follows", response_model=FollowedTagListResponse)
async def list_tag_follows(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The tags the reader follows, with per-follow notification state."""
    follows = await reader_service.list_reader_tag_follows(db, current_reader.id)
    return FollowedTagListResponse(
        items=[
            FollowedTagItem(
                id=f.tag_id,
                name=f.tag.name if f.tag else str(f.tag_id),
                notify=f.notify,
            )
            for f in follows
        ],
        total=len(follows),
    )


@router.put("/me/tags/{tag_id}/follow", response_model=TagFollowResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def follow_tag(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Follow a tag for new-post push (idempotent: 201 on first, 200 on re-follow)."""
    tag = await reader_service.get_tag(db, tag_id)
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    follow, created = await reader_service.add_tag_follow(db, current_reader.id, tag_id)
    response.status_code = 201 if created else 200
    return TagFollowResponse(
        tag_id=tag.id,
        tag_name=tag.name,
        following=True,
        notify=follow.notify,
    )


@router.patch("/me/tags/{tag_id}/follow", response_model=TagFollowResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_tag_follow_notify(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    payload: TagFollowNotifyUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle new-post notifications for a followed tag. 404 if not following."""
    tag = await reader_service.get_tag(db, tag_id)
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    follow = await reader_service.set_tag_follow_notify(db, current_reader.id, tag_id, payload.notify)
    if not follow:
        raise HTTPException(status_code=404, detail="Not following this tag")
    return TagFollowResponse(
        tag_id=tag.id,
        tag_name=tag.name,
        following=True,
        notify=follow.notify,
    )


@router.delete("/me/tags/{tag_id}/follow", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def unfollow_tag(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfollow a tag. Idempotent 204."""
    await reader_service.remove_tag_follow(db, current_reader.id, tag_id)
    return None


# Author follows: subscribe to a writer's new posts, the
# person-shaped cousin of the topic-shaped category/series/tag follows.
# ---------------------------------------------------------------------------
async def _get_followable_author(db: AsyncSession, author_id: int) -> auth.User:
    """The pen-named admin a reader may follow; 404 otherwise (no-oracle:
    a username-only admin has no public identity to follow, so probing ids
    yields the same 404 as an unknown one)."""
    author = await reader_service.get_followable_author(db, author_id)
    if author is None:
        raise HTTPException(status_code=404, detail="Author not found")
    return author


@router.get("/me/author-follows", response_model=FollowedAuthorListResponse)
async def list_author_follows(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The writers the reader follows, with per-follow notification state."""
    follows = await reader_service.list_reader_author_follows(db, current_reader.id)
    items = []
    for f in follows:
        author = f.author
        if author is None or not author.display_name:
            continue  # pen-named only; a username-only admin is invisible
        items.append(
            FollowedAuthorItem(
                author_id=f.author_id,
                display_name=author.display_name,
                notify=f.notify,
            )
        )
    return FollowedAuthorListResponse(items=items, total=len(items))


@router.put("/me/authors/{author_id}/follow", response_model=AuthorFollowResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def follow_author(
    request: Request,  # noqa: ARG001
    author_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Follow a writer for new-post push (idempotent: 201 on first, 200 on re-follow)."""
    author = await _get_followable_author(db, author_id)
    follow, created = await reader_service.add_author_follow(db, current_reader.id, author_id)
    response.status_code = 201 if created else 200
    return AuthorFollowResponse(
        author_id=int(author.id),
        display_name=author.display_name or "",
        following=True,
        notify=follow.notify,
    )


@router.patch("/me/authors/{author_id}/follow", response_model=AuthorFollowResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_author_follow_notify(
    request: Request,  # noqa: ARG001
    author_id: IdInt,
    payload: AuthorFollowNotifyUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle new-post notifications for a followed author. 404 if not following."""
    author = await _get_followable_author(db, author_id)
    follow = await reader_service.set_author_follow_notify(db, current_reader.id, author_id, payload.notify)
    if not follow:
        raise HTTPException(status_code=404, detail="Not following this author")
    return AuthorFollowResponse(
        author_id=author_id,
        display_name=author.display_name or "",
        following=True,
        notify=follow.notify,
    )


@router.delete("/me/authors/{author_id}/follow", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def unfollow_author(
    request: Request,  # noqa: ARG001
    author_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfollow a writer. Idempotent 204."""
    await reader_service.remove_author_follow(db, current_reader.id, author_id)
    return None


# Reader → reader follow: the person-shaped axis of the
# follow wheel — a reader can subscribe to another commenter's approved
# comments. Mirrors the author-follow endpoints (idempotent, self-follow and
# unknown/inactive targets rejected, never the email).
async def _get_followable_reader(db: AsyncSession, reader_id: int) -> auth.ReaderAccount | None:
    """An active reader that can be followed (not-deleted, exists), else None."""
    return await reader_service.get_followable_reader(db, reader_id)


@router.get("/me/follows/readers", response_model=FollowedReaderListResponse)
async def list_reader_follows(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The readers the reader follows, newest first, for /account management."""
    rows = await reader_service.list_reader_follows(db, current_reader.id)
    items = []
    for f in rows:
        followed = f.followed
        if followed is None or followed.is_active is False:
            # A deactivated-reader follow is like a username-only author: it has
            # no usable public identity, so it is dropped from the management
            # list rather than surfacing a dead row.
            continue
        items.append(
            FollowedReaderItem(
                reader_id=f.followed_id,
                display_name=followed.display_name,
                avatar_url=followed.avatar_url,
                notify=f.notify,
            )
        )
    return FollowedReaderListResponse(items=items, total=len(items))


@router.put("/me/follows/readers/{reader_id}", response_model=ReaderFollowResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def follow_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Follow another reader for comment fan-out. Idempotent: 201/200.

    Self-follow is rejected (a reader cannot subscribe to themself) and an
    unknown/deactivated target is a uniform 404 — no followability oracle.
    """
    if reader_id == current_reader.id:
        raise HTTPException(status_code=400, detail="You cannot follow yourself")
    target = await _get_followable_reader(db, reader_id)
    if target is None or target.is_active is False:
        raise HTTPException(status_code=404, detail="Reader not found")
    follow, created = await reader_service.add_reader_follow(db, current_reader.id, reader_id)
    response.status_code = 201 if created else 200
    return ReaderFollowResponse(
        reader_id=reader_id,
        display_name=target.display_name,
        following=True,
        notify=follow.notify,
    )


@router.delete("/me/follows/readers/{reader_id}", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def unfollow_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfollow a reader. Idempotent 204."""
    await reader_service.remove_reader_follow(db, current_reader.id, reader_id)
    return None


# Reader blocks
# ---------------------------------------------------------------------------


@router.get("/me/blocks", response_model=BlockedReaderListResponse)
async def list_reader_blocks(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The readers this reader has blocked, newest first, for management.

    Public identity only (display name + avatar, no email), like the follow
    list — enough to recognize who was blocked. A deactivated account has no
    usable public identity, so it is dropped rather than showing a dead row
    (same rule as list_reader_follows).
    """
    rows = await reader_service.list_reader_blocks(db, current_reader.id)
    # Batch-load the blocked profiles in ONE query instead of a per-row
    # primary-key fetch (N+1) — a reader with hundreds of blocks was issuing
    # that many sequential round-trips on a list they directly control
    # (deep-dive finding; matches the sibling list_reader_follows batch).
    blocked_ids = [b.blocked_id for b in rows]
    accounts = await reader_service.get_reader_accounts_by_ids(db, blocked_ids)
    by_id = {a.id: a for a in accounts}
    items = []
    for b in rows:
        blocked = by_id.get(b.blocked_id)
        if blocked is None or blocked.is_active is False:
            continue
        items.append(
            BlockedReaderItem(
                reader_id=b.blocked_id,
                display_name=blocked.display_name,
                avatar_url=blocked.avatar_url,
                blocked_at=b.created_at,
            )
        )
    return BlockedReaderListResponse(items=items, total=len(items))


@router.put("/me/blocks/{reader_id}", response_model=BlockedReaderItem)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def block_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Block another reader's personal fan-out. Idempotent: 201/200.

    Self-block is rejected (a reader cannot block themself) and an
    unknown/deactivated target is a uniform 404 — no blockability oracle.
    The blocked reader is never notified; the block silently suppresses their
    mentions / replies / thread-comments / follow-activity to this reader.
    """
    if reader_id == current_reader.id:
        raise HTTPException(status_code=400, detail="You cannot block yourself")
    target = await _get_followable_reader(db, reader_id)
    if target is None or target.is_active is False:
        raise HTTPException(status_code=404, detail="Reader not found")
    block, created = await reader_service.add_reader_block(db, current_reader.id, reader_id)
    response.status_code = 201 if created else 200
    return BlockedReaderItem(
        reader_id=reader_id,
        display_name=target.display_name,
        avatar_url=target.avatar_url,
        blocked_at=block.created_at,
    )


@router.delete("/me/blocks/{reader_id}", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def unblock_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unblock a reader. Idempotent 204; restores their notifications."""
    await reader_service.remove_reader_block(db, current_reader.id, reader_id)
    return None
