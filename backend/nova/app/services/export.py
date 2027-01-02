"""Streaming CSV row sources for the admin export endpoints.

The routers keep HTTP validation, headers and chunked encoding; the paged
database queries and row shaping live here so exports stream without
materializing every ORM row in memory.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app import models
from app.repositories._base import POST_EAGER_CATEGORY_TAGS, public_post_clause
from app.services.analytics import utc_now_naive

__all__ = [
    "EXPORT_PAGE_SIZE",
    "iter_comment_csv_rows",
    "iter_newsletter_csv_rows",
    "iter_post_csv_rows",
]

EXPORT_PAGE_SIZE = 500


# Characters that make a cell a formula in spreadsheet applications
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value: object) -> object:
    """Neutralize spreadsheet formula injection in user-controlled CSV fields.

    Cells beginning with =, +, -, @, tab or CR are treated as formulas by
    Excel/LibreOffice. Prefixing with a single quote renders them as text.
    """
    if isinstance(value, str) and value.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def _csv_status(post: models.Post, now: datetime) -> str:
    """CSV Status cell, aligned with the read-path semantics: a published post
    whose ``publish_at`` is still in the future reads "scheduled" — it is not
    live yet — not "published"."""
    if not post.published:
        return "draft"
    return "scheduled" if post.publish_at and post.publish_at > now else "published"


async def iter_post_csv_rows(
    db: AsyncSession,
    *,
    status: str | None,
    start: datetime | None,
    end: datetime | None,
    limit: int,
) -> AsyncIterator[list[int | object | str]]:
    now = utc_now_naive()
    # Never transfer full article bodies for a metadata-only CSV export.
    stmt = select(models.Post).options(defer(models.Post.content))
    if status == "published":
        # Live now only: a published-flag row with a future publish_at is
        # "scheduled" (same split as the admin list endpoint and _csv_status).
        stmt = stmt.where(public_post_clause(now))
    elif status == "draft":
        stmt = stmt.where(or_(models.Post.published.is_(False), models.Post.published.is_(None)))
    elif status == "scheduled":
        # "Scheduled" means actually going live: published AND not yet its
        # publish time. A future-publish_at DRAFT never goes live, so it does
        # not belong under this filter.
        stmt = stmt.where(models.Post.published.is_(True), models.Post.publish_at > now)
    if start is not None:
        stmt = stmt.where(models.Post.created_at >= start)
    if end is not None:
        stmt = stmt.where(models.Post.created_at <= end)

    # category/tags are read per row below; eager-load so a page of posts stays
    # a handful of queries instead of ~2 lazy loads per row.
    # Deterministic order: without an ORDER BY, the LIMIT-selected subset above
    # the cap is chosen by the query plan — unreproducible, and the remainder is
    # unreachable. Post.id desc is cheap (PK index) and matches the
    # tiebreak idiom (the sibling comments export already orders by created_at).
    # Keyset page by id because the tags eager-load is a joined collection,
    # which yield_per refuses; id-desc keyset keeps the same deterministic
    # order and one bounded query per page.
    remaining = limit
    last_id: int | None = None
    while remaining > 0:
        page_stmt = stmt if last_id is None else stmt.where(models.Post.id < last_id)
        want = min(EXPORT_PAGE_SIZE, remaining)
        page_stmt = page_stmt.options(*POST_EAGER_CATEGORY_TAGS).order_by(models.Post.id.desc()).limit(want)
        page = (await db.execute(page_stmt)).unique().scalars().all()
        if not page:
            return
        for post in page:
            last_id = post.id
            yield [
                post.id,
                _csv_safe(post.title),
                _csv_safe(post.slug),
                _csv_safe(post.excerpt or ""),
                _csv_safe(post.category.name if post.category else ""),
                _csv_safe(",".join(t.name for t in post.tags)),
                post.views or 0,
                post.likes or 0,
                _csv_status(post, now),
                "yes" if post.pinned else "no",
                post.publish_at.isoformat() if post.publish_at else "",
                post.created_at.isoformat() if post.created_at else "",
            ]
        remaining -= len(page)
        if len(page) < want:
            return


async def iter_newsletter_csv_rows(
    db: AsyncSession,
    *,
    status: str | None,
    start: datetime | None,
    end: datetime | None,
    limit: int,
) -> AsyncIterator[list[int | object | str]]:
    stmt = select(models.NewsletterSubscriber).options(defer(models.NewsletterSubscriber.token))
    if status == "confirmed":
        stmt = stmt.where(models.NewsletterSubscriber.is_confirmed.is_(True))
    elif status == "pending":
        stmt = stmt.where(
            models.NewsletterSubscriber.is_confirmed.is_(False),
            models.NewsletterSubscriber.unsubscribed_at.is_(None),
        )
    if start is not None:
        stmt = stmt.where(models.NewsletterSubscriber.created_at >= start)
    if end is not None:
        stmt = stmt.where(models.NewsletterSubscriber.created_at <= end)
    stmt = (
        stmt.order_by(
            models.NewsletterSubscriber.created_at.desc(),
            models.NewsletterSubscriber.id.desc(),
        )
        .limit(limit)
        .execution_options(yield_per=EXPORT_PAGE_SIZE)
    )

    results = await db.stream_scalars(stmt)
    async for subscriber in results:
        yield [
            subscriber.id,
            _csv_safe(subscriber.email),
            (
                "unsubscribed"
                if subscriber.unsubscribed_at is not None
                else "confirmed"
                if subscriber.is_confirmed
                else "pending"
            ),
            "yes" if subscriber.digest_weekly else "no",
            subscriber.confirmed_at.isoformat() if subscriber.confirmed_at else "",
            subscriber.unsubscribed_at.isoformat() if subscriber.unsubscribed_at else "",
            subscriber.created_at.isoformat() if subscriber.created_at else "",
        ]


async def iter_comment_csv_rows(
    db: AsyncSession,
    *,
    is_approved: bool | None,
    start: datetime | None,
    end: datetime | None,
    limit: int,
) -> AsyncIterator[list[int | object | str]]:
    stmt = select(models.Comment)
    if is_approved is not None:
        stmt = stmt.where(models.Comment.is_approved.is_(is_approved))
    if start is not None:
        stmt = stmt.where(models.Comment.created_at >= start)
    if end is not None:
        stmt = stmt.where(models.Comment.created_at <= end)

    # Scalar-only query (no joined collections), so streaming scalar rows via
    # yield_per batches the result instead of materializing the whole result
    # set for the CSV pass (the posts export keysets by id because its tags
    # eager-load is a collection, which yield_per refuses). Same
    # created_at-desc order as before.
    stmt = (
        stmt.order_by(models.Comment.created_at.desc(), models.Comment.id.desc())
        .limit(limit)
        .execution_options(yield_per=EXPORT_PAGE_SIZE)
    )

    results = await db.stream_scalars(stmt)
    async for comment in results:
        yield [
            comment.id,
            comment.post_id,
            _csv_safe(comment.nickname),
            _csv_safe(comment.email or ""),
            _csv_safe(comment.content),
            "approved" if comment.is_approved else "pending",
            comment.created_at.isoformat() if comment.created_at else "",
        ]
