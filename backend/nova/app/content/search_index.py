"""Conservative CJK bigram search index maintenance and route planning.

The sidecar is an optional accelerator. Posts with no sidecar rows are always
candidates, so an empty or partially backfilled table cannot hide a matching
post; every write replaces a post's rows in the same transaction as the post
update. The planner narrows a pure-CJK term. A ready sidecar makes a
two-character term an exact set (its only bigram is the term); longer terms
remain a superset and still use the repository's exact ILIKE verifier.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import any_, delete, exists, false, func, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app import models

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


@dataclass(frozen=True)
class RouteDecision:
    """Outcome of one conservative route attempt.

    ``condition`` is a correlated SQL predicate over ``models.Post``; applying
    it directly avoids fetching a candidate ID list (and its asyncpg
    bind-parameter ceiling) before the real search query runs. ``exact`` means
    the condition is the complete match set, not merely a superset.
    """

    condition: ColumnElement[bool] | None
    reason: str
    candidate_count: int | None
    exact: bool = False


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


async def replace_post_search_bigrams_many(db: AsyncSession, posts: list[models.Post]) -> None:
    """Replace bigram rows for many posts with one DELETE + one INSERT.

    Backup restore otherwise pays two statements and a round trip per post in
    an unbounded snapshot; the result is identical to calling the single-post
    helper for each post.
    """
    post_ids = [post.id for post in posts if post.id is not None]
    if not post_ids:
        return
    await db.execute(delete(models.PostSearchBigram).where(models.PostSearchBigram.post_id.in_(post_ids)))
    rows: list[dict[str, object]] = []
    for post in posts:
        if post.id is None:
            continue
        for bigram in sorted(cjk_bigrams(" ".join((post.title or "", post.excerpt or "", post.content or "")))):
            rows.append({"post_id": post.id, "bigram": bigram})
    if rows:
        await db.execute(insert(models.PostSearchBigram), rows)


async def decide_term_route(
    db: AsyncSession,
    term: str,
    threshold: int,
    now: datetime,
    *,
    need_exact_count: bool = True,
) -> RouteDecision:
    """Decide whether a pure-CJK term can use the sidecar.

    ``condition`` is the candidate superset predicate; ``None`` means the
    caller must keep the original full scan. A zero-count condition means the
    sidecar proved an empty match. ``reason`` is deliberately stable so route
    decisions can be logged and counted without exposing the search term.
    """
    if not is_routeable_term(term):
        return RouteDecision(None, "not_routeable", None)

    bigrams = sorted(cjk_bigrams(term))
    ready = bool(
        (await db.execute(select(models.SearchIndexState.ready).where(models.SearchIndexState.id == 1))).scalar()
    )
    if not ready:
        has_rows = await db.execute(select(models.PostSearchBigram.post_id).limit(1))
        if has_rows.first() is None:
            return RouteDecision(None, "no_sidecar", None)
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

    # PostgreSQL uses ARRAY(subquery)=ANY (index-friendly); SQLite keeps the
    # correlated EXISTS form. Two-character CJK terms are exact via bigram.
    exact = bool(ready and chosen is not None and len(term) == 2 and len(bigrams) == 1)
    if exact:
        # EXISTS lets the ordered page query stop after LIMIT rows on the
        # effective-publish index; the ARRAY(ANY) shape forces PostgreSQL to
        # probe all ~46k ids and sort them (73-101 ms vs 0.19 ms measured).
        rare_match = exists().where(
            models.PostSearchBigram.post_id == models.Post.id,
            models.PostSearchBigram.bigram == chosen,
        )
    elif chosen is not None and db.get_bind().dialect.name == "postgresql":
        rare_match = models.Post.id == any_(
            func.array(
                select(models.PostSearchBigram.post_id)
                .where(models.PostSearchBigram.bigram == chosen)
                .scalar_subquery()
            )
        )
    elif chosen is not None:
        rare_match = exists().where(
            models.PostSearchBigram.post_id == models.Post.id,
            models.PostSearchBigram.bigram == chosen,
        )
    else:
        rare_match = false()
    public = models.Post.published.is_(True) & or_(models.Post.publish_at.is_(None), models.Post.publish_at <= now)
    if ready:
        # A completed backfill lets us trust the sidecar's absence of a
        # bigram; avoid scanning every post through the unindexed anti-join.
        candidate_condition = public & rare_match
    else:
        unindexed = ~exists().where(models.PostSearchBigram.post_id == models.Post.id)
        candidate_condition = public & (rare_match | unindexed)

    if exact and not need_exact_count:
        # A multi-term exact intersection does not need each term's public
        # count: the repository computes the intersection's total once. The
        # raw bigram count is still a safe non-zero/empty signal and a useful
        # upper-bound metric.
        total = int(counts.get(chosen, 0)) if chosen is not None else 0
        return RouteDecision(candidate_condition, "exact" if total else "empty", total, exact=True)
    if exact:
        # Count from the sidecar with a hash join instead of testing
        # ``posts.id = ANY(ARRAY(subquery))``. The array form probes the posts
        # heap once per candidate (71 ms for the common term on the 50k
        # corpus); the join reads the same bigram index and hash-joins the
        # public subset (26 ms). Exact terms also reuse this count as the
        # search total, so no second COUNT runs.
        total = (
            await db.execute(
                select(func.count())
                .select_from(models.PostSearchBigram)
                .join(models.Post, models.Post.id == models.PostSearchBigram.post_id)
                .where(models.PostSearchBigram.bigram == chosen, public)
            )
        ).scalar() or 0
        return RouteDecision(candidate_condition, "exact" if total else "empty", int(total), exact=True)

    total = (await db.execute(select(func.count()).select_from(models.Post).where(candidate_condition))).scalar() or 0
    if total > max(0, threshold):
        return RouteDecision(None, "candidate_limit", int(total))
    reason = "missing_bigram" if chosen is None else ("empty" if total == 0 else "candidate")
    return RouteDecision(candidate_condition, reason, int(total))
