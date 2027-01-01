"""Reader reading history, stats, streak, export, and recommendations."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any, cast

from sqlalchemy import and_, case, delete, func, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models, schemas

from ._base import (
    ACTIVITY_DAYS,
    CANDIDATE_SCAN_LIMIT,
    HISTORY_IMPORT_CLOCK_SKEW,
    POST_CONTENT_DEFERRED,
    POST_EAGER_CATEGORY_TAGS,
    POST_EAGER_WITH_AUTHOR,
    _commit_reader_upsert,
    _effective_publish_col,
    _populate_post_metrics,
    escape_like_pattern,
    public_post_clause,
    utc_now_naive,
)
from .bookmarks import list_reader_bookmarks_for_export, list_reader_post_likes_for_export
from .saved_searches import export_reader_saved_searches
from .series import get_series_visible_posts


async def get_reading_history(db: AsyncSession, reader_id: int, post_id: int) -> models.ReadingHistory | None:
    """Return the reader's view-history row for a post, or None."""
    return (
        (
            await db.execute(
                select(models.ReadingHistory).where(
                    models.ReadingHistory.reader_id == reader_id,
                    models.ReadingHistory.post_id == post_id,
                )
            )
        )
        .scalars()
        .first()
    )


async def record_reading_history(
    db: AsyncSession,
    reader_id: int,
    post_id: int,
    scroll_position: int | None = None,
    *,
    scroll_fraction: float | None = None,
) -> tuple[models.ReadingHistory, bool]:
    """Upsert a view into the reader's history; returns (row, created).

    Idempotent: recording the same post again refreshes ``viewed_at`` in place
    (moving it to the front of the newest-first list) instead of duplicating —
    a reader revisiting a post bumps it, mirroring read-trail semantics
    .

    ``scroll_position`` (per-post resume) and
    ``scroll_fraction`` (cross-viewport resume) are updated
    in place *only* when the caller passes an explicit value: a plain view
    (None) preserves whatever position was last saved, so reopening a post does
    not wipe the reader's place. ``0`` is meaningful (scrolled back to the very
    top) and clears the saved offset.
    """
    # Denormalized reading-time estimate: recomputed on every upsert
    # so it tracks the content the reader just saw, letting /me/history/stats
    # SUM it in SQL instead of fetching full post content per row.
    post = await db.get(models.Post, post_id)
    minutes = (
        int(post.reading_minutes)
        if post is not None and post.reading_minutes is not None
        else schemas.reading_minutes(post.content if post is not None else None)
    )
    now = utc_now_naive()
    values: dict[str, Any] = {"viewed_at": now, "reading_minutes": minutes}
    if scroll_position is not None:
        values["scroll_position"] = scroll_position
    if scroll_fraction is not None:
        values["scroll_fraction"] = scroll_fraction
    # Atomic update avoids read-modify-write regressions when multiple tabs
    # record resume position at once. It also resolves the unique-key insert
    # race below without dropping the losing request's fields.
    updated = cast(
        CursorResult[Any],
        await db.execute(
            update(models.ReadingHistory)
            .where(
                models.ReadingHistory.reader_id == reader_id,
                models.ReadingHistory.post_id == post_id,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        ),
    )
    if updated.rowcount:
        await db.commit()
        existing = await get_reading_history(db, reader_id, post_id)
        if existing is not None:
            await db.refresh(existing)
            return existing, False
        raise RuntimeError("history update succeeded but row disappeared")
    row = models.ReadingHistory(reader_id=reader_id, post_id=post_id, **values)
    db.add(row)
    if await _commit_reader_upsert(db):
        await db.refresh(row)
        return row, True
    # A concurrent request won the insert race; merge our fields onto its row.
    merged = cast(
        CursorResult[Any],
        await db.execute(
            update(models.ReadingHistory)
            .where(
                models.ReadingHistory.reader_id == reader_id,
                models.ReadingHistory.post_id == post_id,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        ),
    )
    if not merged.rowcount:
        raise RuntimeError("history insert lost the unique-key race but no row was found")
    await db.commit()
    existing = await get_reading_history(db, reader_id, post_id)
    if existing is None:
        raise RuntimeError("history insert lost the unique-key race but no row was found")
    await db.refresh(existing)
    return existing, False


async def import_reader_history(
    db: AsyncSession,
    reader_id: int,
    items: list[tuple[str, datetime]],
) -> tuple[int, int]:
    """Merge a device-local reading trail into the reader's server history.

    Upserts by slug: new posts get the guest's ``viewed_at``; existing entries
    keep the later instant so cross-device sync never moves a read backwards.
    Unknown/non-public slugs are skipped. Duplicate slugs fold to the newest
    instant. Returns ``(imported, skipped)``.
    """
    if not items:
        return 0, 0

    now = utc_now_naive()
    future_cutoff = now + HISTORY_IMPORT_CLOCK_SKEW
    by_slug: dict[str, datetime] = {}
    for slug, viewed_at in items:
        if viewed_at > future_cutoff:
            viewed_at = now
        prev = by_slug.get(slug)
        if prev is None or viewed_at > prev:
            by_slug[slug] = viewed_at

    # The merge is idempotent (existing rows are updated in place, racing rows
    # resolve as existing), so a lost unique-key race needs no special-casing —
    # on IntegrityError we roll back and re-run once, and the row the winner
    # committed is now found by the existing_by_post query, committing cleanly
    # instead of 500ing (same retry contract as
    # _commit_reader_upsert).
    for _attempt in range(2):
        try:
            return await _import_reader_history_pass(db, reader_id, by_slug)
        except IntegrityError:
            await db.rollback()
    raise RuntimeError("history import lost the unique-key race twice")


async def _import_reader_history_pass(
    db: AsyncSession,
    reader_id: int,
    by_slug: dict[str, datetime],
) -> tuple[int, int]:
    """One idempotent merge pass over the folded slug set (see caller)."""
    slugs = list(by_slug)
    # Visibility is pushed into SQL and only the three columns the merge needs
    # are selected (never the post body unless a legacy row lacks the cached
    # reading estimate).
    post_rows = (
        await db.execute(
            select(models.Post.id, models.Post.slug, models.Post.reading_minutes).where(
                models.Post.slug.in_(slugs),
                public_post_clause(utc_now_naive()),
            )
        )
    ).all()
    by_slug_post: dict[str, tuple[int, int | None]] = {
        slug: (int(post_id), reading_minutes) for post_id, slug, reading_minutes in post_rows
    }
    missing_minutes_ids = [post_id for post_id, minutes in by_slug_post.values() if minutes is None]
    content_by_id: dict[int, str | None] = {}
    if missing_minutes_ids:
        content_rows = (
            await db.execute(select(models.Post.id, models.Post.content).where(models.Post.id.in_(missing_minutes_ids)))
        ).all()
        content_by_id = dict(content_rows)

    resolved_ids = [post_id for post_id, _minutes in by_slug_post.values()]
    existing_by_post: dict[int, models.ReadingHistory] = {}
    if resolved_ids:
        existing_rows = list(
            (
                await db.execute(
                    select(models.ReadingHistory).where(
                        models.ReadingHistory.reader_id == reader_id,
                        models.ReadingHistory.post_id.in_(resolved_ids),
                    )
                )
            ).scalars()
        )
        existing_by_post = {row.post_id: row for row in existing_rows}

    imported = 0
    skipped = 0
    for slug, viewed_at in by_slug.items():
        post_entry = by_slug_post.get(slug)
        if post_entry is None:
            skipped += 1
            continue
        post_id, minutes = post_entry
        if minutes is None:
            minutes = schemas.reading_minutes(content_by_id.get(post_id))
        row = existing_by_post.get(post_id)
        if row is not None:
            if viewed_at > row.viewed_at:
                row.viewed_at = viewed_at
                # The reader re-saw the post (and possibly its edited content):
                # refresh the denormalized estimate like record_reading_history
                # does.
                row.reading_minutes = int(minutes)
                db.add(row)
            imported += 1
            continue
        db.add(
            models.ReadingHistory(
                reader_id=reader_id,
                post_id=post_id,
                viewed_at=viewed_at,
                reading_minutes=int(minutes),
            )
        )
        imported += 1
    await db.commit()
    return imported, skipped


async def list_reader_history(
    db: AsyncSession, reader_id: int, page: int = 1, limit: int = 20, q: str | None = None
) -> tuple[list[tuple[models.Post, datetime]], int]:
    """Return the reader's viewed posts (publicly visible only) newest-first.

    ``q`` (optional) filters to viewed posts whose title or excerpt matches the
    term (case-insensitive, escape-aware) so a reader can
    recall a past read.

    Paginated. Same non-leak invariant as bookmarks/subscriptions: a viewed post
    that was later un-published/scheduled simply stops appearing (the history row
    is kept; it reappears if the post becomes public again). Each item carries
    the post plus the last ``viewed_at`` so the UI can render when it was read.
    Visibility filtering, counting, and pagination all run in SQL so response
    cost is bounded by the requested page size.
    """
    filters = [
        models.ReadingHistory.reader_id == reader_id,
        public_post_clause(),
    ]
    if q and q.strip():
        term = f"%{escape_like_pattern(q.strip())}%"
        filters.append(
            or_(
                models.Post.title.ilike(term, escape="\\"),
                models.Post.excerpt.ilike(term, escape="\\"),
            )
        )

    total = int(
        (
            await db.execute(
                select(func.count(models.ReadingHistory.id))
                .join(models.Post, models.ReadingHistory.post_id == models.Post.id)
                .where(*filters)
            )
        ).scalar()
        or 0
    )
    query = (
        select(models.Post, models.ReadingHistory.viewed_at)
        .join(models.ReadingHistory, models.ReadingHistory.post_id == models.Post.id)
        .where(*filters)
        .options(*POST_EAGER_CATEGORY_TAGS, *POST_CONTENT_DEFERRED)
    )
    rows = (
        (
            await db.execute(
                query.order_by(models.ReadingHistory.viewed_at.desc(), models.ReadingHistory.post_id.desc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .unique()
        .all()
    )
    return [(post, viewed_at) for post, viewed_at in rows], total


async def list_reader_in_progress(
    db: AsyncSession, reader_id: int, limit: int = 6
) -> tuple[list[tuple[models.Post, datetime]], int]:
    """The reader's posts with a saved resume position, newest-first.

    Feeds the home "Continue reading" row: the cross-device SERVER trail
    (``ReadingHistory.scroll_position``; ``scroll_fraction``)
    surfaced outside /history — the existing home row is a localStorage-only
    trail, so a signed-in reader on a new device sees nothing of what
    they left. "In progress" = a saved, POSITIVE position: plain views (no
    position saved) and rows cleared back to the top (0) are not. Same non-leak
    invariant as the list: a post that went dark stops appearing (row kept).
    Returns ``(rows, total)`` like ``list_reader_history``; ``limit`` bounds the
    home slice (the list endpoint is the paginated browse surface).
    """
    filters = [
        models.ReadingHistory.reader_id == reader_id,
        or_(
            and_(
                models.ReadingHistory.scroll_position.is_not(None),
                models.ReadingHistory.scroll_position > 0,
            ),
            and_(
                models.ReadingHistory.scroll_position.is_(None),
                models.ReadingHistory.scroll_fraction.is_not(None),
                models.ReadingHistory.scroll_fraction > 0,
            ),
        ),
        public_post_clause(),
    ]
    total = int(
        (
            await db.execute(
                select(func.count(models.ReadingHistory.id))
                .join(models.Post, models.ReadingHistory.post_id == models.Post.id)
                .where(*filters)
            )
        ).scalar()
        or 0
    )
    rows = (
        (
            await db.execute(
                select(models.Post, models.ReadingHistory.viewed_at)
                .join(models.ReadingHistory, models.ReadingHistory.post_id == models.Post.id)
                .where(*filters)
                .options(*POST_EAGER_CATEGORY_TAGS, *POST_CONTENT_DEFERRED)
                .order_by(models.ReadingHistory.viewed_at.desc(), models.ReadingHistory.post_id.desc())
                .limit(limit)
            )
        )
        .unique()
        .all()
    )
    return [(post, viewed_at) for post, viewed_at in rows], total


async def clear_reader_history(db: AsyncSession, reader_id: int) -> int:
    """Delete every history row for a reader; returns the number removed."""
    deleted = cast(
        CursorResult[Any],
        await db.execute(delete(models.ReadingHistory).where(models.ReadingHistory.reader_id == reader_id)),
    ).rowcount
    await db.commit()
    return deleted


def _year_instant_bounds(year: int, tz: tzinfo | None) -> tuple[datetime, datetime]:
    """Naive-UTC [start, end) bounds of a calendar year in the reader's zone."""
    zone = tz or UTC
    start = datetime(year, 1, 1, tzinfo=zone).astimezone(UTC).replace(tzinfo=None)
    end = datetime(year + 1, 1, 1, tzinfo=zone).astimezone(UTC).replace(tzinfo=None)
    return start, end


def _month_instant_bounds(year: int, month: int, tz: tzinfo | None) -> tuple[datetime, datetime]:
    """Naive-UTC [start, end) bounds of a calendar month in the reader's zone."""
    zone = tz or UTC
    start = datetime(year, month, 1, tzinfo=zone)
    end_year = year + 1 if month == 12 else year
    end_month = 1 if month == 12 else month + 1
    end = datetime(end_year, end_month, 1, tzinfo=zone)
    return (
        start.astimezone(UTC).replace(tzinfo=None),
        end.astimezone(UTC).replace(tzinfo=None),
    )


def _local_today(tz: tzinfo | None) -> date:
    """Today's calendar date in the reader's zone (UTC when ``tz`` is absent).

    The streak and heatmap are anchored to the reader's own calendar so a
    non-UTC reader sees "today" where their wall clock says today.
    """
    now_utc = datetime.now(UTC)
    return now_utc.date() if tz is None else now_utc.astimezone(tz).date()


def _read_local_date(viewed_at: datetime, tz: tzinfo | None) -> date:
    """The calendar date a read falls on in the reader's zone.

    ``viewed_at`` is stored as naive UTC. Without ``tz`` the UTC date is used;
    otherwise the instant is converted into the reader's zone.
    """
    if tz is None:
        return viewed_at.date()
    aware = viewed_at if viewed_at.tzinfo is not None else viewed_at.replace(tzinfo=UTC)
    return aware.astimezone(tz).date()


def _current_streak(dates: set, *, today: date) -> int:
    """Consecutive active days ending ``today`` (or yesterday while today is
    still inactive — a reader who has not read *yet* today keeps their
    streak). ``today`` is the caller's calendar anchor: local when the stats
    request carried a timezone, UTC otherwise."""
    if not dates:
        return 0
    anchor = today if today in dates else today - timedelta(days=1)
    n = 0
    while anchor in dates:
        n += 1
        anchor -= timedelta(days=1)
    return n


def _longest_streak(dates: set) -> int:
    """Longest run of consecutive active days anywhere in the history."""
    if not dates:
        return 0
    longest = run = 0
    prev = None
    for d in sorted(dates):
        run = run + 1 if prev is not None and (d - prev).days == 1 else 1
        longest = max(longest, run)
        prev = d
    return longest


def _day_activity(counts: dict, *, today: date) -> list[dict]:
    """Per-day read counts for the last ``ACTIVITY_DAYS`` days ending ``today``
    (ascending, zeros included) for a GitHub-style heatmap. ``today`` is the
    caller's calendar anchor — local when the stats request carried a
    timezone, UTC otherwise."""
    window_start = today - timedelta(days=ACTIVITY_DAYS - 1)
    out: list[dict] = []
    d = window_start
    while d <= today:
        out.append({"date": d.isoformat(), "count": counts.get(d, 0)})
        d += timedelta(days=1)
    return out


async def reader_history_stats(
    db: AsyncSession, reader_id: int, recent_limit: int = 6, *, tz: tzinfo | None = None
) -> dict:
    """Aggregate a reader's reading summary from their history.

    Returns total visible posts read, the sum of their reading minutes, the
    most-recent viewed timestamp, and the ``recent_limit`` most recent
    (post, viewed_at) pairs, the current/longest streak, and a 52-week per-day
    activity list. ``tz`` shifts each read and the "today" window to the
    reader's local calendar; without it UTC is used. Uses the same
    public-visibility filter as the history list.

    Cost: the summary used to scan the reader's ENTIRE history and
    materialize every post row — including `content` — to compute minutes in
    Python (multi-MB per pageview at scale). It now aggregates the denormalized
    ``reading_history.reading_minutes`` in SQL and only pulls narrow
    (viewed_at) timestamps for the streak/activity calendar, so no post content
    ever leaves the database here.
    """
    now = utc_now_naive()
    # Public-visibility filter pushed into SQL (was a per-object Python check):
    # published and, when scheduled, already published — matches
    # is_publicly_visible semantics so unpublished posts don't count or leak.
    visibility = [
        public_post_clause(now),
    ]
    base = (
        select(models.ReadingHistory)
        .join(models.Post, models.Post.id == models.ReadingHistory.post_id)
        .where(models.ReadingHistory.reader_id == reader_id, *visibility)
    )
    _base_subq = base.subquery()

    # total_posts / total_reading_minutes / last_viewed_at: one aggregate row.
    # Aggregate over the subquery's OWN columns (subq.c.*) — referencing
    # models.ReadingHistory.* on an outer-select whose FROM is the subquery
    # makes SQLAlchemy cross-join reading_history again (cartesian product:
    # 3 posts -> count 9),.
    aggregate = (
        await db.execute(
            select(
                func.count(),
                func.coalesce(func.sum(_base_subq.c.reading_minutes), 0),
                func.max(_base_subq.c.viewed_at),
            ).select_from(_base_subq)
        )
    ).first()
    count, total_minutes, last_viewed_at = aggregate or (0, 0, None)
    total_posts = int(count or 0)
    total_minutes = int(total_minutes or 0)

    # Streak/activity calendar: narrow per-day read counts from the history
    # timestamps only (no post rows, no content).
    viewed_rows = (
        select(models.ReadingHistory.viewed_at)
        .join(models.Post, models.Post.id == models.ReadingHistory.post_id)
        .where(models.ReadingHistory.reader_id == reader_id, *visibility)
    )
    today = _local_today(tz)
    counts: dict = {}
    dates: set = set()
    for (viewed_at,) in (await db.execute(viewed_rows)).all():
        d = _read_local_date(viewed_at, tz)
        counts[d] = counts.get(d, 0) + 1
        dates.add(d)

    # recent: bounded LIMIT with eager category/tags — the recent items are
    # serialized via ReadingHistoryItem.from_post which reads post.category and
    # post.tags, so without eager loading that's a lazy SELECT per recent row.
    recent = (
        (
            await db.execute(
                select(models.Post, models.ReadingHistory.viewed_at)
                .join(models.ReadingHistory, models.ReadingHistory.post_id == models.Post.id)
                .where(models.ReadingHistory.reader_id == reader_id, *visibility)
                .options(*POST_EAGER_CATEGORY_TAGS, *POST_CONTENT_DEFERRED)
                .order_by(models.ReadingHistory.viewed_at.desc(), models.Post.id.desc())
                .limit(recent_limit)
            )
        )
        .unique()
        .all()
    )

    return {
        "total_posts": total_posts,
        "total_reading_minutes": total_minutes,
        "last_viewed_at": last_viewed_at,
        "recent": recent,
        "current_streak": _current_streak(dates, today=today),
        "longest_streak": _longest_streak(dates),
        "activity": _day_activity(counts, today=today),
    }


async def reader_history_insights(db: AsyncSession, reader_id: int, top_categories: int = 5) -> dict:
    """Aggregate "what and how much" the reader has read.

    The streak/heatmap (reader_history_stats) show the calendar shape
    of reading; this adds the content shape: distinct publicly-visible posts
    read all-time, in the trailing 30 days, and the most-read categories (by
    distinct post count). One row per reader-post in ReadingHistory, so counts
    are per-post (repeat visits on the same post count once). Same
    public-visibility WHERE as list_reader_history so un-published/scheduled
    posts neither leak nor count.
    """
    now = utc_now_naive()
    since_30 = now - timedelta(days=30)
    visibility = [
        public_post_clause(now),
    ]

    totals = (
        await db.execute(
            select(
                func.count(models.Post.id),
                func.coalesce(
                    func.sum(case((models.ReadingHistory.viewed_at >= since_30, 1), else_=0)),
                    0,
                ),
            )
            .select_from(models.ReadingHistory)
            .join(models.Post, models.Post.id == models.ReadingHistory.post_id)
            .where(models.ReadingHistory.reader_id == reader_id, *visibility)
        )
    ).one()
    grand_total = int(totals[0] or 0)
    last_30_days = int(totals[1] or 0)

    cat_rows = (
        await db.execute(
            select(models.Category.name, func.count(models.Post.id))
            .select_from(models.ReadingHistory)
            .join(models.Post, models.Post.id == models.ReadingHistory.post_id)
            .join(models.Category, models.Category.id == models.Post.category_id)
            .where(
                models.ReadingHistory.reader_id == reader_id,
                *visibility,
            )
            .group_by(models.Category.id, models.Category.name)
            .order_by(func.count(models.Post.id).desc(), models.Category.name.asc())
            .limit(top_categories)
        )
    ).all()
    return {
        "grand_total": grand_total,
        "last_30_days": last_30_days,
        "top_categories": [{"name": name, "count": count} for name, count in cat_rows],
    }


async def _all_history_rows(
    db: AsyncSession,
    reader_id: int,
    visibility: list[Any],
):
    """All narrow history rows for the reader (one query drives reviews)."""
    return (
        await db.execute(
            select(
                models.ReadingHistory.viewed_at,
                models.ReadingHistory.reading_minutes,
                models.Post.language,
            )
            .join(models.Post, models.Post.id == models.ReadingHistory.post_id)
            .where(
                models.ReadingHistory.reader_id == reader_id,
                *visibility,
            )
        )
    ).all()


def _summarize_period_rows(rows: list[Any], tz: tzinfo | None) -> tuple[set[date], int, dict[str, int]]:
    active_dates: set[date] = set()
    total_minutes = 0
    language_counts: dict[str, int] = {}
    for viewed_at, minutes, language in rows:
        active_dates.add(_read_local_date(viewed_at, tz))
        total_minutes += int(minutes or 0)
        if language:
            language_counts[language] = language_counts.get(language, 0) + 1
    return active_dates, total_minutes, language_counts


async def _period_taxonomy(
    db: AsyncSession,
    reader_id: int,
    start: datetime,
    end: datetime,
    visibility: list[Any],
    top_limit: int,
):
    category_rows = (
        await db.execute(
            select(models.Category.name, func.count(models.Post.id))
            .select_from(models.ReadingHistory)
            .join(models.Post, models.Post.id == models.ReadingHistory.post_id)
            .join(models.Category, models.Category.id == models.Post.category_id)
            .where(
                models.ReadingHistory.reader_id == reader_id,
                *visibility,
                models.ReadingHistory.viewed_at >= start,
                models.ReadingHistory.viewed_at < end,
            )
            .group_by(models.Category.id, models.Category.name)
            .order_by(func.count(models.Post.id).desc(), models.Category.name.asc())
            .limit(top_limit)
        )
    ).all()
    tag_rows = (
        await db.execute(
            select(models.Tag.name, func.count(models.Post.id))
            .select_from(models.ReadingHistory)
            .join(models.Post, models.Post.id == models.ReadingHistory.post_id)
            .join(models.post_tags, models.post_tags.c.post_id == models.Post.id)
            .join(models.Tag, models.Tag.id == models.post_tags.c.tag_id)
            .where(
                models.ReadingHistory.reader_id == reader_id,
                *visibility,
                models.ReadingHistory.viewed_at >= start,
                models.ReadingHistory.viewed_at < end,
            )
            .group_by(models.Tag.id, models.Tag.name)
            .order_by(func.count(models.Post.id).desc(), models.Tag.name.asc())
            .limit(top_limit)
        )
    ).all()
    return category_rows, tag_rows


async def _period_footprints(db: AsyncSession, reader_id: int, start: datetime, end: datetime) -> tuple[int, int, int]:
    """Reader-owned highlight/bookmark/comment counts in one round trip."""
    highlights = (
        select(func.count(models.ReaderHighlight.id))
        .where(
            models.ReaderHighlight.reader_id == reader_id,
            models.ReaderHighlight.created_at >= start,
            models.ReaderHighlight.created_at < end,
        )
        .scalar_subquery()
    )
    bookmarks = (
        select(func.count(models.ReaderBookmark.id))
        .where(
            models.ReaderBookmark.reader_id == reader_id,
            models.ReaderBookmark.created_at >= start,
            models.ReaderBookmark.created_at < end,
        )
        .scalar_subquery()
    )
    comments = (
        select(func.count(models.Comment.id))
        .where(
            models.Comment.reader_id == reader_id,
            models.Comment.created_at >= start,
            models.Comment.created_at < end,
        )
        .scalar_subquery()
    )
    row = (await db.execute(select(highlights, bookmarks, comments))).one()
    return int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)


async def reader_month_review(
    db: AsyncSession,
    reader_id: int,
    *,
    year: int | None = None,
    month: int | None = None,
    tz: tzinfo | None = None,
    top_limit: int = 5,
) -> dict:
    """Aggregate one private calendar month of a reader's reading activity.

    Mirrors ``reader_year_review`` at month granularity, adds the immediately
    preceding month's totals for a light trend comparison, and stays strictly
    scoped to publicly-visible posts and the authenticated reader.
    """
    now = utc_now_naive()
    visibility = [
        public_post_clause(now),
    ]
    today = _local_today(tz)
    selected_year = year if year is not None else today.year
    selected_month = month if month is not None else today.month

    all_rows = await _all_history_rows(db, reader_id, visibility)
    available_months = {f"{today.year:04d}-{today.month:02d}"}
    for viewed_at, _minutes, _language in all_rows:
        local_date = _read_local_date(viewed_at, tz)
        available_months.add(f"{local_date.year:04d}-{local_date.month:02d}")

    start, end = _month_instant_bounds(selected_year, selected_month, tz)
    rows = [row for row in all_rows if start <= row[0] < end]
    active_dates, total_minutes, language_counts = _summarize_period_rows(rows, tz)
    previous_year, previous_month = (
        (selected_year - 1, 12) if selected_month == 1 else (selected_year, selected_month - 1)
    )
    previous_start, previous_end = _month_instant_bounds(previous_year, previous_month, tz)
    previous_rows = [row for row in all_rows if previous_start <= row[0] < previous_end]
    category_rows, tag_rows = await _period_taxonomy(db, reader_id, start, end, visibility, top_limit)
    highlights_count, bookmarks_count, comments_count = await _period_footprints(db, reader_id, start, end)
    top_languages = sorted(language_counts.items(), key=lambda item: (-item[1], item[0]))[:top_limit]
    return {
        "year": selected_year,
        "month": selected_month,
        "available_months": sorted(available_months, reverse=True),
        "total_posts": len(rows),
        "total_reading_minutes": total_minutes,
        "active_days": len(active_dates),
        "longest_streak": _longest_streak(active_dates),
        "top_categories": [{"name": name, "count": int(count)} for name, count in category_rows],
        "top_tags": [{"name": name, "count": int(count)} for name, count in tag_rows],
        "top_languages": [{"language": language, "count": int(count)} for language, count in top_languages],
        "highlights_count": highlights_count,
        "bookmarks_count": bookmarks_count,
        "comments_count": comments_count,
        "previous_total_posts": len(previous_rows),
        "previous_total_reading_minutes": sum(int(minutes or 0) for _, minutes, _ in previous_rows),
    }


async def reader_year_review(
    db: AsyncSession,
    reader_id: int,
    *,
    year: int | None = None,
    tz: tzinfo | None = None,
    top_limit: int = 5,
) -> dict:
    """Aggregate one private calendar year of a reader's reading activity.

    Buckets reads by the reader's local calendar (``tz``), applies the same
    public-visibility filter as the rest of the history API, and returns
    monthly volume, active days, longest streak, top taxonomy/language
    affinities, and the reader's own highlight/bookmark/comment footprint for
    the year. All aggregates are scoped strictly to ``reader_id``.
    """
    now = utc_now_naive()
    visibility = [
        public_post_clause(now),
    ]
    today = _local_today(tz)
    selected_year = year if year is not None else today.year

    # One narrow history scan drives both the year picker and the selected
    # year's aggregation (monthly counts/streaks/languages).
    all_rows = await _all_history_rows(db, reader_id, visibility)
    available_years = {today.year}
    for viewed_at, _minutes, _language in all_rows:
        available_years.add(_read_local_date(viewed_at, tz).year)

    start, end = _year_instant_bounds(selected_year, tz)
    period_rows = [row for row in all_rows if start <= row[0] < end]
    active_dates, total_minutes, language_counts = _summarize_period_rows(period_rows, tz)
    monthly_counts = [0] * 12
    for viewed_at, _minutes, _language in period_rows:
        monthly_counts[_read_local_date(viewed_at, tz).month - 1] += 1

    category_rows, tag_rows = await _period_taxonomy(db, reader_id, start, end, visibility, top_limit)
    highlights_count, bookmarks_count, comments_count = await _period_footprints(db, reader_id, start, end)

    top_languages = sorted(language_counts.items(), key=lambda item: (-item[1], item[0]))[:top_limit]
    return {
        "year": selected_year,
        "available_years": sorted(available_years, reverse=True),
        "total_posts": len(period_rows),
        "total_reading_minutes": total_minutes,
        "active_days": len(active_dates),
        "longest_streak": _longest_streak(active_dates),
        "monthly_counts": monthly_counts,
        "top_categories": [{"name": name, "count": int(count)} for name, count in category_rows],
        "top_tags": [{"name": name, "count": int(count)} for name, count in tag_rows],
        "top_languages": [{"language": language, "count": int(count)} for language, count in top_languages],
        "highlights_count": highlights_count,
        "bookmarks_count": bookmarks_count,
        "comments_count": comments_count,
    }


async def reader_followed_series_progress(
    db: AsyncSession, reader_id: int, series_list: list[models.Series]
) -> dict[str, dict]:
    """Progress for every followed series in one pass.

    Home renders every followed series' progress; asking per series was an
    N+1. Visibility is pushed into SQL and only the columns the progress
    math needs are fetched (no post bodies or metrics).
    """
    if not series_list:
        return {}
    series_ids = [series.id for series in series_list]
    now = utc_now_naive()
    post_rows = (
        await db.execute(
            select(models.Post.id, models.Post.series_id, models.Post.slug)
            .where(
                models.Post.series_id.in_(series_ids),
                public_post_clause(now),
            )
            .order_by(models.Post.series_id, models.Post.series_order, models.Post.id)
        )
    ).all()
    posts_by_series: dict[int, list[tuple[int, str]]] = {sid: [] for sid in series_ids}
    for post_id, series_id, slug in post_rows:
        if series_id in posts_by_series:
            posts_by_series[series_id].append((int(post_id), slug))
    all_post_ids = [post_id for posts in posts_by_series.values() for post_id, _slug in posts]
    read_ids: set[int] = set()
    if all_post_ids:
        read_rows = (
            await db.execute(
                select(models.ReadingHistory.post_id).where(
                    models.ReadingHistory.reader_id == reader_id,
                    models.ReadingHistory.post_id.in_(all_post_ids),
                )
            )
        ).all()
        read_ids = {int(row[0]) for row in read_rows if row[0] is not None}
    progress_by_slug: dict[str, dict] = {}
    for series in series_list:
        posts = posts_by_series.get(series.id, [])
        read_post_ids = [post_id for post_id, _slug in posts if post_id in read_ids]
        next_slug = next((slug for post_id, slug in posts if post_id not in read_ids), None)
        progress_by_slug[series.slug] = {
            "total": len(posts),
            "read_post_ids": read_post_ids,
            "read_count": len(read_post_ids),
            "next_slug": next_slug,
            "completed": next_slug is None and len(posts) > 0,
        }
    return progress_by_slug


async def reader_series_progress(db: AsyncSession, reader_id: int, series: models.Series) -> dict:
    """Compute a reader's progress through a series from their history.

    ``posts`` is the series' ordered, publicly visible posts (series_order then
    id). A post counts as read when it appears in the reader's reading_history
    (server-backed trail). Returns total count, the read post ids,
    how many are read, the first *unread* post slug (None when complete), and a
    completion flag. Public-visibility invariants hold via get_series_visible_posts.

    """
    posts = await get_series_visible_posts(db, series)
    if not posts:
        return {
            "total": 0,
            "read_post_ids": [],
            "read_count": 0,
            "next_slug": None,
            "completed": False,
        }
    post_ids = [p.id for p in posts]
    read_rows = (
        await db.execute(
            select(models.ReadingHistory.post_id).where(
                models.ReadingHistory.reader_id == reader_id,
                models.ReadingHistory.post_id.in_(post_ids),
            )
        )
    ).all()
    read_ids = {row.post_id for row in read_rows}
    next_slug = next((p.slug for p in posts if p.id not in read_ids), None)
    return {
        "total": len(posts),
        "read_post_ids": sorted(p.id for p in posts if p.id in read_ids),
        "read_count": len(read_ids),
        "next_slug": next_slug,
        "completed": next_slug is None and len(posts) > 0,
    }


async def export_reader_data(db: AsyncSession, reader_id: int) -> dict:
    """Assemble a reader's portable data bundle.

    Scoped strictly to the caller: profile, public-visible bookmarks (with
    folder name), all of the reader's own comments (any moderation status),
    and their publicly-visible reading history. Nothing cross-reader and no
    draft/scheduled-post leakage — bookmarks/history exclude non-visible posts
    (same invariants as the read paths).
    """
    account = (await db.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.id == reader_id))).scalars().first()
    account_data = {
        "email": account.email if account else None,
        "display_name": account.display_name if account else None,
        "bio": account.bio if account else None,
        "avatar_url": account.avatar_url if account else None,
        "locale": account.locale if account else None,
        # Opt-in public liked-posts flag — like the bio
        # it is the reader's own choice and belongs in their portable bundle.
        "public_likes": bool(account and account.public_likes),
        # Opt-in public bookmarks flag — like public_likes
        # it is the reader's own privacy choice and belongs in their bundle.
        "public_bookmarks": bool(account and account.public_bookmarks),
        "created_at": account.created_at.isoformat() if account and account.created_at else None,
    }

    bookmarks = []
    rows = await list_reader_bookmarks_for_export(db, reader_id)
    for post, _, folder_name, done, saved_at in rows:
        bookmarks.append(
            {
                "post_id": post.id,
                "title": post.title,
                "slug": post.slug,
                "folder_name": folder_name,
                # Queue state: whether this save is marked
                # Done or still To-read.
                "done": bool(done),
                "created_at": saved_at.isoformat() if saved_at else None,
            }
        )

    comments = []
    comment_rows = list(
        (
            await db.execute(
                select(models.Comment).where(models.Comment.reader_id == reader_id).order_by(models.Comment.created_at)
            )
        ).scalars()
    )
    # One query for all parent posts, not one db.get per comment — a prolific
    # commenter's export was O(comments) round trips on an unbounded endpoint.
    post_by_id: dict[int, models.Post] = {}
    comment_post_ids = {c.post_id for c in comment_rows if c.post_id is not None}
    if comment_post_ids:
        post_by_id = {
            p.id: p
            for p in (
                await db.execute(
                    select(models.Post).where(
                        models.Post.id.in_(comment_post_ids),
                        public_post_clause(utc_now_naive()),
                    )
                )
            )
            .scalars()
            .all()
        }
    for c in comment_rows:
        post = post_by_id.get(c.post_id)
        if c.is_approved is True:
            status = "approved"
        elif c.reviewed_at is not None:
            status = "rejected"
        else:
            status = "pending"
        comments.append(
            {
                "comment_id": c.id,
                "post_id": c.post_id,
                "post_slug": post.slug if post else None,
                "content": c.content,
                "quote": c.quote,
                "status": status,
                "created_at": c.created_at.isoformat() if c.created_at else None,
                "edited_at": c.edited_at.isoformat() if c.edited_at else None,
            }
        )

    history = []
    now = utc_now_naive()
    history_rows = (
        await db.execute(
            select(
                models.Post.id,
                models.Post.title,
                models.Post.slug,
                models.ReadingHistory.viewed_at,
            )
            .join(models.ReadingHistory, models.ReadingHistory.post_id == models.Post.id)
            .where(
                models.ReadingHistory.reader_id == reader_id,
                public_post_clause(now),
            )
            .order_by(models.ReadingHistory.viewed_at.desc())
        )
    ).all()
    for post_id, title, slug, viewed_at in history_rows:
        history.append(
            {
                "post_id": post_id,
                "title": title,
                "slug": slug,
                "viewed_at": viewed_at.isoformat() if viewed_at else None,
            }
        )

    # Reader-owned follow rows: the categories/tags/series this reader follows, with
    # the notify flag that couples a follow to push fan-out. Join names/slugs
    # in one query each so the bundle stays portable (a follow is dead weight
    # without the name of the thing followed).
    follows = {"categories": [], "tags": [], "series": []}
    cat_rows = (
        await db.execute(
            select(models.CategoryFollow, models.Category.name)
            .join(models.Category, models.CategoryFollow.category_id == models.Category.id)
            .where(models.CategoryFollow.reader_id == reader_id)
            .order_by(models.CategoryFollow.id)
        )
    ).all()
    follows["categories"] = [
        {"category_id": row.category_id, "name": name, "notify": row.notify} for row, name in cat_rows
    ]
    tag_rows = (
        await db.execute(
            select(models.TagFollow, models.Tag.name)
            .join(models.Tag, models.TagFollow.tag_id == models.Tag.id)
            .where(models.TagFollow.reader_id == reader_id)
            .order_by(models.TagFollow.id)
        )
    ).all()
    follows["tags"] = [{"tag_id": row.tag_id, "name": name, "notify": row.notify} for row, name in tag_rows]
    series_rows = (
        await db.execute(
            select(models.SeriesFollow, models.Series.title, models.Series.slug)
            .join(models.Series, models.SeriesFollow.series_id == models.Series.id)
            .where(models.SeriesFollow.reader_id == reader_id)
            .order_by(models.SeriesFollow.id)
        )
    ).all()
    follows["series"] = [
        {"series_id": row.series_id, "title": title, "slug": slug, "notify": row.notify}
        for row, title, slug in series_rows
    ]
    author_rows = (
        await db.execute(
            select(models.AuthorFollow, auth.User.display_name)
            .join(auth.User, models.AuthorFollow.author_id == auth.User.id, isouter=True)
            .where(models.AuthorFollow.reader_id == reader_id)
            .order_by(models.AuthorFollow.id)
        )
    ).all()
    follows["authors"] = [
        {
            "author_id": row.author_id,
            "display_name": display_name,
            "notify": row.notify,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row, display_name in author_rows
    ]
    reader_follow_rows = (
        await db.execute(
            select(models.ReaderFollow, auth.ReaderAccount.display_name)
            .join(auth.ReaderAccount, models.ReaderFollow.followed_id == auth.ReaderAccount.id, isouter=True)
            .where(models.ReaderFollow.reader_id == reader_id)
            .order_by(models.ReaderFollow.id)
        )
    ).all()
    follows["readers"] = [
        {
            "reader_id": row.followed_id,
            "display_name": display_name,
            "notify": row.notify,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row, display_name in reader_follow_rows
    ]

    highlight_rows = (
        await db.execute(
            select(models.ReaderHighlight, models.Post.title, models.Post.slug)
            .join(models.Post, models.Post.id == models.ReaderHighlight.post_id, isouter=True)
            .where(models.ReaderHighlight.reader_id == reader_id)
            .order_by(models.ReaderHighlight.created_at, models.ReaderHighlight.id)
        )
    ).all()
    highlights = [
        {
            "highlight_id": row.id,
            "post_id": row.post_id,
            "post_title": post_title,
            "post_slug": post_slug,
            "text": row.text,
            "note": row.note,
            "is_public": bool(row.is_public),
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row, post_title, post_slug in highlight_rows
    ]
    now_for_export = utc_now_naive()
    comment_subscription_rows = (
        await db.execute(
            select(models.CommentSubscription, models.Post.title, models.Post.slug)
            .join(models.Post, models.Post.id == models.CommentSubscription.post_id)
            .where(
                models.CommentSubscription.reader_id == reader_id,
                public_post_clause(now_for_export),
            )
            .order_by(models.CommentSubscription.created_at, models.CommentSubscription.id)
        )
    ).all()
    comment_subscriptions = [
        {
            "post_id": row.post_id,
            "post_title": post_title,
            "post_slug": post_slug,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row, post_title, post_slug in comment_subscription_rows
    ]
    block_rows = (
        await db.execute(
            select(models.ReaderBlock, auth.ReaderAccount.display_name)
            .join(auth.ReaderAccount, models.ReaderBlock.blocked_id == auth.ReaderAccount.id, isouter=True)
            .where(models.ReaderBlock.blocker_id == reader_id)
            .order_by(models.ReaderBlock.id)
        )
    ).all()
    blocks = [
        {
            "reader_id": row.blocked_id,
            "display_name": display_name,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row, display_name in block_rows
    ]

    # Notification preferences: one row per
    # reader holding every push/inbox/email kind toggle. A missing row reads as
    # all-defaults — export None so the client can distinguish "no prefs set"
    # from explicit values.
    pref = (
        (
            await db.execute(
                select(models.ReaderNotificationPref).where(models.ReaderNotificationPref.reader_id == reader_id)
            )
        )
        .scalars()
        .first()
    )
    notification_prefs = (
        {
            "new_post": pref.new_post,
            "reply": pref.reply,
            "thread_comment": pref.thread_comment,
            "mention": pref.mention,
            "reader_comment": pref.reader_comment,
            "email_new_post": pref.email_new_post,
            "email_reply": pref.email_reply,
            "email_thread_comment": pref.email_thread_comment,
            "email_mention": pref.email_mention,
            "email_weekly_digest": pref.email_weekly_digest,
            "email_monthly_recap": pref.email_monthly_recap,
            "digest_language": pref.digest_language,
        }
        if pref is not None
        else None
    )

    # Durable inbox rows: the reader's own notification
    # history — kind, title, deep link, read state. No cross-reader data.
    notification_rows = list(
        (
            await db.execute(
                select(models.ReaderNotification)
                .where(models.ReaderNotification.reader_id == reader_id)
                .order_by(models.ReaderNotification.created_at)
            )
        ).scalars()
    )
    notifications = [
        {
            "notification_id": n.id,
            "kind": n.kind,
            "title": n.title,
            "body": n.body,
            "url": n.url,
            "read_at": (n.read_at.isoformat() if n.read_at else None),
            "created_at": (n.created_at.isoformat() if n.created_at else None),
        }
        for n in notification_rows
    ]

    # Push subscriptions: which browsers/endpoints this
    # reader registered. The endpoint + created_at identify the device;
    # p256dh/auth are the encryption keys and must NOT ride a data bundle
    # (same PII-adjacent bar as a comment's reply-notify token).
    push_rows = list(
        (
            await db.execute(
                select(models.PushSubscription)
                .where(models.PushSubscription.reader_id == reader_id)
                .order_by(models.PushSubscription.id)
            )
        ).scalars()
    )
    push_subscriptions = [
        {
            "endpoint": p.endpoint,
            "created_at": (p.created_at.isoformat() if p.created_at else None),
        }
        for p in push_rows
    ]

    return {
        "account": account_data,
        # Naive UTC, matching every other timestamp in the bundle:
        # an aware "+00:00" exported_at next to zone-less created_at/viewed_at
        # made a client that parses datetimes uniformly see mixed semantics.
        #
        "exported_at": utc_now_naive().isoformat(),
        "bookmarks": bookmarks,
        # Liked posts: the durable reader likes now join the
        # bundle — publicly-visible only (same invariant as the /me/likes read
        # path), complete (never capped at the list default).
        "likes": [
            {
                "post_id": post.id,
                "title": post.title,
                "slug": post.slug,
                "liked_at": liked_at.isoformat() if liked_at else None,
            }
            for post, liked_at in await list_reader_post_likes_for_export(db, reader_id)
        ],
        "comments": comments,
        "history": history,
        "follows": follows,
        "highlights": highlights,
        "comment_subscriptions": comment_subscriptions,
        "blocks": blocks,
        "notification_prefs": notification_prefs,
        "notifications": notifications,
        "push_subscriptions": push_subscriptions,
        "saved_searches": await export_reader_saved_searches(db, reader_id),
    }


async def recommend_posts(db: AsyncSession, reader_id: int, limit: int = 6) -> list[models.Post]:
    """Personalized post recommendations from the reader's interests.

    Interest signal = the reader's publicly-visible reading history
    plus bookmarks: category and tag weights are the number of known
    posts carrying each. Candidate posts are public posts the reader has
    *not* read or bookmarked; each is scored by its shared category (×10) and
    shared tags (×2), then ranked by score desc, recency desc, id desc for a
    stable ordering. Posts with zero affinity are dropped. Only posts with
    affinity are recommended, so a cold-start reader gets an empty list (the
    frontend hides the row).
    """
    now = utc_now_naive()

    history_ids = [
        r.post_id
        for r in (
            await db.execute(select(models.ReadingHistory.post_id).where(models.ReadingHistory.reader_id == reader_id))
        ).all()
    ]
    bookmark_ids = [
        b.post_id
        for b in (
            await db.execute(select(models.ReaderBookmark.post_id).where(models.ReaderBookmark.reader_id == reader_id))
        ).all()
    ]
    known_ids = set(history_ids) | set(bookmark_ids)

    def naive_ts(value: datetime) -> datetime:
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo is not None else value

    def row_visible(published: bool | None, publish_at: datetime | None) -> bool:
        if not published:
            return False
        return publish_at is None or naive_ts(publish_at) <= now

    async def tag_ids_by_post(post_ids: list[int]) -> dict[int, list[int]]:
        if not post_ids:
            return {}
        rows = (
            await db.execute(
                select(models.post_tags.c.post_id, models.post_tags.c.tag_id).where(
                    models.post_tags.c.post_id.in_(post_ids)
                )
            )
        ).all()
        result: dict[int, list[int]] = {}
        for post_id, tag_id in rows:
            result.setdefault(post_id, []).append(tag_id)
        return result

    # Build interest weights from the reader's known (public) posts without
    # materializing their bodies.
    category_weight: dict[int, int] = {}
    tag_weight: dict[int, int] = {}
    if known_ids:
        known_id_list = list(known_ids)
        known_rows = (
            await db.execute(
                select(models.Post.id, models.Post.category_id).where(
                    models.Post.id.in_(known_id_list),
                    public_post_clause(now),
                )
            )
        ).all()
        known_tags = await tag_ids_by_post(known_id_list)
        for row in known_rows:
            if row.category_id:
                category_weight[row.category_id] = category_weight.get(row.category_id, 0) + 1
            for tag_id in known_tags.get(row.id, []):
                tag_weight[tag_id] = tag_weight.get(tag_id, 0) + 1
    if not category_weight and not tag_weight:
        return []

    # Bound the candidate scan: scoring runs in Python over lightweight columns
    # (never post bodies), then the final limit rows are loaded eagerly for the
    # response. CANDIDATE_SCAN_LIMIT keeps the pool bounded on large blogs.
    candidate_query = select(
        models.Post.id,
        models.Post.category_id,
        models.Post.published,
        models.Post.publish_at,
        models.Post.created_at,
    ).where(
        public_post_clause(now),
    )
    if known_ids:
        candidate_query = candidate_query.where(models.Post.id.notin_(list(known_ids)))
    candidate_rows = (
        await db.execute(
            candidate_query.order_by(_effective_publish_col().desc(), models.Post.id.desc()).limit(CANDIDATE_SCAN_LIMIT)
        )
    ).all()
    candidate_tags = await tag_ids_by_post([row.id for row in candidate_rows])

    def affinity(category_id: int | None, tag_ids: list[int]) -> int:
        score = 0
        if category_id:
            score += category_weight.get(category_id, 0) * 10
        for tag_id in tag_ids:
            score += tag_weight.get(tag_id, 0) * 2
        return score

    scored: list[tuple[int, datetime, int]] = []
    for row in candidate_rows:
        if not row_visible(row.published, row.publish_at):
            continue
        score = affinity(row.category_id, candidate_tags.get(row.id, []))
        if score <= 0:
            continue
        ts = row.publish_at if row.publish_at is not None else row.created_at
        effective_ts = naive_ts(ts) if ts is not None else now
        scored.append((score, effective_ts, row.id))
    scored.sort(key=lambda item: (-item[0], -item[1].timestamp(), -item[2]))
    top_ids = [item[2] for item in scored[:limit]]
    if not top_ids:
        return []
    posts_by_id = {
        post.id: post
        for post in (
            await db.execute(
                select(models.Post)
                .options(*POST_EAGER_WITH_AUTHOR, *POST_CONTENT_DEFERRED)
                .where(models.Post.id.in_(top_ids))
            )
        )
        .unique()
        .scalars()
    }
    result = [posts_by_id[post_id] for post_id in top_ids if post_id in posts_by_id]
    await _populate_post_metrics(db, result)
    return result
