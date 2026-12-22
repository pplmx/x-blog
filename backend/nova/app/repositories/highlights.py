"""Reader passage highlights.

A signed-in reader saves an exact passage from a post, optionally with a short
private note. Responses include the post's current title/slug for deep-linking;
the list query joins Post in one pass (no per-row lazy load). Writes go through
``_commit_reader_upsert`` so they persist across request-scoped sessions.
"""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models

from ._base import _commit_reader_upsert, utc_now_naive


async def get_reader_highlight(db: AsyncSession, reader_id: int, highlight_id: int) -> models.ReaderHighlight | None:
    """Return a highlight row owned by ``reader_id`` (or None)."""
    return (
        (
            await db.execute(
                select(models.ReaderHighlight).where(
                    models.ReaderHighlight.id == highlight_id,
                    models.ReaderHighlight.reader_id == reader_id,
                )
            )
        )
        .scalars()
        .first()
    )


async def add_reader_highlight(
    db: AsyncSession,
    reader_id: int,
    post_id: int,
    text: str,
    note: str | None = None,
) -> tuple[models.ReaderHighlight, bool]:
    """Save (or re-return) a reader's highlight for ``(post_id, text)``.

    Idempotent: the reader/post/text triple is unique, so highlighting the same
    passage twice returns the existing row with ``created=False`` instead of
    duplicating (mirrors the bookmark/put idempotency contract). The commit is
    durable across the per-request session (production has a fresh session per
    request, so a bare flush would be rolled back before the next read).
    """
    existing = (
        await db.execute(
            select(models.ReaderHighlight).where(
                models.ReaderHighlight.reader_id == reader_id,
                models.ReaderHighlight.post_id == post_id,
                models.ReaderHighlight.text == text,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False
    row = models.ReaderHighlight(reader_id=reader_id, post_id=post_id, text=text, note=note)
    db.add(row)
    if await _commit_reader_upsert(db):
        await db.refresh(row)
        return row, True
    # Lost the unique-key race to a concurrent identical insert — re-fetch it.
    winner = (
        await db.execute(
            select(models.ReaderHighlight).where(
                models.ReaderHighlight.reader_id == reader_id,
                models.ReaderHighlight.post_id == post_id,
                models.ReaderHighlight.text == text,
            )
        )
    ).scalar_one_or_none()
    if winner is not None:
        return winner, False
    raise RuntimeError("highlight insert lost the unique-key race but no row was found")


async def list_reader_highlights(
    db: AsyncSession, reader_id: int, page: int = 1, limit: int = 50, post_id: int | None = None
) -> tuple[list[tuple[models.ReaderHighlight, models.Post | None]], int]:
    """The reader's highlights (newest first), joined with their posts.

    Returns ``(rows, total)`` where each ``rows`` element is ``(highlight,
    post)``. When ``post_id`` is given, the result is narrowed to that post's
    highlights (the article page uses this to render in-context passages
    without fetching and re-filtering the reader's whole list). Post visibility
    is intentionally NOT filtered: these are the reader's own private passages,
    so a post that later became a draft still shows its title for the owner
    (they saw it when it was public). The join is a LEFT OUTER so a dangling
    post_id still yields the highlight row.
    """
    filters = [models.ReaderHighlight.reader_id == reader_id]
    if post_id is not None:
        filters.append(models.ReaderHighlight.post_id == post_id)
    base = select(models.ReaderHighlight).where(*filters)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0
    query = (
        select(models.ReaderHighlight, models.Post)
        .join(models.Post, models.Post.id == models.ReaderHighlight.post_id, isouter=True)
        .where(*filters)
        # Post is already fetched via the explicit select + join above — no
        # joinedload, which would emit a duplicate LEFT OUTER JOIN to Post.
        .order_by(models.ReaderHighlight.created_at.desc(), models.ReaderHighlight.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    rows = (await db.execute(query)).all()
    return [(r[0], r[1]) for r in rows], total


async def update_reader_highlight(
    db: AsyncSession,
    reader_id: int,
    highlight_id: int,
    *,
    note: str | None = None,
    note_provided: bool = False,
    is_public: bool | None = None,
    public_provided: bool = False,
) -> models.ReaderHighlight | None:
    """Update a highlight's note and/or public switch (owner-only)."""
    row = await get_reader_highlight(db, reader_id, highlight_id)
    if row is None:
        return None
    if note_provided:
        row.note = note
    if public_provided and is_public is not None:
        row.is_public = is_public
    if await _commit_reader_upsert(db):
        await db.refresh(row)
        return row
    return None


async def get_public_reader_highlight(
    db: AsyncSession,
    highlight_id: int,
) -> tuple[models.ReaderHighlight, models.Post, auth.ReaderAccount] | None:
    """Resolve an explicitly-public highlight on a publicly-visible post.

    One 404 for private/absent highlights and hidden posts: no existence oracle.
    Returning the post + reader along with the row avoids follow-up queries.
    """
    now = utc_now_naive()
    row = (
        await db.execute(
            select(models.ReaderHighlight, models.Post, auth.ReaderAccount)
            .join(models.Post, models.Post.id == models.ReaderHighlight.post_id)
            .join(auth.ReaderAccount, auth.ReaderAccount.id == models.ReaderHighlight.reader_id)
            .where(
                models.ReaderHighlight.id == highlight_id,
                models.ReaderHighlight.is_public.is_(True),
                models.Post.published.is_(True),
                or_(models.Post.publish_at.is_(None), models.Post.publish_at <= now),
            )
        )
    ).first()
    if row is None:
        return None
    return row[0], row[1], row[2]


async def delete_reader_highlight(db: AsyncSession, reader_id: int, highlight_id: int) -> bool:
    """Delete a highlight (owner-only). Returns True if a row was removed."""
    row = await get_reader_highlight(db, reader_id, highlight_id)
    if row is None:
        return False
    await db.delete(row)
    await _commit_reader_upsert(db)
    return True
