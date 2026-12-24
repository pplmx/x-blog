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
        # The worker is already the async execution context; run the fan-out
        # inline instead of enqueueing another publish job per post.
        claimed = await maybe_notify_due_scheduled_posts(db, limit=None, defer_fanout=False)
        await db.commit()
    if claimed:
        logger.info("scheduled_post_fanout", extra={"claimed": claimed})
    return claimed


async def publish_fanout(post_id: int) -> dict[str, object]:
    """Worker job body: deliver inbox/push/newsletter for one published post."""
    from app.repositories._base import _reload_post_eager, is_publicly_visible
    from app.repositories.notifications import fanout_published_post

    async with AsyncSessionLocal() as db:
        post = await _reload_post_eager(db, post_id)
        if post is None or not is_publicly_visible(post):
            return {"post_id": post_id, "skipped": True}
        await fanout_published_post(db, post, logger, unbounded_push=True)
        return {"post_id": post_id, "slug": post.slug}


async def comment_approval_fanout(comment_ids: list[int]) -> int:
    """Worker job body: run approval notifications for a batch of comments."""
    from sqlalchemy import select

    from app import models
    from app.services.comments import _notify_comment_approved

    notified = 0
    async with AsyncSessionLocal() as db:
        comments = (await db.scalars(select(models.Comment).where(models.Comment.id.in_(comment_ids)))).all()
        for comment in comments:
            if comment.is_approved:
                await _notify_comment_approved(db, comment)
                await db.commit()
                notified += 1
    return notified


async def retry_new_post_push(post_id: int, endpoints: list[str]) -> dict[str, int]:
    """Worker job body: finish pushes skipped by an inline request budget."""
    from sqlalchemy import select

    from app import models
    from app.infra.webpush import (
        dispatch_to_subscriptions,
        new_post_push_payload,
        vapid_configured,
    )
    from app.repositories._base import _reload_post_eager, is_publicly_visible

    if not vapid_configured() or not endpoints:
        return {"sent": 0, "failed": 0, "removed": 0, "skipped": 0}
    async with AsyncSessionLocal() as db:
        post = await _reload_post_eager(db, post_id)
        if post is None or not is_publicly_visible(post):
            return {"sent": 0, "failed": 0, "removed": 0, "skipped": 0}
        subscriptions = list(
            (
                await db.scalars(select(models.PushSubscription).where(models.PushSubscription.endpoint.in_(endpoints)))
            ).all()
        )
        # The inline dispatch skipped these endpoints on a request budget, not
        # on recipient consent. Re-apply the reader-level opt-out and
        # deactivated-account gates before the worker dials them.
        reader_ids = {sub.reader_id for sub in subscriptions if sub.reader_id is not None}
        if reader_ids:
            opted_out = set(
                (
                    await db.scalars(
                        select(models.ReaderNotificationPref.reader_id).where(
                            models.ReaderNotificationPref.reader_id.in_(reader_ids),
                            models.ReaderNotificationPref.new_post.is_(False),
                        )
                    )
                ).all()
            )
            deactivated = set(
                (
                    await db.scalars(
                        select(models.ReaderAccount.id).where(
                            models.ReaderAccount.id.in_(reader_ids),
                            models.ReaderAccount.is_active.is_(False),
                        )
                    )
                ).all()
            )
            subscriptions = [
                sub for sub in subscriptions if sub.reader_id not in opted_out and sub.reader_id not in deactivated
            ]
        return await dispatch_to_subscriptions(
            subscriptions,
            new_post_push_payload(post),
            db,
            logger,
            time_budget=None,
        )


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
