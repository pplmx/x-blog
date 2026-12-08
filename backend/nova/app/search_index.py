"""Conservative CJK bigram search index maintenance and route planning.

The sidecar is an optional accelerator. Posts with no sidecar rows are always
candidates, so an empty or partially backfilled table cannot hide a matching
post; every write replaces a post's rows in the same transaction as the post
update. The planner only narrows a *single, pure-CJK* term and the repository
still applies the exact ILIKE clauses to every candidate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, exists, false, func, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")

# asyncpg rejects more than 32,767 bind arguments in one statement. Keep a
# comfortable margin for the ILIKE/scheduled/page parameters and never build
# an IN list larger than this; the configured threshold may be higher.
MAX_ROUTE_CANDIDATE_IDS = 20_000


@dataclass(frozen=True)
class RouteDecision:
    """Outcome of one conservative route attempt."""

    ids: list[int] | None
    reason: str
    candidate_count: int | None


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


async def decide_term_route(
    db: AsyncSession,
    term: str,
    threshold: int,
    now: datetime,
) -> RouteDecision:
    """Decide whether a pure-CJK term can use the sidecar.

    ``ids`` is a candidate superset, ``[]`` means the sidecar proved an empty
    match, and ``None`` means the caller must keep the original full scan.
    ``reason`` is deliberately stable so route decisions can be logged and
    counted without exposing the search term.
    """
    if not is_routeable_term(term):
        return RouteDecision(None, "not_routeable", None)

    bigrams = sorted(cjk_bigrams(term))
    has_rows = await db.execute(select(models.PostSearchBigram.post_id).limit(1))
    if has_rows.first() is None:
        return RouteDecision(None, "no_sidecar", None)

    ready = bool(
        (await db.execute(select(models.SearchIndexState.ready).where(models.SearchIndexState.id == 1))).scalar()
    )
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
    public = models.Post.published.is_(True) & or_(models.Post.publish_at.is_(None), models.Post.publish_at <= now)
    if ready:
        # A completed backfill lets us trust the sidecar's absence of a
        # bigram; avoid scanning every post through the unindexed anti-join.
        candidate_condition = public & rare_exists
    else:
        unindexed = ~exists().where(models.PostSearchBigram.post_id == models.Post.id)
        candidate_condition = public & (rare_exists | unindexed)

    total = (await db.execute(select(func.count()).select_from(models.Post).where(candidate_condition))).scalar() or 0
    effective_limit = min(max(0, threshold), MAX_ROUTE_CANDIDATE_IDS)
    if total > effective_limit:
        return RouteDecision(None, "candidate_limit", int(total))
    rows = await db.execute(select(models.Post.id).where(candidate_condition).limit(effective_limit))
    ids = [int(row[0]) for row in rows.all()]
    if not ids:
        return RouteDecision([], "missing_bigram" if chosen is None else "empty", 0)
    return RouteDecision(ids, "missing_bigram" if chosen is None else "candidate", int(total))


async def plan_term_route(
    db: AsyncSession,
    term: str,
    threshold: int,
    now: datetime,
) -> list[int] | None:
    """Compatibility wrapper for callers that only need candidate ids."""
    return (await decide_term_route(db, term, threshold, now)).ids
