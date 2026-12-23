"""Periodic job bodies shared by the Procrastinate worker and tests.

Kept separate from ``app.ops.tasks`` so the database work can be exercised without
opening a Procrastinate app or a PostgreSQL pool.
"""

from __future__ import annotations

from app.core.database import AsyncSessionLocal
from app.middleware.logging import get_logger
from app.repositories.notifications import maybe_notify_due_scheduled_posts
from app.services.digest import send_weekly_digest as _send_weekly_digest
from app.services.reading_recap import send_monthly_reading_recap as _send_monthly_reading_recap
from app.services.websub import publish_websub as _publish_websub

logger = get_logger(__name__)


async def notify_due_scheduled_posts() -> int:
    """Claim and fan out every scheduled post whose publish time has passed."""
    async with AsyncSessionLocal() as db:
        claimed = await maybe_notify_due_scheduled_posts(db, limit=None)
        await db.commit()
    if claimed:
        logger.info("scheduled_post_fanout", extra={"claimed": claimed})
    return claimed


async def send_weekly_digest() -> dict[str, object]:
    """Run the weekly digest; the digest's own advisory lock guards overlap."""
    async with AsyncSessionLocal() as db:
        summary = await _send_weekly_digest(db)
    logger.info("weekly_digest_ran", extra={"summary": summary})
    return summary


async def send_monthly_reading_recap() -> dict[str, object]:
    """Run the monthly personal reading recap (advisory lock guards overlap)."""
    async with AsyncSessionLocal() as db:
        summary = await _send_monthly_reading_recap(db)
    logger.info("monthly_reading_recap_ran", extra={"summary": summary})
    return summary


async def publish_websub_pending() -> dict[str, object]:
    """Publish newly-visible posts to the default-off WebSub hub when configured."""
    async with AsyncSessionLocal() as db:
        summary = await _publish_websub(db)
    if not summary.get("skipped"):
        logger.info("websub_publish_ran", extra={"summary": summary})
    return summary
