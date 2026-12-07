"""Conservative CJK bigram search index maintenance and route planning.

The sidecar is an optional accelerator. Posts with no sidecar rows are always
candidates, so an empty or partially backfilled table cannot hide a matching
post; every write replaces a post's rows in the same transaction as the post
update. The planner only narrows a *single, pure-CJK* term and the repository
still applies the exact ILIKE clauses to every candidate.
"""

from __future__ import annotations

import re
from datetime import datetime

from sqlalchemy import delete, exists, false, func, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


def cjk_bigrams(text: str | None) -> set[str]:
    """Return the distinct bigrams inside every CJK run of ``text``."""
    out: set[str] = set()
    for run in _CJK_RUN.findall(text or ""):
        out.update(run[i : i + 2] for i in range(len(run) - 1))
    return out


def is_routeable_term(term: str) -> bool:
    """Only a single, pure-CJK term with at least one bigram is routed.

    Mixed CJK/ASCII terms are deliberately excluded: the sidecar ignores the
    ASCII suffix, so a unique suffix can make a zero-hit query look broad.
    """
    if len(term) < 2 or any(ch.isascii() for ch in term):
        return False
    return bool(cjk_bigrams(term))


async def replace_post_search_bigrams(db: AsyncSession, post: models.Post) -> None:
    """Replace one post's bigram rows inside the caller's transaction."""
    if post.id is None:
        raise RuntimeError("replace_post_search_bigrams requires a flushed post id")
    await db.execute(delete(models.PostSearchBigram).where(models.PostSearchBigram.post_id == post.id))
    rows = [
        {"post_id": post.id, "bigram": bigram}
        for bigram in sorted(cjk_bigrams(" ".join((post.title or "", post.excerpt or "", post.content or ""))))
    ]
    if rows:
        await db.execute(insert(models.PostSearchBigram), rows)


async def plan_term_route(
    db: AsyncSession,
    term: str,
    threshold: int,
    now: datetime,
) -> list[int] | None:
    """Return candidate post ids, ``[]`` for a proven empty match, or ``None``.

    ``None`` means keep the original full scan. Candidate ids are a superset of
    exact matches: posts containing the rarest bigram plus every post with no
    sidecar rows (unindexed). If that superset is larger than ``threshold``,
    routing is not worthwhile and the caller keeps the existing query.
    """
    if not is_routeable_term(term):
        return None

    bigrams = sorted(cjk_bigrams(term))
    has_rows = await db.execute(select(models.PostSearchBigram.post_id).limit(1))
    if has_rows.first() is None:
        return None

    counts = dict(
        (
            await db.execute(
                select(models.PostSearchBigram.bigram, func.count(models.PostSearchBigram.post_id))
                .where(models.PostSearchBigram.bigram.in_(bigrams))
                .group_by(models.PostSearchBigram.bigram)
            )
        ).all()
    )
    chosen = min(counts, key=counts.__getitem__) if counts else None

    rare_exists = (
        exists().where(
            models.PostSearchBigram.post_id == models.Post.id,
            models.PostSearchBigram.bigram == chosen,
        )
        if chosen is not None
        else false()
    )
    unindexed = ~exists().where(models.PostSearchBigram.post_id == models.Post.id)
    public = models.Post.published.is_(True) & or_(models.Post.publish_at.is_(None), models.Post.publish_at <= now)
    candidate_condition = public & (rare_exists | unindexed)

    total = (await db.execute(select(func.count()).select_from(models.Post).where(candidate_condition))).scalar() or 0
    if total > threshold:
        return None
    rows = await db.execute(select(models.Post.id).where(candidate_condition).limit(max(0, threshold)))
    return [int(row[0]) for row in rows.all()]
