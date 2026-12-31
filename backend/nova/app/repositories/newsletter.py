"""Newsletter subscriber queries, admin listing and digest aggregates."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models

from ._base import escape_like_pattern


async def get_newsletter_subscriber_by_email(
    db: AsyncSession,
    email: str,
) -> models.NewsletterSubscriber | None:
    return (
        await db.execute(select(models.NewsletterSubscriber).where(models.NewsletterSubscriber.email == email))
    ).scalar_one_or_none()


async def get_newsletter_subscriber_by_token(
    db: AsyncSession,
    token: str,
) -> models.NewsletterSubscriber | None:
    return (
        await db.execute(select(models.NewsletterSubscriber).where(models.NewsletterSubscriber.token == token))
    ).scalar_one_or_none()


async def list_admin_newsletter_subscribers(
    db: AsyncSession,
    *,
    status: str | None,
    q: str | None,
    page: int,
    limit: int,
) -> tuple[list[models.NewsletterSubscriber], int]:
    """Paginated admin listing with status filter and literal email search."""
    stmt = select(models.NewsletterSubscriber)
    if status == "confirmed":
        stmt = stmt.where(models.NewsletterSubscriber.is_confirmed.is_(True))
    elif status == "pending":
        stmt = stmt.where(
            models.NewsletterSubscriber.is_confirmed.is_(False),
            models.NewsletterSubscriber.unsubscribed_at.is_(None),
        )
    if q:
        # Literal substring match: % and _ in the term must not act as wildcards.
        stmt = stmt.where(models.NewsletterSubscriber.email.ilike(f"%{escape_like_pattern(q)}%", escape="\\"))
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(
                    models.NewsletterSubscriber.created_at.desc(),
                    models.NewsletterSubscriber.id.desc(),
                )
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total


async def delete_newsletter_subscriber(db: AsyncSession, subscriber_id: int) -> bool:
    """Delete one subscriber row; False when the id does not exist."""
    row = await db.get(models.NewsletterSubscriber, subscriber_id)
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    return True


async def count_reader_digest_subscribers(db: AsyncSession) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(auth.ReaderAccount)
                .join(
                    models.ReaderNotificationPref,
                    models.ReaderNotificationPref.reader_id == auth.ReaderAccount.id,
                )
                .where(
                    auth.ReaderAccount.is_active.is_(True),
                    models.ReaderNotificationPref.email_weekly_digest.is_(True),
                )
            )
        ).scalar_one()
    )


async def count_guest_digest_subscribers(db: AsyncSession) -> int:
    newsletter_count = int(
        (
            await db.execute(
                select(func.count())
                .select_from(models.NewsletterSubscriber)
                .where(
                    models.NewsletterSubscriber.is_confirmed.is_(True),
                    models.NewsletterSubscriber.unsubscribed_at.is_(None),
                    models.NewsletterSubscriber.digest_weekly.is_(True),
                )
            )
        ).scalar_one()
    )
    thread_count = int(
        (
            await db.execute(
                select(func.count())
                .select_from(models.GuestCommentSubscription)
                .where(
                    models.GuestCommentSubscription.is_confirmed.is_(True),
                    models.GuestCommentSubscription.unsubscribed_at.is_(None),
                    models.GuestCommentSubscription.digest_weekly.is_(True),
                )
            )
        ).scalar_one()
    )
    return newsletter_count + thread_count


async def latest_digest_sent_at(db: AsyncSession) -> datetime | None:
    """Most recent digest_sent_at across reader prefs and both guest digest tables."""
    reader_ts = (await db.execute(select(func.max(models.ReaderNotificationPref.digest_sent_at)))).scalar_one_or_none()
    guest_ts = (await db.execute(select(func.max(models.NewsletterSubscriber.digest_sent_at)))).scalar_one_or_none()
    thread_ts = (
        await db.execute(select(func.max(models.GuestCommentSubscription.digest_sent_at)))
    ).scalar_one_or_none()
    return max((ts for ts in (reader_ts, guest_ts, thread_ts) if ts is not None), default=None)
