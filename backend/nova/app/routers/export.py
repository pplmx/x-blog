from __future__ import annotations

import csv
import io
from collections.abc import AsyncIterator, Sequence
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import User, get_current_superuser
from app.core.database import get_db
from app.core.dates import inclusive_end_of_day, parse_bound
from app.infra.limiter import RATE_LIMIT_EXPORT, limiter
from app.services.export import (
    _csv_safe as _csv_safe,
)
from app.services.export import (
    iter_comment_csv_rows,
    iter_newsletter_csv_rows,
    iter_post_csv_rows,
)

router = APIRouter(prefix="/api/export", tags=["export"])

# Both CSV exports used to materialize EVERY ORM row (`.all()`) and the whole
# CSV in one StringIO before streaming a single chunk — O(n) memory on an
# admin-only endpoint (a 100k-post export ≈ tens of MB of models + a buffer)
# and no bytes until every row is serialized. Now the row sources page the
# query and yield chunk-by-chunk. Chunks are byte-identical to one
# csv.writer pass: concatenating them reproduces the old single CSV exactly.
# The response generators run while FastAPI's get_db teardown is deferred
# (dependency cleanup happens after a StreamingResponse finishes), so
# re-querying per page keeps a live session.


async def _csv_chunks(headers: list[str], row_iter: AsyncIterator[list[int | object | str]]) -> AsyncIterator[str]:
    """Yield the CSV header line, then one chunk per data row.

    Each chunk is a complete csv.writer row (``\r\n``-terminated), so a stream
    consumer that concatenates the chunks gets the exact single-pass CSV — and
    a consumer that stops early saves all the serialization of the tail.
    """

    def _row(row: Sequence[int | object | str]) -> str:
        buf = io.StringIO()
        csv.writer(buf).writerow(row)
        return buf.getvalue()

    yield _row(headers)
    async for row in row_iter:
        yield _row(row)


@router.get("/posts.csv")
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def export_posts_csv(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_superuser)],
    status: Annotated[
        Literal["published", "draft", "scheduled", "all"] | None,
        Query(description="published | draft | scheduled | all"),
    ] = None,
    date_from: Annotated[str | None, Query(max_length=40, description="ISO date: created >= date_from")] = None,
    date_to: Annotated[
        str | None,
        Query(max_length=40, description="ISO date: created <= date_to (a bare date includes the whole day)"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100000)] = 10000,
):
    """Export posts to CSV, filterable by status and created-date range.

    Previously only published posts were exported (hard-capped at 10000 with
    no status/date control) — drafts and scheduled posts were silently omitted.
    Now status defaults to "all"; add the status/date columns so an admin can
    see each row's moderation state.
    """
    # status None/"all" → every post regardless of state. A bare-date date_to
    # is widened to end-of-day so the picked day is included in the export.
    start = parse_bound(date_from)
    end = parse_bound(inclusive_end_of_day(date_to)) if date_to else None

    async def _post_rows() -> AsyncIterator[list[int | object | str]]:
        async for row in iter_post_csv_rows(db, status=status, start=start, end=end, limit=limit):
            yield row

    return StreamingResponse(
        _csv_chunks(
            [
                "ID",
                "Title",
                "Slug",
                "Excerpt",
                "Category",
                "Tags",
                "Views",
                "Likes",
                "Status",
                "Pinned",
                "Publish At",
                "Created At",
            ],
            _post_rows(),
        ),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=posts.csv",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/newsletter.csv")
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def export_newsletter_csv(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_superuser)],
    status: Annotated[
        str | None,
        Query(pattern="^(confirmed|pending)$", description="confirmed | pending"),
    ] = None,
    date_from: Annotated[str | None, Query(max_length=40, description="ISO date: created >= date_from")] = None,
    date_to: Annotated[
        str | None,
        Query(max_length=40, description="ISO date: created <= date_to (a bare date includes the whole day)"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100000)] = 10000,
):
    """Export newsletter subscribers to CSV, filterable by confirmation state
    and created-date range. Superuser-only because the file contains
    subscriber email addresses (PII); the secret confirmation token is never
    exported and spreadsheet-injection prefixes are neutralized.
    """
    start = parse_bound(date_from)
    end = parse_bound(inclusive_end_of_day(date_to)) if date_to else None

    async def _subscriber_rows() -> AsyncIterator[list[int | object | str]]:
        async for row in iter_newsletter_csv_rows(db, status=status, start=start, end=end, limit=limit):
            yield row

    return StreamingResponse(
        _csv_chunks(
            [
                "ID",
                "Email",
                "Status",
                "Digest Weekly",
                "Confirmed At",
                "Unsubscribed At",
                "Created At",
            ],
            _subscriber_rows(),
        ),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=newsletter.csv",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/comments.csv")
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def export_comments_csv(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_superuser)],
    is_approved: Annotated[bool | None, Query(description="Filter by moderation status")] = None,
    date_from: Annotated[str | None, Query(max_length=40, description="ISO date: created >= date_from")] = None,
    date_to: Annotated[
        str | None,
        Query(max_length=40, description="ISO date: created <= date_to (a bare date includes the whole day)"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100000)] = 10000,
):
    """Export comments to CSV, filterable by moderation status and date range.

    Previously every comment (including unapproved) was dumped with no filter.
    Now supports is_approved + date filters and surfaces the moderation state
    in a dedicated column.
    """
    start = parse_bound(date_from)
    end = parse_bound(inclusive_end_of_day(date_to)) if date_to else None

    async def _comment_rows() -> AsyncIterator[list[int | object | str]]:
        async for row in iter_comment_csv_rows(db, is_approved=is_approved, start=start, end=end, limit=limit):
            yield row

    return StreamingResponse(
        _csv_chunks(["ID", "Post ID", "Nickname", "Email", "Content", "Status", "Created At"], _comment_rows()),
        media_type="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=comments.csv",
            "X-Content-Type-Options": "nosniff",
        },
    )
