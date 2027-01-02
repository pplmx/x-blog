"""Comment-thread subscriptions (reader and guest)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app import models

from ._base import (
    POST_EAGER_CATEGORY_TAGS,
    _commit_reader_upsert,
    is_publicly_visible,
    public_post_clause,
    utc_now_naive,
)


async def get_comment_subscription(db: AsyncSession, reader_id: int, post_id: int) -> models.CommentSubscription | None:
    """Return the reader's thread subscription for a post, or None."""
    return (
        (
            await db.execute(
                select(models.CommentSubscription).where(
                    models.CommentSubscription.reader_id == reader_id,
                    models.CommentSubscription.post_id == post_id,
                )
            )
        )
        .scalars()
        .first()
    )


async def add_comment_subscription(
    db: AsyncSession, reader_id: int, post_id: int
) -> tuple[models.CommentSubscription, bool]:
    """Follow a post's comment thread; returns (subscription, created).

    Idempotent: re-subscribing an existing follow returns the existing row
    with created=False (mirrors add_reader_bookmark's merge-friendly contract).
    """
    existing = await get_comment_subscription(db, reader_id, post_id)
    if existing:
        return existing, False
    subscription = models.CommentSubscription(reader_id=reader_id, post_id=post_id)
    db.add(subscription)
    if await _commit_reader_upsert(db):
        await db.refresh(subscription)
        return subscription, True
    existing = await get_comment_subscription(db, reader_id, post_id)
    if existing:
        return existing, False
    raise RuntimeError("thread subscription insert lost the unique-key race but no row was found")


async def remove_comment_subscription(db: AsyncSession, reader_id: int, post_id: int) -> bool:
    """Unfollow a post's comment thread; returns True if one was removed."""
    subscription = await get_comment_subscription(db, reader_id, post_id)
    if not subscription:
        return False
    await db.delete(subscription)
    await db.commit()
    return True


async def get_guest_comment_subscription(
    db: AsyncSession, email: str, post_id: int
) -> models.GuestCommentSubscription | None:
    """Return the guest thread-subscription row for an (email, post), or None."""
    return (
        (
            await db.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == email,
                    models.GuestCommentSubscription.post_id == post_id,
                )
            )
        )
        .scalars()
        .first()
    )


async def add_guest_comment_subscription(
    db: AsyncSession, email: str, post_id: int, digest_weekly: bool = False
) -> tuple[models.GuestCommentSubscription, bool, bool]:
    """Record a guest's intent to follow a post's thread.

    Returns ``(row, created, needs_opt_in_email)``. Idempotent per (email,
    post): a pending/confirmed resubscribe returns the existing row with
    ``needs_opt_in_email=False`` and its confirm state unchanged — so a
    repeated subscribe never idempotently re-confirms and never mails twice.
    A DELIBERATELY UNSUBSCRIBED address (``unsubscribed_at`` set) starts a
    FRESH consent cycle (mirroring the newsletter):
    token rotated, consent reset, ``needs_opt_in_email=True`` so the endpoint
    sends one new double-opt-in email and the old link can never re-activate.
    ``email`` is the caller's already-lowercased value; token is a fresh opaque
    secret (no-enumeration). ``digest_weekly`` is the
    follower's cadence; a plain resubscribe never overrides the stored choice,
    but a re-activation re-records it like the newsletter does.
    """
    from secrets import token_urlsafe

    existing = await get_guest_comment_subscription(db, email, post_id)
    if existing:
        if existing.unsubscribed_at is not None:
            observed_unsubscribed = existing.unsubscribed_at
            rotated = cast(
                CursorResult[Any],
                await db.execute(
                    update(models.GuestCommentSubscription)
                    .where(
                        models.GuestCommentSubscription.id == existing.id,
                        models.GuestCommentSubscription.unsubscribed_at == observed_unsubscribed,
                    )
                    .values(
                        is_confirmed=False,
                        confirmed_at=None,
                        unsubscribed_at=None,
                        digest_weekly=digest_weekly,
                        token=token_urlsafe(32),
                    )
                    .execution_options(synchronize_session=False)
                ),
            )
            if rotated.rowcount:
                await db.commit()
                await db.refresh(existing)
                return existing, True, True
            await db.rollback()
            winner = await get_guest_comment_subscription(db, email, post_id)
            if winner is not None:
                return winner, False, False
            raise RuntimeError("guest thread subscription resubscribe lost its row")
        return existing, False, False
    row = models.GuestCommentSubscription(
        email=email, post_id=post_id, token=token_urlsafe(32), digest_weekly=digest_weekly
    )
    db.add(row)
    if await _commit_reader_upsert(db):
        await db.refresh(row)
        return row, True, True
    existing = await get_guest_comment_subscription(db, email, post_id)
    if existing:
        return existing, False, False
    raise RuntimeError("guest thread subscription insert lost the unique-key race but no row was found")


