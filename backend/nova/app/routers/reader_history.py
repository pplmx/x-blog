"""Domain routes for the reader_history module."""

from __future__ import annotations

from datetime import tzinfo
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.core.database import get_db
from app.core.pagination import pagination_dict
from app.infra.limiter import RATE_LIMIT_READ, RATE_LIMIT_WRITE
from app.routers._routing import reader_limit
from app.routers.reader_schemas import (
    DayActivity,
    HistoryImportRequest,
    HistoryImportResponse,
    MonthReviewResponse,
    ReadingHistoryItem,
    ReadingHistoryListResponse,
    ReadingInsightsResponse,
    ReadingPositionResponse,
    ReadingStatsResponse,
    RecordHistoryRequest,
    RecordHistoryResponse,
    YearReviewResponse,
)
from app.schemas import (
    IdInt,
    NonNulStr,
    PageInt,
)
from app.services import reader as reader_service

router = APIRouter(tags=["reader"])


def _parse_timezone(tz: str | None) -> tzinfo | None:
    if not tz:
        return None
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        # ZoneInfo raises ValueError for path-like keys (``../x``) as well as
        # ZoneInfoNotFoundError for unknown names — both are client errors.
        raise HTTPException(status_code=422, detail="Unknown timezone") from exc


@router.get("/me/history", response_model=ReadingHistoryListResponse)
@reader_limit(f"{RATE_LIMIT_READ}/minute")
async def list_reading_history(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    # q is bound to the same length as the public search term (search.py
    # MAX_QUERY_LENGTH) — an unbounded string would otherwise reach the ILIKE
    # bind on this unthrottled endpoint.
    q: Annotated[
        NonNulStr | None, Query(max_length=200, description="filter history to posts matching this term")
    ] = None,
):
    """The reader's viewed posts, newest-first, publicly-visible only.

    Paginated so the history list stays bounded. ``q`` filters to posts whose
    title/excerpt match (recall search). Same non-leak
    invariant as bookmarks/subs: a viewed post that went dark stops appearing
    (row kept).
    """
    rows, total = await reader_service.list_reader_history(db, current_reader.id, page=page, limit=limit, q=q)
    return ReadingHistoryListResponse(
        items=[ReadingHistoryItem.from_post(p, viewed_at) for p, viewed_at in rows],
        **pagination_dict(total, page, limit),
    )


@router.get("/me/history/in-progress", response_model=ReadingHistoryListResponse)
async def list_in_progress(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=20)] = 6,
):
    """The reader's posts with a saved resume position, newest-first — the
    cross-device "Continue reading" trail for the home page.

    Declared BEFORE ``/me/history/{post_id}`` so the literal path is not
    captured by the parameterized route (same ordering rule as the ``import``
    below). Same auth + non-leak invariants as the history list: guests/admin
    tokens 401, a post that went dark stops appearing (row kept).
    """
    rows, total = await reader_service.list_reader_in_progress(db, current_reader.id, limit=limit)
    return ReadingHistoryListResponse(
        items=[ReadingHistoryItem.from_post(p, viewed_at) for p, viewed_at in rows],
        **pagination_dict(total, 1, limit),
    )


@router.get("/me/history/stats", response_model=ReadingStatsResponse)
async def reading_history_stats(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    tz: Annotated[
        NonNulStr | None,
        Query(
            max_length=64,
            description="IANA timezone id (e.g. Asia/Shanghai) so the streak and "
            "heatmap align to the reader's local calendar day; omitted → UTC ",
        ),
    ] = None,
):
    """A reader's reading summary (posts read, minutes, latest activity).

    The streak and heatmap use the reader's local calendar day when ``tz`` is
    sent; omitted defaults to UTC. Unknown timezones return 422.
    """
    tz_info = _parse_timezone(tz)
    stats = await reader_service.reader_history_stats(db, current_reader.id, recent_limit=6, tz=tz_info)
    return ReadingStatsResponse(
        total_posts=stats["total_posts"],
        total_reading_minutes=stats["total_reading_minutes"],
        last_viewed_at=stats["last_viewed_at"],
        recent=[ReadingHistoryItem.from_post(p, viewed_at) for p, viewed_at in stats["recent"]],
        current_streak=stats["current_streak"],
        longest_streak=stats["longest_streak"],
        activity=[DayActivity(**a) for a in stats["activity"]],
    )


