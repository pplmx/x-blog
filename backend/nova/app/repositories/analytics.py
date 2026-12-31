"""Admin dashboard analytics stats (views, trends, comment activity)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models

from ._base import public_post_clause, utc_now_naive


async def get_blog_stats(db: AsyncSession) -> dict:
    """Aggregate public-surface counters for ``/api/stats`` in one query.

    Drafts, scheduled posts, unapproved comments and private counters must not
    leak through the unauthenticated endpoint: totals cover publicly visible
    posts only and approved comments on those posts only.
    """
    now = utc_now_naive()
    public = public_post_clause(now)
    public_comments = (
        select(func.count(models.Comment.id))
        .join(models.Post, models.Post.id == models.Comment.post_id)
        .where(models.Comment.is_approved.is_(True), public)
        .scalar_subquery()
    )
    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(case((public, 1), else_=0)), 0),
                func.coalesce(func.sum(case((public, 1), else_=0)), 0),
                func.coalesce(func.sum(case((public, func.coalesce(models.Post.views, 0)), else_=0)), 0),
                func.coalesce(func.sum(case((public, func.coalesce(models.Post.likes, 0)), else_=0)), 0),
                select(func.count(models.Category.id)).scalar_subquery(),
                select(func.count(models.Tag.id)).scalar_subquery(),
                public_comments,
            )
        )
    ).one()
    return {
        "total_posts": int(row[0] or 0),
        "published_posts": int(row[1] or 0),
        "scheduled_posts": 0,
        "total_views": int(row[2] or 0),
        "total_likes": int(row[3] or 0),
        "total_categories": int(row[4] or 0),
        "total_tags": int(row[5] or 0),
        "total_comments": int(row[6] or 0),
    }


async def get_admin_blog_stats(db: AsyncSession) -> dict:
    """Unfiltered counters for the admin dashboard (all post/comment states)."""
    now = utc_now_naive()
    row = (
        await db.execute(
            select(
                func.count(models.Post.id),
                func.coalesce(func.sum(case((public_post_clause(now), 1), else_=0)), 0),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                and_(
                                    models.Post.published.is_(True),
                                    models.Post.publish_at.is_not(None),
                                    models.Post.publish_at > now,
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(func.sum(func.coalesce(models.Post.views, 0)), 0),
                func.coalesce(func.sum(func.coalesce(models.Post.likes, 0)), 0),
                select(func.count(models.Category.id)).scalar_subquery(),
                select(func.count(models.Tag.id)).scalar_subquery(),
                select(func.count(models.Comment.id)).scalar_subquery(),
            )
        )
    ).one()
    return {
        "total_posts": int(row[0] or 0),
        "published_posts": int(row[1] or 0),
        "scheduled_posts": int(row[2] or 0),
        "total_views": int(row[3] or 0),
        "total_likes": int(row[4] or 0),
        "total_categories": int(row[5] or 0),
        "total_tags": int(row[6] or 0),
        "total_comments": int(row[7] or 0),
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

    daily = models.PostViewsDaily
    recent_sum = func.coalesce(func.sum(case((daily.day >= recent_start, daily.views), else_=0)), 0).label("recent")
    previous_sum = func.coalesce(
        func.sum(case((and_(daily.day >= previous_start, daily.day <= previous_end), daily.views), else_=0)),
        0,
    ).label("previous")
    aggregated = (
        select(daily.post_id, recent_sum, previous_sum)
        .where(daily.day >= previous_start, daily.day <= today)
        .group_by(daily.post_id)
        .subquery()
    )
    ratio = (aggregated.c.recent - aggregated.c.previous) * 1.0 / aggregated.c.previous
    declining_rows = (
        await db.execute(
            select(
                models.Post.id,
                models.Post.title,
                models.Post.slug,
                aggregated.c.recent,
                aggregated.c.previous,
            )
            .join(aggregated, aggregated.c.post_id == models.Post.id)
            .where(
                public_post_clause(now),
                aggregated.c.previous >= min_previous_views,
                aggregated.c.recent < aggregated.c.previous,
            )
            .order_by(
                ratio.asc(),
                (aggregated.c.previous - aggregated.c.recent).desc(),
                models.Post.id.asc(),
            )
            .limit(limit)
        )
    ).all()
    declining: list[dict[str, Any]] = []
    for post_id, title, slug, recent_value, previous_value in declining_rows:
        prev = int(previous_value or 0)
        current = int(recent_value or 0)
        declining.append(
            {
                "id": post_id,
                "title": title,
                "slug": slug,
                "recent_views": current,
                "previous_views": prev,
                "change_pct": round((current - prev) / prev * 100, 1),
            }
        )

    last_updated_expr = func.coalesce(models.Post.updated_at, models.Post.created_at)
    stale_rows = (
        await db.execute(
            select(
                models.Post.id,
                models.Post.title,
                models.Post.slug,
                models.Post.views,
                last_updated_expr,
            )
            .where(
                public_post_clause(now),
                last_updated_expr.isnot(None),
                last_updated_expr <= now - timedelta(days=stale_days),
            )
            .order_by(
                func.coalesce(models.Post.views, 0).desc(),
                last_updated_expr.asc(),
                models.Post.id.asc(),
            )
            .limit(limit)
        )
    ).all()
    stale: list[dict[str, Any]] = []
    for post_id, title, slug, views, last_updated_raw in stale_rows:
        last_updated = _naive_utc(last_updated_raw)
        if last_updated is None:
            continue
        stale.append(
            {
                "id": post_id,
                "title": title,
                "slug": slug,
                "views": int(views or 0),
                "last_updated_at": last_updated,
                "days_since_update": (now - last_updated).days,
            }
        )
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
    now = utc_now_naive()
    today = now.date()
    first = today - timedelta(days=days - 1)
    public = public_post_clause(now)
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
            .join(models.Post, models.Post.id == models.Comment.post_id)
            .where(
                models.Comment.is_approved.is_(True),
                models.Comment.created_at >= first_dt,
                models.Comment.created_at < end_dt,
                public,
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
                public,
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
