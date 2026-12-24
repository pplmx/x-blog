"""Procrastinate task definitions for the periodic worker.

The app stays importable under SQLite (tests import the task bodies), but the
worker refuses to start without PostgreSQL — Procrastinate stores its jobs and
periodic schedule in Postgres.
"""

from __future__ import annotations

import os

import procrastinate

from app.core.config import digest_timezone_name, libpq_url, settings
from app.middleware.logging import get_logger
from app.ops.periodic import comment_approval_fanout as _comment_approval_fanout
from app.ops.periodic import (
    notify_due_scheduled_posts,
    publish_websub_pending,
    send_monthly_reading_recap,
    send_weekly_digest,
)
from app.ops.periodic import publish_fanout as _publish_fanout
from app.ops.periodic import retry_new_post_push as _retry_new_post_push

logger = get_logger(__name__)


def conninfo() -> str:
    """Normalize the app's SQLAlchemy URL to a libpq conninfo string."""
    return libpq_url(settings.database_url)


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


@app.task(name="xblog.publish_fanout")
async def publish_fanout(post_id: int) -> dict[str, object]:
    """Deliver inbox/push/newsletter for one published post."""
    return await _publish_fanout(post_id)


@app.task(name="xblog.comment_approval_fanout")
async def comment_approval_fanout(comment_ids: list[int]) -> int:
    """Deliver reply/thread/mention notifications for approved comments."""
    return await _comment_approval_fanout(comment_ids)


@app.task(name="xblog.retry_new_post_push")
async def retry_new_post_push(post_id: int, endpoints: list[str]) -> dict[str, int]:
    """Finish pushes skipped by an inline request wall-clock budget."""
    return await _retry_new_post_push(post_id, endpoints)


@app.periodic(
    cron=os.getenv("WEEKLY_DIGEST_CRON", "0 8 * * 1"),
    periodic_id="weekly-digest",
    tzinfo=digest_timezone_name(),
)
@app.task(name="xblog.weekly_digest")
async def weekly_digest(timestamp: int) -> dict[str, object]:
    """Monday morning digest; the digest's advisory lock makes overlap safe."""
    del timestamp  # Procrastinate's periodic protocol injects the tick time.
    return await send_weekly_digest()


@app.periodic(
    cron=os.getenv("MONTHLY_READING_RECAP_CRON", "0 9 1 * *"),
    periodic_id="monthly-reading-recap",
    tzinfo=digest_timezone_name(),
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
