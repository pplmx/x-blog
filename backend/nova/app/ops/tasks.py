"""Procrastinate task definitions for the periodic worker.

The app stays importable under SQLite (tests import the task bodies), but the
worker refuses to start without PostgreSQL — Procrastinate stores its jobs and
periodic schedule in Postgres.
"""

from __future__ import annotations

import os

import procrastinate

from app.core.config import settings
from app.middleware.logging import get_logger
from app.ops.periodic import (
    notify_due_scheduled_posts,
    publish_websub_pending,
    send_monthly_reading_recap,
    send_weekly_digest,
)

logger = get_logger(__name__)


def conninfo() -> str:
    """Normalize the app's SQLAlchemy URL to a libpq conninfo string."""
    url = settings.database_url
    for prefix in (
        "postgresql+asyncpg://",
        "postgresql+psycopg2://",
        "postgresql+psycopg://",
    ):
        if url.startswith(prefix):
            return "postgresql://" + url.split("://", 1)[1]
    return url


app = procrastinate.App(
    connector=procrastinate.PsycopgConnector(conninfo=conninfo()),
    import_paths=["app.ops.tasks"],
)


@app.periodic(
    cron=os.getenv("SCHEDULED_POSTS_CRON", "* * * * *"),
    periodic_id="scheduled-posts",
)
@app.task(name="xblog.scheduled_posts_fanout")
async def scheduled_posts_fanout(timestamp: int) -> int:
    """Every minute: announce scheduled posts whose publish_at has crossed."""
    del timestamp  # Procrastinate's periodic protocol injects the tick time.
    return await notify_due_scheduled_posts()


@app.periodic(
    cron=os.getenv("WEEKLY_DIGEST_CRON", "0 8 * * 1"),
    periodic_id="weekly-digest",
    tzinfo=os.getenv("WEEKLY_DIGEST_TIMEZONE", "Asia/Shanghai"),
)
@app.task(name="xblog.weekly_digest")
async def weekly_digest(timestamp: int) -> dict[str, object]:
    """Monday morning digest; the digest's advisory lock makes overlap safe."""
    del timestamp  # Procrastinate's periodic protocol injects the tick time.
    return await send_weekly_digest()


@app.periodic(
    cron=os.getenv("MONTHLY_READING_RECAP_CRON", "0 9 1 * *"),
    periodic_id="monthly-reading-recap",
    tzinfo=os.getenv("WEEKLY_DIGEST_TIMEZONE", "Asia/Shanghai"),
)
@app.task(name="xblog.monthly_reading_recap")
async def monthly_reading_recap(timestamp: int) -> dict[str, object]:
    """Monthly personal reading recap; advisory lock makes overlap safe."""
    del timestamp  # Procrastinate's periodic protocol injects the tick time.
    return await send_monthly_reading_recap()


@app.periodic(
    cron=os.getenv("WEBSUB_PUBLISH_CRON", "* * * * *"),
    periodic_id="websub-publish",
)
@app.task(name="xblog.websub_publish")
async def websub_publish(timestamp: int) -> dict[str, object]:
    """Announce newly-visible posts to the configured WebSub hub."""
    del timestamp  # Procrastinate's periodic protocol injects the tick time.
    return await publish_websub_pending()
