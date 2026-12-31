"""Web Push subscription data access for reader and admin tables."""

from __future__ import annotations

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models


async def get_push_subscription_by_endpoint(
    db: AsyncSession,
    endpoint: str,
) -> models.PushSubscription | None:
    return (
        await db.execute(select(models.PushSubscription).where(models.PushSubscription.endpoint == endpoint))
    ).scalar_one_or_none()


async def count_push_subscriptions_for_reader(db: AsyncSession, reader_id: int) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(models.PushSubscription)
                .where(models.PushSubscription.reader_id == reader_id)
            )
        ).scalar_one()
    )


async def count_anonymous_push_subscriptions_for_ip(db: AsyncSession, ip_key: str) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(models.PushSubscription)
                .where(
                    models.PushSubscription.reader_id.is_(None),
                    models.PushSubscription.ip_key == ip_key,
                )
            )
        ).scalar_one()
    )


async def list_push_subscriptions(db: AsyncSession) -> list[models.PushSubscription]:
    """All deliverable subscriptions: anonymous rows plus rows bound to active readers."""
    return list(
        (
            await db.execute(
                select(models.PushSubscription)
                .outerjoin(auth.ReaderAccount, auth.ReaderAccount.id == models.PushSubscription.reader_id)
                .where(
                    or_(
                        models.PushSubscription.reader_id.is_(None),
                        auth.ReaderAccount.is_active.is_(True),
                    )
                )
            )
        )
        .scalars()
        .all()
    )


async def delete_push_subscription_by_proof(
    db: AsyncSession,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
) -> None:
    await db.execute(
        delete(models.PushSubscription).where(
            models.PushSubscription.endpoint == endpoint,
            models.PushSubscription.p256dh == p256dh,
            models.PushSubscription.auth == auth,
        )
    )


async def list_admin_push_subscriptions(
    db: AsyncSession,
    user_id: int,
) -> list[models.AdminPushSubscription]:
    rows = (
        (
            await db.execute(
                select(models.AdminPushSubscription)
                .where(models.AdminPushSubscription.user_id == user_id)
                .order_by(models.AdminPushSubscription.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


async def get_admin_push_subscription_by_endpoint(
    db: AsyncSession,
    endpoint: str,
) -> models.AdminPushSubscription | None:
    return (
        await db.execute(select(models.AdminPushSubscription).where(models.AdminPushSubscription.endpoint == endpoint))
    ).scalar_one_or_none()


async def delete_admin_push_subscription(
    db: AsyncSession,
    *,
    endpoint: str,
    user_id: int,
) -> None:
    await db.execute(
        delete(models.AdminPushSubscription).where(
            models.AdminPushSubscription.endpoint == endpoint,
            models.AdminPushSubscription.user_id == user_id,
        )
    )
