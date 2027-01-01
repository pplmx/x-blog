"""Guest newsletter lifecycle, cadence, admin management and digest overview.

The router keeps only HTTP validation and response shapes. Double opt-in,
consent-restart gating, confirmation-email best-effort delivery, admin
filtering and digest aggregates live here so the public token flow and the
operator surface share one service boundary.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from secrets import token_urlsafe
from typing import Any, cast

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.infra.emailer import send_newsletter_confirm_email
from app.middleware.logging import get_logger
from app.repositories import newsletter as newsletter_repo
from app.repositories._base import utc_now_naive

logger = get_logger(__name__)

SUBSCRIBE_MESSAGE = "If this email is new, a confirmation link is on its way"

__all__ = [
    "SUBSCRIBE_MESSAGE",
    "DigestOverview",
    "NewsletterError",
    "confirm_subscription",
    "delete_subscriber",
    "digest_overview",
    "list_admin_subscribers",
    "set_digest",
    "set_digest_language",
    "subscribe",
    "unsubscribe",
]


class NewsletterError(Exception):
    """Domain failure the router maps to an HTTP error."""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class DigestOverview:
    reader_digest_subscribers: int
    guest_digest_subscribers: int
    last_sent_at: datetime | None
    window_posts: int


async def _send_confirmation_email(email: str, token: str) -> None:
    # Best-effort: a delivery failure never becomes an error for the
    # subscriber; SMTP unconfigured -> the address just stays pending.
    try:
        await asyncio.to_thread(send_newsletter_confirm_email, email, token)
    except Exception:
        logger.exception("newsletter confirmation email failed for %s", email)


async def subscribe(
    db: AsyncSession,
    email: str,
    digest_weekly: bool = False,
    digest_language: str | None = None,
) -> None:
    """Record the email and send a double opt-in confirmation link.

    Anti-abuse (security review): the confirmation email fires ONLY when a NEW
    row is created or an explicitly UNSUBSCRIBED one re-subscribes. A pending or
    confirmed address is never re-emailed, so a single attacker cannot turn
    each of N subscribe calls into N outbound mails to a victim address.

    The unsubscribed re-subscribe branch is required consent semantics:
    reactivation needs a FRESH double-opt-in, never a replay of the cancelled
    address's old confirmation link. A concurrent unique-email race reuses the
    winner's row without sending a second mail.
    """
    normalized = email.strip().lower()
    row = await newsletter_repo.get_newsletter_subscriber_by_email(db, normalized)
    if row is None:
        row = models.NewsletterSubscriber(
            email=normalized,
            token=token_urlsafe(32),
            is_confirmed=False,
            digest_weekly=digest_weekly,
            digest_language=digest_language,
        )
        db.add(row)
        try:
            await db.commit()
        except IntegrityError:
            # A concurrent subscribe won the unique-email race; reuse the row
            # that other request created (it is pending, and it is the one to
            # send its own confirmation — so this request must NOT also mail,
            # or the address gets two confirmation links).
            await db.rollback()
            row = await newsletter_repo.get_newsletter_subscriber_by_email(db, normalized)
            if row is None:  # shared-unique race with no winner observable here — treat as transient failure
                raise
        else:
            await db.refresh(row)
            await _send_confirmation_email(normalized, row.token)
    elif row.unsubscribed_at is not None:
        # A deliberately cancelled address re-subscribes the RIGHT way: a fresh
        # token + a fresh double-opt-in email, so replaying the old confirmation
        # link can never silently flip it back to subscribed. CAS on the
        # observed unsubscribed_at so concurrent resubmits rotate the token
        # once and only the winner sends the confirmation mail.
        new_token = token_urlsafe(32)
        result = cast(
            CursorResult[Any],
            await db.execute(
                update(models.NewsletterSubscriber)
                .where(
                    models.NewsletterSubscriber.id == row.id,
                    models.NewsletterSubscriber.unsubscribed_at == row.unsubscribed_at,
                )
                .values(
                    is_confirmed=False,
                    confirmed_at=None,
                    unsubscribed_at=None,
                    digest_weekly=digest_weekly,
                    digest_language=digest_language,
                    token=new_token,
                )
                .execution_options(synchronize_session=False)
            ),
        )
        if result.rowcount:
            await db.commit()
            await _send_confirmation_email(normalized, new_token)
            return
        await db.rollback()
        return


async def confirm_subscription(db: AsyncSession, token: str) -> models.NewsletterSubscriber:
    row = await newsletter_repo.get_newsletter_subscriber_by_token(db, token)
    if row is None:
        raise NewsletterError("Invalid token", status_code=404)
    # Consent restart gate: an explicitly unsubscribed address must NOT be
    # re-activated by replaying its OLD confirmation link with no fresh
    # opt-in email; only a pending address confirms from its original email.
    if row.unsubscribed_at is not None:
        raise NewsletterError(
            "This address was unsubscribed. Please subscribe again to reactivate",
            status_code=400,
        )
    if not row.is_confirmed:
        now = utc_now_naive()
        # Conditional write, not a read-modify-write: a concurrent unsubscribe
        # that stamps unsubscribed_at must win instead of being overwritten by
        # a stale ORM assignment (which left both is_confirmed and
        # unsubscribed_at true/set).
        result = cast(
            CursorResult[Any],
            await db.execute(
                update(models.NewsletterSubscriber)
                .where(
                    models.NewsletterSubscriber.id == row.id,
                    models.NewsletterSubscriber.token == token,
                    models.NewsletterSubscriber.is_confirmed.is_(False),
                    models.NewsletterSubscriber.unsubscribed_at.is_(None),
                )
                .values(is_confirmed=True, confirmed_at=now)
                .execution_options(synchronize_session=False)
            ),
        )
        await db.commit()
        if result.rowcount:
            await db.refresh(row)
            return row
        reloaded = (
            (
                await db.execute(
                    select(models.NewsletterSubscriber)
                    .where(models.NewsletterSubscriber.token == token)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .first()
        )
        if reloaded is None:
            raise NewsletterError("Invalid token", status_code=404)
        if reloaded.unsubscribed_at is not None:
            raise NewsletterError(
                "This address was unsubscribed. Please subscribe again to reactivate",
                status_code=400,
            )
        return reloaded
    return row


async def unsubscribe(db: AsyncSession, token: str) -> None:
    row = await newsletter_repo.get_newsletter_subscriber_by_token(db, token)
    if row is None:
        raise NewsletterError("Invalid token", status_code=404)
    # Stamp revocation on every unsubscribe (pending or confirmed) so an old
    # confirm link cannot re-activate the address. The conditional update is
    # keyed by the current token so a rotated-token resubscribe cannot be
    # revoked by an old link racing it.
    result = cast(
        CursorResult[Any],
        await db.execute(
            update(models.NewsletterSubscriber)
            .where(
                models.NewsletterSubscriber.id == row.id,
                models.NewsletterSubscriber.token == token,
            )
            .values(is_confirmed=False, confirmed_at=None, unsubscribed_at=utc_now_naive())
            .execution_options(synchronize_session=False)
        ),
    )
    await db.commit()
    if not result.rowcount:
        raise NewsletterError("Invalid token", status_code=404)
    await db.refresh(row)


async def set_digest_language(db: AsyncSession, token: str, language: str | None) -> None:
    row = await newsletter_repo.get_newsletter_subscriber_by_token(db, token)
    if row is None:
        raise NewsletterError("Invalid token", status_code=404)
    if row.digest_language != language:
        row.digest_language = language
        await db.commit()


async def set_digest(db: AsyncSession, token: str, enabled: bool) -> None:
    row = await newsletter_repo.get_newsletter_subscriber_by_token(db, token)
    if row is None:
        raise NewsletterError("Invalid token", status_code=404)
    if row.digest_weekly != enabled:
        row.digest_weekly = enabled
        await db.commit()


async def list_admin_subscribers(
    db: AsyncSession,
    *,
    status: str | None,
    q: str | None,
    page: int,
    limit: int,
) -> tuple[list[models.NewsletterSubscriber], int]:
    return await newsletter_repo.list_admin_newsletter_subscribers(
        db,
        status=status,
        q=q,
        page=page,
        limit=limit,
    )


async def delete_subscriber(db: AsyncSession, subscriber_id: int) -> None:
    if not await newsletter_repo.delete_newsletter_subscriber(db, subscriber_id):
        raise NewsletterError("Subscriber not found", status_code=404)


async def digest_overview(db: AsyncSession) -> DigestOverview:
    from app.services.digest import collect_digest_posts

    now_naive = utc_now_naive()
    return DigestOverview(
        reader_digest_subscribers=await newsletter_repo.count_reader_digest_subscribers(db),
        guest_digest_subscribers=await newsletter_repo.count_guest_digest_subscribers(db),
        last_sent_at=await newsletter_repo.latest_digest_sent_at(db),
        window_posts=len(await collect_digest_posts(db, now_naive)),
    )
