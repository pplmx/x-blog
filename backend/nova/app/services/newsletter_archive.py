"""Public weekly newsletter archive built from existing public posts.

Each issue corresponds to one Monday-Sunday calendar week in the same
``WEEKLY_DIGEST_TIMEZONE`` the weekly digest job uses, so readers who missed a
digest can browse the same weekly grouping without exposing any subscriber or
delivery data. Only publicly visible posts are included; weeks with no visible
posts are omitted.
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.repositories._base import utc_now_naive

__all__ = ["list_archive_issues"]


@lru_cache(maxsize=4)
def _archive_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        # A typo in the env var must not 500 the archive; fall back to the
        # documented default rather than silently using UTC.
        return ZoneInfo("Asia/Shanghai")


def _timezone_name() -> str:
    return (os.getenv("WEEKLY_DIGEST_TIMEZONE") or "Asia/Shanghai").strip() or "Asia/Shanghai"


def _naive_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _week_bounds(local_date: date) -> tuple[date, date]:
    start = local_date - timedelta(days=local_date.weekday())
    return start, start + timedelta(days=6)


async def list_archive_issues(
    db: AsyncSession,
    *,
    page: int = 1,
    limit: int = 10,
    language: str | None = None,
) -> tuple[list[dict], int]:
    """Return one page of weekly archive issues + total issue count."""
    now = utc_now_naive()
    rows = (
        await db.execute(
            select(
                models.Post.id,
                models.Post.title,
                models.Post.slug,
                models.Post.excerpt,
                models.Post.language,
                models.Post.publish_at,
                models.Post.created_at,
            )
            .where(models.Post.published.is_(True))
            .order_by(models.Post.id.asc())
        )
    ).all()

    zone = _archive_timezone(_timezone_name())
    # week_start -> [(effective UTC, post_id, serialized post)] so each issue's
    # posts can be sorted newest-first without carrying a private sort key.
    posts_by_week: dict[date, list[tuple[datetime, int, dict[str, Any]]]] = {}
    for post_id, title, slug, excerpt, post_language, publish_at, created_at in rows:
        if language and post_language != language:
            continue
        effective = _naive_utc(publish_at) or _naive_utc(created_at)
        if effective is None or effective > now:
            continue
        local_date = effective.replace(tzinfo=UTC).astimezone(zone).date()
        week_start, _week_end = _week_bounds(local_date)
        posts_by_week.setdefault(week_start, []).append(
            (
                effective,
                post_id,
                {
                    "id": post_id,
                    "title": title,
                    "slug": slug,
                    "excerpt": excerpt,
                    "language": post_language or "zh",
                    "published_at": effective,
                },
            )
        )

    issues: list[dict[str, Any]] = []
    for week_start in sorted(posts_by_week, reverse=True):
        entries = sorted(posts_by_week[week_start], key=lambda item: (item[0], item[1]), reverse=True)
        week_end = week_start + timedelta(days=6)
        issues.append(
            {
                "week_number": int(week_start.isocalendar().week),
                "week_start": week_start,
                "week_end": week_end,
                "posts": [post for _effective, _post_id, post in entries],
            }
        )

    total = len(issues)
    start = max(0, (page - 1) * limit)
    return issues[start : start + limit], total