@router.get("/me/history/insights", response_model=ReadingInsightsResponse)
async def reading_history_insights(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """A reader's reading insights: what and how much they've read.

    Complements /me/history/stats (the calendar shape — streak/heatmap) with
    the content shape: distinct publicly-visible posts read all-time and in
    the trailing 30 days, plus the most-read categories. Same
    public-visibility invariant as every history read path — un-published and
    scheduled posts neither leak nor count.
    """
    return ReadingInsightsResponse(**await reader_service.reader_history_insights(db, current_reader.id))


@router.get("/me/month-review", response_model=MonthReviewResponse)
async def reader_month_review(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[
        int | None,
        Query(ge=2000, le=2100, description="Calendar year to review; defaults to today in tz"),
    ] = None,
    month: Annotated[
        int | None,
        Query(ge=1, le=12, description="Calendar month to review; defaults to today in tz"),
    ] = None,
    tz: Annotated[
        NonNulStr | None,
        Query(
            max_length=64,
            description="IANA timezone id so month boundaries align to the reader's local calendar",
        ),
    ] = None,
):
    """Private month-in-review aggregation for the calling reader."""
    tz_info = _parse_timezone(tz)
    return MonthReviewResponse(
        **(await reader_service.reader_month_review(db, current_reader.id, year=year, month=month, tz=tz_info))
    )


@router.get("/me/year-review", response_model=YearReviewResponse)
async def reader_year_review(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[
        int | None,
        Query(ge=2000, le=2100, description="Calendar year to review; defaults to today in tz"),
    ] = None,
    tz: Annotated[
        NonNulStr | None,
        Query(
            max_length=64,
            description="IANA timezone id so year boundaries align to the reader's local calendar",
        ),
    ] = None,
):
    """Private year-in-review aggregation for the calling reader."""
    tz_info = _parse_timezone(tz)
    return YearReviewResponse(**(await reader_service.reader_year_review(db, current_reader.id, year=year, tz=tz_info)))


@router.post("/me/history/import", response_model=HistoryImportResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def import_reading_history(
    request: Request,  # noqa: ARG001
    body: HistoryImportRequest,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Merge the device-local reading trail into this reader's server history.

    Guests record reads to the localStorage trail; after
    sign-in the /history page reads the server trail and those device records
    silently disappear. This idempotent, merge-by-slug
    bulk upsert preserves each record's original read time and only ever
    imports publicly visible posts (drafts/scheduled never leak — the same
    invariant as every other history read path).
    """
    imported, skipped = await reader_service.import_reader_history(
        db,
        current_reader.id,
        [(item.slug, item.viewed_at) for item in body.items],
    )
    return HistoryImportResponse(imported=imported, skipped=skipped)


@router.get("/me/history/{post_id}", response_model=ReadingPositionResponse)
async def reading_position(
    post_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """A reader's saved resume position for a public post.

    Returns the last scroll offset the reader saved for this post (or null when
    they never viewed it) so the post page can drop them back where they left
    off. Same public-post guard as the record path — a post that went dark is
    uniformly 404 and cannot be positioned (no draft oracle). The position is
    auth-scoped to the reader; it never appears in the public post payload.
    """
    post = await reader_service.get_public_post(db, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    row = await reader_service.get_reading_history(db, current_reader.id, post.id)
    return ReadingPositionResponse(
        post_id=post_id,
        scroll_position=row.scroll_position if row else None,
        scroll_fraction=row.scroll_fraction if row else None,
    )


@router.post("/me/history/{post_id}", response_model=RecordHistoryResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def record_reading_view(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    body: RecordHistoryRequest | None = None,
):
    """Record a view on a public post (idempotent upsert).

    ``body`` is optional: omit it (or send ``scroll_position: null``) for a
    plain view that refreshes ``viewed_at`` without touching the saved resume
    position; send an explicit ``scroll_position`` to update it.
    ``scroll_fraction`` updates the cross-viewport resume
    fraction the same way. Drafts/scheduled/unknown posts are uniformly 404 —
    no draft-existence oracle (same guard as the bookmark/comment paths).
    """
    post = await reader_service.get_public_post(db, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    scroll_position = body.scroll_position if body is not None else None
    scroll_fraction = body.scroll_fraction if body is not None else None
    row, created = await reader_service.record_reading_history(
        db,
        current_reader.id,
        post.id,
        scroll_position,
        scroll_fraction=scroll_fraction,
    )
    return RecordHistoryResponse(post_id=row.post_id, already_existed=not created)


@router.delete("/me/history", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def clear_reading_history(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Clear the reader's entire reading history. Idempotent (no-op if empty)."""
    await reader_service.clear_reader_history(db, current_reader.id)
    return None
