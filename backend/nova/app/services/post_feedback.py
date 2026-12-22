"""Anonymous aggregate helpfulness feedback for public posts.

Counts only — no reader identifiers, IP addresses, or per-visitor rows are
stored. Writes use the same atomic-update + insert-retry pattern as search
logging so concurrent first votes cannot lose an increment.
"""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models

__all__ = ["get_counts", "record_vote"]


async def get_counts(db: AsyncSession, post_id: int) -> tuple[int, int]:
    """Return ``(helpful_count, unhelpful_count)`` from a saved post's row."""
    row = (
        await db.execute(
            select(models.PostFeedback.helpful_count, models.PostFeedback.unhelpful_count).where(
                models.PostFeedback.post_id == post_id
            )
        )
    ).one_or_none()
    if row is None:
        return 0, 0
    return int(row[0]), int(row[1])


async def record_vote(db: AsyncSession, post_id: int, *, helpful: bool) -> tuple[int, int]:
    """Atomically increment one counter and return the settled counts."""
    column = models.PostFeedback.helpful_count if helpful else models.PostFeedback.unhelpful_count
    values = {column.name: column + 1}
    bumped = cast(
        CursorResult[Any],
        await db.execute(update(models.PostFeedback).where(models.PostFeedback.post_id == post_id).values(**values)),
    )
    try:
        if bumped.rowcount == 0:
            db.add(
                models.PostFeedback(
                    post_id=post_id,
                    helpful_count=1 if helpful else 0,
                    unhelpful_count=0 if helpful else 1,
                )
            )
        await db.commit()
    except IntegrityError:
        # Two first votes raced on the same post: the other request inserted
        # the row between our UPDATE-miss and INSERT. Roll back and re-apply
        # the atomic increment so the vote is never dropped.
        await db.rollback()
        await db.execute(update(models.PostFeedback).where(models.PostFeedback.post_id == post_id).values(**values))
        await db.commit()
    return await get_counts(db, post_id)
