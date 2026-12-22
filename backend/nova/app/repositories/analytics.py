"""Admin dashboard analytics stats (views, trends, comment activity)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models

from ._base import utc_now_naive


async def get_blog_stats(db: AsyncSession) -> dict:
    """Aggregate counters for the public stats endpoint."""
    total_posts = (await db.execute(select(func.count(models.Post.id)))).scalar() or 0
    now = utc_now_naive()
    published_posts = (
        await db.execute(
            select(func.count(models.Post.id)).where(
                models.Post.published.is_(True),
                or_(models.Post.publish_at.is_(None), models.Post.publish_at <= now),
            )
        )
    ).scalar() or 0
    scheduled_posts = (
        await db.execute(
            select(func.count(models.Post.id)).where(
                models.Post.published.is_(True),
                models.Post.publish_at > now,
            )
        )
    ).scalar() or 0
    total_categories = (await db.execute(select(func.count(models.Category.id)))).scalar() or 0
    total_tags = (await db.execute(select(func.count(models.Tag.id)))).scalar() or 0
    total_comments = (await db.execute(select(func.count(models.Comment.id)))).scalar() or 0
    total_views = (await db.execute(select(func.sum(models.Post.views)))).scalar() or 0
    total_likes = (await db.execute(select(func.sum(models.Post.likes)))).scalar() or 0
    return {
        "total_posts": int(total_posts),
        "published_posts": int(published_posts),
        "scheduled_posts": int(scheduled_posts),
        "total_categories": int(total_categories),
        "total_tags": int(total_tags),
        "total_comments": int(total_comments),
        "total_views": int(total_views),
        "total_likes": int(total_likes),
    }


async def get_daily_views_stats(db: AsyncSession, days: int = 30) -> dict:
    """Reading-trend series + in-period top posts for the admin dashboard.

    ``series`` is every calendar day in [today-days+1, today] with its total
    views (zero-filled so the chart is a continuous axis). ``top_posts`` is the
    top 5 posts by in-period views (title/slug for deep links). The table only
    tracks forward from when the feature shipped — no backfill of the historic
    counter (honest, documented).
    """
    today = utc_now_naive().date()
    first = today - timedelta(days=days - 1)

    rows = (
        await db.execute(
            select(models.PostViewsDaily.day, func.sum(models.PostViewsDaily.views))
            .where(models.PostViewsDaily.day >= first)
            .group_by(models.PostViewsDaily.day)
        )
    ).all()
    by_day = {day: int(total) for day, total in rows}
    day = first
    series = []
    while day <= today:
        series.append({"day": day.isoformat(), "views": by_day.get(day, 0)})
        day += timedelta(days=1)

    top = (
        await db.execute(
            select(
                models.Post.id,
                models.Post.title,
                models.Post.slug,
                func.coalesce(func.sum(models.PostViewsDaily.views), 0).label("views"),
            )
            .join(models.PostViewsDaily, models.PostViewsDaily.post_id == models.Post.id)
            .where(models.PostViewsDaily.day >= first)
            .group_by(models.Post.id, models.Post.title, models.Post.slug)
            .order_by(func.sum(models.PostViewsDaily.views).desc())
            .limit(5)
        )
    ).all()

    return {
        "days": days,
        "total": sum(by_day.values()),
        "series": series,
        "top_posts": [{"id": row[0], "title": row[1], "slug": row[2], "views": int(row[3])} for row in top],
    }


def _naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(tz=UTC).replace(tzinfo=None)
    return value


def _is_public_post(
    published: bool | None,
    publish_at: datetime | None,
    created_at: datetime | None,
    now: datetime,
) -> bool:
    if not published:
        return False
    scheduled = _naive_utc(publish_at) or _naive_utc(created_at)
    return scheduled is None or scheduled <= now


async def get_content_decay_report(
    db: AsyncSession,
    *,
    days: int = 30,
    stale_days: int = 180,
    min_previous_views: int = 5,
    limit: int = 10,
) -> dict:
    """Compare recent vs previous windows and list stale published posts.

    ``declining`` includes only publicly-visible posts with at least
    ``min_previous_views`` in the previous window whose recent views fell;
    ``stale`` lists public posts whose latest update is at least ``stale_days``
    old, ordered by total views. Both are bounded by ``limit``.
    """
    now = utc_now_naive()
    today = now.date()
    recent_start = today - timedelta(days=days - 1)
    previous_start = recent_start - timedelta(days=days)
    previous_end = recent_start - timedelta(days=1)

    daily_rows = (
        await db.execute(
            select(
                models.PostViewsDaily.post_id,
                models.PostViewsDaily.day,
                models.PostViewsDaily.views,
            ).where(
                models.PostViewsDaily.day >= previous_start,
                models.PostViewsDaily.day <= today,
            )
        )
    ).all()
    previous: dict[int, int] = {}
    recent: dict[int, int] = {}
    for post_id, day, views in daily_rows:
        if day >= recent_start:
            recent[post_id] = recent.get(post_id, 0) + int(views)
        elif previous_start <= day <= previous_end:
            previous[post_id] = previous.get(post_id, 0) + int(views)

    candidate_ids = [
        post_id for post_id, prev in previous.items() if prev >= min_previous_views and recent.get(post_id, 0) < prev
    ]
    declining: list[dict[str, Any]] = []
    if candidate_ids:
        post_rows = (
            await db.execute(
                select(
                    models.Post.id,
                    models.Post.title,
                    models.Post.slug,
                    models.Post.published,
                    models.Post.publish_at,
                    models.Post.created_at,
                ).where(models.Post.id.in_(candidate_ids))
            )
        ).all()
        by_id = {row[0]: row for row in post_rows}
        for post_id in candidate_ids:
            row = by_id.get(post_id)
            if row is None or not _is_public_post(row[3], row[4], row[5], now):
                continue
            prev = previous[post_id]
            current = recent.get(post_id, 0)
            declining.append(
                {
                    "id": row[0],
                    "title": row[1],
                    "slug": row[2],
                    "recent_views": current,
                    "previous_views": prev,
                    "change_pct": round((current - prev) / prev * 100, 1),
                }
            )
    declining.sort(key=lambda item: (item["change_pct"], -(item["previous_views"] - item["recent_views"]), item["id"]))
    declining = declining[:limit]

    post_rows = (
        await db.execute(
            select(
                models.Post.id,
                models.Post.title,
                models.Post.slug,
                models.Post.views,
                models.Post.published,
                models.Post.publish_at,
                models.Post.created_at,
                models.Post.updated_at,
            ).where(models.Post.published.is_(True))
        )
    ).all()
    stale: list[dict[str, Any]] = []
    for post_id, title, slug, views, published, publish_at, created_at, updated_at in post_rows:
        if not _is_public_post(published, publish_at, created_at, now):
            continue
        last_updated = _naive_utc(updated_at) or _naive_utc(created_at)
        if last_updated is None:
            continue
        age_days = (now - last_updated).days
        if age_days < stale_days:
            continue
        stale.append(
            {
                "id": post_id,
                "title": title,
                "slug": slug,
                "views": int(views or 0),
                "last_updated_at": last_updated,
                "days_since_update": age_days,
            }
        )
    stale.sort(key=lambda item: (-item["views"], -item["days_since_update"], item["id"]))
    stale = stale[:limit]
    return {
        "days": days,
        "stale_days": stale_days,
        "min_previous_views": min_previous_views,
        "declining": declining,
        "stale": stale,
    }


async def get_post_views_trend(db: AsyncSession, post_id: int, days: int = 30) -> dict:
    """Per-post daily reading series for the admin post editor.

    Same zero-filled calendar axis as :func:`get_daily_views_stats`, but scoped
    to a single post, so the operator sees whether that post is gaining or
    decaying readership (answer: keep promoting it / follow up / retire). Reads
    the same ``post_views_daily`` table (tracks forward only, no backfill).
    The caller is responsible for 404ing an unknown post.
    """
    today = utc_now_naive().date()
    first = today - timedelta(days=days - 1)

    rows = (
        await db.execute(
            select(models.PostViewsDaily.day, models.PostViewsDaily.views).where(
                models.PostViewsDaily.post_id == post_id,
                models.PostViewsDaily.day >= first,
            )
        )
    ).all()
    by_day = {day: int(views) for day, views in rows}
    day = first
    series = []
    while day <= today:
        series.append({"day": day.isoformat(), "views": by_day.get(day, 0)})
        day += timedelta(days=1)

    return {
        "post_id": post_id,
        "days": days,
        "total": sum(by_day.values()),
        "series": series,
    }


async def get_feedback_stats(db: AsyncSession, limit: int = 5) -> dict:
    """Aggregate anonymous helpfulness totals and lowest-rated posts."""
    total_row = (
        await db.execute(
            select(
                func.coalesce(func.sum(models.PostFeedback.helpful_count), 0),
                func.coalesce(func.sum(models.PostFeedback.unhelpful_count), 0),
            )
        )
    ).one()
    helpful = int(total_row[0])
    unhelpful = int(total_row[1])
    total_votes = helpful + unhelpful
    votes = models.PostFeedback.helpful_count + models.PostFeedback.unhelpful_count
    ratio = models.PostFeedback.helpful_count * 1.0 / votes
    rows = (
        await db.execute(
            select(
                models.Post.id,
                models.Post.title,
                models.Post.slug,
                models.PostFeedback.helpful_count,
                models.PostFeedback.unhelpful_count,
            )
            .join(models.PostFeedback, models.PostFeedback.post_id == models.Post.id)
            .where(votes > 0)
            .order_by(ratio.asc(), votes.desc(), models.Post.id.desc())
            .limit(limit)
        )
    ).all()
    return {
        "helpful_count": helpful,
        "unhelpful_count": unhelpful,
        "total_votes": total_votes,
        "low_rated": [
            {
                "id": row[0],
                "title": row[1],
                "slug": row[2],
                "helpful_count": int(row[3]),
                "unhelpful_count": int(row[4]),
            }
            for row in rows
        ],
    }


async def get_comment_activity_stats(db: AsyncSession, days: int = 30) -> dict:
    """Comment-activity series + in-period top posts for the admin dashboard.

    The engagement axis (distinct from views/searches/follows): per-day counts of
    approved, publicly visible comments plus the posts that draw the most
    discussion in the period. ``series`` is a zero-filled calendar-axis.
    """
    today = utc_now_naive().date()
    first = today - timedelta(days=days - 1)
    # Naive-UTC datetime bounds for the filtered range. Comparing against the
    # real timestamp (not `date(created_at) >= 'YYYY-MM-DD'` string comparison)
    # is portable: PG has no `date >= text` operator (SQLite silently coerces).
    first_dt = datetime(first.year, first.month, first.day)
    end_dt = datetime(
        (today + timedelta(days=1)).year, (today + timedelta(days=1)).month, (today + timedelta(days=1)).day
    )

    rows = (
        await db.execute(
            select(func.date(models.Comment.created_at).label("day"), func.count(models.Comment.id))
            .where(
                models.Comment.is_approved.is_(True),
                models.Comment.created_at >= first_dt,
                models.Comment.created_at < end_dt,
            )
            .group_by(func.date(models.Comment.created_at))
        )
    ).all()
    by_day = {str(day): int(count) for day, count in rows}
    day = first
    series = []
    while day <= today:
        series.append({"day": day.isoformat(), "count": by_day.get(day.isoformat(), 0)})
        day += timedelta(days=1)

    top = (
        await db.execute(
            select(models.Post.id, models.Post.title, models.Post.slug, func.count(models.Comment.id))
            .join(models.Comment, models.Comment.post_id == models.Post.id)
            .where(
                models.Comment.is_approved.is_(True),
                models.Comment.created_at >= first_dt,
                models.Comment.created_at < end_dt,
            )
            .group_by(models.Post.id, models.Post.title, models.Post.slug)
            .order_by(func.count(models.Comment.id).desc())
            .limit(5)
        )
    ).all()

    # Authoritative pending-queue count for the dashboard: this admin-scoped endpoint is where the moderation backlog
    # belongs, mirroring the non-leak posture everywhere else. The public
    # /api/stats previously exposed the same count to anonymous visitors (a
    # moderation-state oracle) so the public field was dropped.
    pending_count = (
        await db.execute(
            select(func.count(models.Comment.id)).where(
                models.Comment.is_approved == False,  # noqa: E712
                models.Comment.reviewed_at.is_(None),
            )
        )
    ).scalar() or 0

    return {
        "days": days,
        "total": sum(by_day.values()),
        "series": series,
        "top_posts": [{"id": pid, "title": title, "slug": slug, "count": int(c)} for pid, title, slug, c in top],
        "pending_count": int(pending_count),
    }
