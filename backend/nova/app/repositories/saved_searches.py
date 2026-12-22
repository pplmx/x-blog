"""Reader saved search filters and new-post alert matching."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models

from ._base import effective_publish_ts

MAX_SAVED_SEARCHES_PER_READER = 50


def _parse_bound(value: str) -> datetime | None:
    """Parse a stored ISO date bound to naive UTC; malformed values match all."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def saved_search_matches_post(search: models.ReaderSavedSearch, post: models.Post) -> bool:
    """Whether a published post matches one saved search's filters.

    Used by the new-post fan-out. The query check is a case-insensitive
    all-terms-in-title/excerpt/content/audio-transcript match (the same public
    fields the search page indexes), while taxonomy/author/language/date
    filters match exactly against the post's eager-loaded relationships.
    """
    terms = [term.casefold() for term in (search.q or "").split() if term]
    if terms:
        haystack = "\n".join(
            [post.title or "", post.excerpt or "", post.content or "", post.audio_transcript or ""]
        ).casefold()
        if not all(term in haystack for term in terms):
            return False
    if search.category:
        category = getattr(post, "category", None)
        if category is None or (category.name or "").casefold() != search.category.casefold():
            return False
    if search.tag:
        tags = getattr(post, "tags", None) or []
        if not any((tag.name or "").casefold() == search.tag.casefold() for tag in tags):
            return False
    if search.series:
        series = getattr(post, "series", None)
        if series is None or (series.slug or "").casefold() != search.series.casefold():
            return False
    if search.author_id is not None and getattr(post, "author_id", None) != search.author_id:
        return False
    if search.language and (post.language or "") != search.language:
        return False
    if search.date_from or search.date_to:
        published_at = effective_publish_ts(post)
        if search.date_from:
            lower = _parse_bound(search.date_from)
            if lower is not None and published_at < lower:
                return False
        if search.date_to:
            upper_raw = search.date_to
            if len(upper_raw) == 10:
                upper_raw = f"{upper_raw}T23:59:59.999999"
            upper = _parse_bound(upper_raw)
            if upper is not None and published_at > upper:
                return False
    return True


async def list_reader_saved_searches(db: AsyncSession, reader_id: int) -> list[models.ReaderSavedSearch]:
    rows = await db.scalars(
        select(models.ReaderSavedSearch)
        .where(models.ReaderSavedSearch.reader_id == reader_id)
        .order_by(models.ReaderSavedSearch.created_at.desc(), models.ReaderSavedSearch.id.desc())
    )
    return list(rows.all())


async def create_reader_saved_search(
    db: AsyncSession, reader_id: int, fields: dict
) -> tuple[models.ReaderSavedSearch | None, bool]:
    """Create a saved search; returns (row, created).

    Duplicate names return the existing row with created=False; the per-reader
    cap returns (None, False).
    """
    name = str(fields["name"]).strip()
    existing = (
        await db.scalars(
            select(models.ReaderSavedSearch).where(
                models.ReaderSavedSearch.reader_id == reader_id,
                models.ReaderSavedSearch.name == name,
            )
        )
    ).first()
    if existing:
        return existing, False
    count = (
        await db.execute(
            select(func.count())
            .select_from(models.ReaderSavedSearch)
            .where(models.ReaderSavedSearch.reader_id == reader_id)
        )
    ).scalar_one()
    if count >= MAX_SAVED_SEARCHES_PER_READER:
        return None, False
    row = models.ReaderSavedSearch(reader_id=reader_id, **{**fields, "name": name})
    db.add(row)
    try:
        await db.commit()
        await db.refresh(row)
        return row, True
    except IntegrityError:
        await db.rollback()
        existing = (
            await db.scalars(
                select(models.ReaderSavedSearch).where(
                    models.ReaderSavedSearch.reader_id == reader_id,
                    models.ReaderSavedSearch.name == name,
                )
            )
        ).first()
        if existing:
            return existing, False
        raise


async def get_reader_saved_search(db: AsyncSession, reader_id: int, search_id: int) -> models.ReaderSavedSearch | None:
    return (
        await db.scalars(
            select(models.ReaderSavedSearch).where(
                models.ReaderSavedSearch.id == search_id,
                models.ReaderSavedSearch.reader_id == reader_id,
            )
        )
    ).first()


async def set_reader_saved_search_notify(
    db: AsyncSession, reader_id: int, search_id: int, notify: bool
) -> models.ReaderSavedSearch | None:
    row = await get_reader_saved_search(db, reader_id, search_id)
    if row is None:
        return None
    row.notify = bool(notify)
    await db.commit()
    await db.refresh(row)
    return row


async def delete_reader_saved_search(db: AsyncSession, reader_id: int, search_id: int) -> bool:
    row = await get_reader_saved_search(db, reader_id, search_id)
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    return True


async def matching_saved_search_reader_ids(db: AsyncSession, post: models.Post) -> set[int]:
    """Reader ids whose notifying saved searches match a newly published post."""
    rows = await db.scalars(select(models.ReaderSavedSearch).where(models.ReaderSavedSearch.notify.is_(True)))
    return {row.reader_id for row in rows.all() if saved_search_matches_post(row, post)}


async def export_reader_saved_searches(db: AsyncSession, reader_id: int) -> list[dict]:
    rows = await list_reader_saved_searches(db, reader_id)
    return [
        {
            "id": row.id,
            "name": row.name,
            "q": row.q,
            "category": row.category,
            "tag": row.tag,
            "series": row.series,
            "author_id": row.author_id,
            "language": row.language,
            "sort": row.sort,
            "date_from": row.date_from,
            "date_to": row.date_to,
            "notify": bool(row.notify),
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