async def get_guest_comment_subscription_by_token(
    db: AsyncSession, token: str
) -> models.GuestCommentSubscription | None:
    """The guest thread-subscription row owning ``token``, or None (no oracle)."""
    return (
        (
            await db.execute(
                select(models.GuestCommentSubscription).where(models.GuestCommentSubscription.token == token)
            )
        )
        .scalars()
        .first()
    )


async def confirm_guest_comment_subscription(db: AsyncSession, token: str) -> bool:
    """Flip a guest thread-subscription to confirmed via its token. Idempotent.

    Consent restart gate (mirroring the newsletter):
    an address the holder explicitly unsubscribed must NOT be re-activated by
    replaying its ORIGINAL confirmation link — re-activation starts over via a
    fresh subscribe (fresh token + fresh double-opt-in email). The gate raises
    ValueError so the router answers 400 like the newsletter; an unknown token
    stays the no-oracle False (404).
    """
    row = await get_guest_comment_subscription_by_token(db, token)
    if row is None:
        return False
    if row.unsubscribed_at is not None:
        raise ValueError("This address was unsubscribed. Please subscribe again to reactivate")
    if not row.is_confirmed:
        now = datetime.now(UTC).replace(tzinfo=None)
        # Conditional write prevents a concurrent unsubscribe from being
        # overwritten by a stale confirm read-modify-write.
        result = cast(
            CursorResult[Any],
            await db.execute(
                update(models.GuestCommentSubscription)
                .where(
                    models.GuestCommentSubscription.id == row.id,
                    models.GuestCommentSubscription.token == token,
                    models.GuestCommentSubscription.is_confirmed.is_(False),
                    models.GuestCommentSubscription.unsubscribed_at.is_(None),
                )
                .values(is_confirmed=True, confirmed_at=now)
                .execution_options(synchronize_session=False)
            ),
        )
        await db.commit()
        if result.rowcount:
            await db.refresh(row)
            return True
        reloaded = (
            (
                await db.execute(
                    select(models.GuestCommentSubscription)
                    .where(models.GuestCommentSubscription.token == token)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .first()
        )
        if reloaded is None:
            return False
        if reloaded.unsubscribed_at is not None:
            raise ValueError("This address was unsubscribed. Please subscribe again to reactivate")
    return True


async def unsubscribe_guest_comment_subscription(db: AsyncSession, token: str) -> bool:
    """Flip a guest thread-subscription's consent off via its token. Idempotent."""
    row = await get_guest_comment_subscription_by_token(db, token)
    if row is None:
        return False
    # Consent-restart marker: the holder cancelled it, so a replayed confirm
    # link must never flip this back on — including a pending row whose
    # original confirmation link was never clicked. Keyed by the current
    # token so a rotated-token resubscribe cannot be revoked by an old link.
    result = cast(
        CursorResult[Any],
        await db.execute(
            update(models.GuestCommentSubscription)
            .where(
                models.GuestCommentSubscription.id == row.id,
                models.GuestCommentSubscription.token == token,
            )
            .values(
                is_confirmed=False,
                confirmed_at=None,
                unsubscribed_at=datetime.now(UTC).replace(tzinfo=None),
            )
            .execution_options(synchronize_session=False)
        ),
    )
    await db.commit()
    if not result.rowcount:
        return False
    await db.refresh(row)
    return True


async def list_confirmed_guest_comment_subscribers(
    db: AsyncSession, post_id: int
) -> list[models.GuestCommentSubscription]:
    """Confirmed guest followers of a post's thread (for the approval fan-out).

    Only per-comment rows are returned: a follower on the weekly digest cadence
    (``digest_weekly``) is excluded here because the weekly job covers
    them, so exactly one channel serves a subscriber parity.
    """
    return list(
        (
            await db.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.post_id == post_id,
                    models.GuestCommentSubscription.is_confirmed.is_(True),
                    models.GuestCommentSubscription.unsubscribed_at.is_(None),
                    models.GuestCommentSubscription.digest_weekly.is_(False),
                )
            )
        ).scalars()
    )


async def set_guest_thread_digest(db: AsyncSession, token: str, digest_weekly: bool) -> bool:
    """Flip a guest thread-subscription's cadence (weekly vs per-comment) via its
    token. Idempotent; False on an unknown token (no oracle)."""
    row = await get_guest_comment_subscription_by_token(db, token)
    if row is None:
        return False
    if row.digest_weekly != digest_weekly:
        row.digest_weekly = digest_weekly
        await db.commit()
    return True


async def list_confirmed_guest_thread_digest_subs(
    db: AsyncSession, now: datetime | None = None
) -> list[models.GuestCommentSubscription]:
    """Confirmed guest thread-followers on the weekly cadence whose followed
    post is currently publicly visible (used by the weekly comment-digest job).

    Visibility is joined into the same query so follow rows that outlive a
    post's public state never leak comments or add an extra round trip."""
    return list(
        (
            await db.execute(
                select(models.GuestCommentSubscription)
                .join(models.Post, models.Post.id == models.GuestCommentSubscription.post_id)
                .where(
                    models.GuestCommentSubscription.is_confirmed.is_(True),
                    models.GuestCommentSubscription.unsubscribed_at.is_(None),
                    models.GuestCommentSubscription.digest_weekly.is_(True),
                    public_post_clause(now),
                )
            )
        ).scalars()
    )


async def list_reader_comment_subscriptions(
    db: AsyncSession, reader_id: int, page: int = 1, limit: int = 100
) -> tuple[list[models.Post], int]:
    """The posts whose threads a reader follows, *publicly visible* only, paginated.

    Same invariant as list_reader_bookmarks: a followed post that became a
    draft/private/scheduled must not leak on this read path — it simply stops
    appearing (the follow row is kept; the reader can re-see it, and
    unsubscribe, once the post is public again). Visibility is pushed into SQL
    so pages are stable; returns (items, total) with bounded paging.
    Newest follow first.
    """
    now = utc_now_naive()
    query = (
        select(models.Post)
        .join(models.CommentSubscription, models.CommentSubscription.post_id == models.Post.id)
        .where(
            models.CommentSubscription.reader_id == reader_id,
            public_post_clause(now),
        )
    )
    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    rows = list(
        (
            await db.execute(
                query.options(*POST_EAGER_CATEGORY_TAGS)
                .order_by(
                    models.CommentSubscription.created_at.desc(),
                    models.CommentSubscription.id.desc(),  # id tiebreak
                )
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .unique()
        .scalars()
    )
    return [p for p in rows if is_publicly_visible(p)], total


async def comment_subscription_reader_ids(db: AsyncSession, post_id: int) -> list[int]:
    """Distinct reader_ids following a post's comment thread (fan-out target).

    Deduplicates in SQL in case future rows ever violate the ORM guard; the
    caller subtracts the comment author's own reader_id before dispatching.
    """
    return [
        row[0]
        for row in (
            await db.execute(
                select(models.CommentSubscription.reader_id)
                .where(models.CommentSubscription.post_id == post_id)
                .distinct()
            )
        ).all()
    ]
