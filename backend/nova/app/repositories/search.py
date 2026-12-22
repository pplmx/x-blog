"""Public search across posts/series/pages/authors plus search logging."""

from __future__ import annotations

import json
import logging
import time
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import and_, exists, func, or_, select, text, true, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models
from app.content.search_index import RouteDecision, decide_term_route, is_routeable_term
from app.core.config import ContentLanguage, settings
from app.infra.observability import record_search_route

from ._base import POST_EAGER_WITH_AUTHOR, _effective_publish_col, escape_like_pattern, utc_now_naive

# Keep this logger independent of the request logger's WARNING floor: route
# decisions are intentionally INFO-level operational events.
logger = logging.getLogger("xblog.search_route")
logger.setLevel(logging.INFO)


async def _ordered_exact_page(db: AsyncSession, stmt) -> list[models.Post]:
    """Run an exact-term page through the ordered effective-publish index.

    At 45,928 matches the planner estimates a top-N sort cheaper than walking
    ``ix_posts_effective_publish`` and stopping at 10 rows, but the sort scans
    every matching heap row (73-101 ms) while the ordered index stops after ten
    probes (0.19 ms measured on the 50k corpus). PostgreSQL has no statement
    hint, so disable the two alternatives for this one statement and restore
    the session defaults immediately. Scoped to the session/transaction and to
    the single-exact-term path; SQLite keeps its default planner.
    """
    if db.get_bind().dialect.name != "postgresql":
        return list((await db.execute(stmt)).unique().scalars())
    try:
        await db.execute(text("SET LOCAL enable_seqscan = off"))
        await db.execute(text("SET LOCAL enable_bitmapscan = off"))
        return list((await db.execute(stmt)).unique().scalars())
    finally:
        # A failed statement aborts the transaction, and RESET then raises too;
        # never let cleanup mask the original search failure.
        with suppress(Exception):
            await db.execute(text("RESET enable_seqscan"))
        with suppress(Exception):
            await db.execute(text("RESET enable_bitmapscan"))


def _log_route(route: str, reason: str, candidate_count: int | None, term_count: int, plan_ms: float) -> None:
    """Emit one stable, parseable route decision line (never the raw term)."""
    logger.info(
        "search_route %s",
        json.dumps(
            {
                "route": route,
                "reason": reason,
                "candidate_count": candidate_count,
                "term_count": term_count,
                "limit": settings.search_router_candidate_limit,
                "plan_ms": round(plan_ms, 2),
            },
            separators=(",", ":"),
            sort_keys=True,
        ),
    )
    record_search_route(route, reason, candidate_count, plan_ms)


def _has_cjk(query: str) -> bool:
    """True when the query contains CJK ideographs.

    Postgres ``to_tsvector('english')`` tokenizes CJK as opaque runs, so
    full-text search cannot match partial/prefix Chinese terms ('评' vs content
    '评论系统') — while SQLite's ILIKE substring path handles them fine. Detect
    CJK in Python (not by dialect) so the fallback to substring matching is
    identical on SQLite and Postgres.
    """
    return any(
        ("㐀" <= ch <= "䶿")  # CJK Extension A
        or ("一" <= ch <= "鿿")  # CJK Unified Ideographs
        or ("豈" <= ch <= "﫿")  # CJK Compatibility Ideographs
        for ch in query
    )


def _has_searchable_token(query: str) -> bool:
    """True when the query contains at least one alphanumeric character.

    ``plainto_tsquery('english', ...)`` tokenizes punctuation-only input (a
    bare ``%``, ``_``, ``.``, ...) to an EMPTY tsquery, which matches nothing —
    while the ILIKE substring path escapes and matches those literals (issue
    #20). Treating such queries as tsvector on Postgres silently returns zero
    hits for a query that finds literal matches on SQLite, so route them down
    the same dialect-agnostic substring path for consistent cross-backend
    results. (PG-harness finding)
    """
    return any(ch.isalnum() for ch in query)


async def search_posts(
    db: AsyncSession,
    query: str,
    page: int = 1,
    limit: int = 10,
    category: str | None = None,
    tag: str | None = None,
    series: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    sort: str = "relevance",
    language: ContentLanguage | None = None,
    author_id: int | None = None,
) -> tuple[list[models.Post], int]:
    offset = (page - 1) * limit
    is_postgres = db.get_bind().dialect.name == "postgresql"
    # CJK/mixed queries (and punctuation-only queries that tsvector cannot
    # tokenize) go through the dialect-agnostic ILIKE substring path on every
    # backend; only pure-ASCII Postgres queries with at least one lexeme keep
    # tsvector relevance. ``plainto_tsquery('english', 'a')`` is empty (a
    # stopword), and an empty tsquery matches nothing — while SQLite's ILIKE
    # finds the literal "a". Checking numnode keeps the dialects identical for
    # short/stopword queries instead of returning a PG-only zero.
    ts_query = None
    if is_postgres and not _has_cjk(query) and _has_searchable_token(query):
        candidate_tsquery = func.plainto_tsquery("english", query)
        if (await db.execute(select(func.numnode(candidate_tsquery)))).scalar():
            ts_query = candidate_tsquery
    use_tsvector = ts_query is not None

    now = utc_now_naive()
    terms = [t for t in query.split() if t] or [query]

    # Conservative accelerator: any routeable CJK term can supply a candidate
    # superset; non-exact terms still go through the exact ILIKE verifier below.
    # Exact two-character sidecar sets are complete, so apply *all* of them:
    # their intersection is the exact multi-term result set, and skipping each
    # exact term's ILIKE avoids a 3 KB-body scan over the common candidate
    # (评论 缓存 measured 3.6 s before). For non-exact terms keep only the
    # rarest condition; it is the tightest safe superset and the ILIKE
    # verifier still proves the remaining terms. Empty means the planner
    # proved there cannot be a match; no conditions means keep the full scan.
    candidate_conditions: list = []
    exact_terms: set[str] = set()
    # When a single exact term supplies the complete candidate set and no
    # narrowing filter applies, the route's candidate count IS the search
    # total. Reusing it removes a second COUNT over the same 45k-row set
    # (the common CJK term measured 147 ms; the count was most of it).
    reusable_total: int | None = None
    if _has_cjk(query):
        plan_started = time.perf_counter()
        candidate_count: int | None = None
        if not settings.search_router_enabled:
            route, reason = "fallback", "disabled"
        else:
            decisions: list[tuple[str, RouteDecision]] = []
            for term in terms:
                if is_routeable_term(term):
                    decisions.append(
                        (
                            term,
                            await decide_term_route(
                                db,
                                term,
                                settings.search_router_candidate_limit,
                                now,
                                need_exact_count=len(terms) == 1,
                            ),
                        )
                    )
            usable = [(term, decision) for term, decision in decisions if decision.condition is not None]
            if usable:
                _selected_term, decision = min(usable, key=lambda item: item[1].candidate_count or 0)
                candidate_count = decision.candidate_count
                if candidate_count == 0:
                    route, reason = "empty", decision.reason
                else:
                    route, reason = "candidate", decision.reason
                    # Exact sets are complete; intersect every one of them.
                    exact_terms = {term for term, item in usable if item.exact}
                    candidate_conditions = []
                    # One bare EXISTS per exact bigram. Two separate
                    # ``id = ANY(ARRAY(...))`` conditions made PostgreSQL scan
                    # the cross product (``评论 缓存`` measured 67 s for COUNT
                    # alone); a grouped IN-subquery fixed correctness but still
                    # materialized all matches (~405 ms end to end). EXISTS
                    # probes the (bigram, post_id) index once per candidate and
                    # lets the ordered page stop after LIMIT rows (0.9 ms), while
                    # the count hash-joins the two small index scans (~49 ms).
                    candidate_conditions.extend(
                        exists().where(
                            models.PostSearchBigram.post_id == models.Post.id,
                            models.PostSearchBigram.bigram == term,
                        )
                        for term in exact_terms
                    )
                    non_exact = [(term, item) for term, item in usable if not item.exact]
                    if non_exact:
                        _term, tightest = min(non_exact, key=lambda pair: pair[1].candidate_count or 0)
                        candidate_conditions.append(tightest.condition)
                    if not candidate_conditions:
                        candidate_conditions.append(decision.condition)
                    if (
                        len(terms) == 1
                        and terms[0] in exact_terms
                        and candidate_count is not None
                        and category is None
                        and tag is None
                        and series is None
                        and author_id is None
                        and date_from is None
                        and date_to is None
                        and language is None
                    ):
                        reusable_total = candidate_count
            else:
                reasons = {decision.reason for _, decision in decisions}
                if "candidate_limit" in reasons:
                    route, reason = "fallback", "candidate_limit"
                elif "no_sidecar" in reasons:
                    route, reason = "fallback", "no_sidecar"
                elif len(terms) > 1:
                    route, reason = "fallback", "multi_term"
                else:
                    route, reason = "fallback", "not_routeable"
        plan_ms = (time.perf_counter() - plan_started) * 1000
        _log_route(route, reason, candidate_count, len(terms), plan_ms)
        if route == "empty":
            return [], 0

    # Scheduled posts are not searchable before their publish_at (same rule as list)
    scheduled_filter = or_(models.Post.publish_at.is_(None), models.Post.publish_at <= now)

    # Narrowing filters: category/tag by NAME, plus a
    # date range over the EFFECTIVE publish time — a scheduled post is
    # findable in the window it actually went live, matching the feed/archive
    # Applied identically on both dialect paths. The columns
    # are naive UTC (see utc_now_naive); coerce whatever the client sent
    # (naive or aware, ISO or date) to naive UTC before comparing.
    filters = []
    if category:
        filters.append(models.Post.category_id.in_(select(models.Category.id).where(models.Category.name == category)))
    if tag:
        filters.append(models.Post.tags.any(models.Tag.name == tag))
    if series:
        filters.append(models.Post.series_id.in_(select(models.Series.id).where(models.Series.slug == series)))
    if author_id is not None:
        filters.append(models.Post.author_id == author_id)
    if date_from is not None:
        filters.append(_effective_publish_col() >= date_from)
    if date_to is not None:
        filters.append(_effective_publish_col() <= date_to)
    if language is not None:
        filters.append(models.Post.language == language)
    filters.extend(candidate_conditions)

    # Sort applied below per dialect branch (tsvector relevance is a real
    # metric; the CJK substring path has none, so "relevance" degrades to
    # newest there — documented). newest/oldest also key off
    # effective publish time so search order matches the feed order.
    def _sort_order(ts_vector=None, ts_query=None, transcript_vector=None):
        # Every branch ends with a Post.id tiebreak: equal keys (two posts
        # batch-scheduled to the same whole-second publish_at, equal view
        # counts) would otherwise resolve by query plan, making pages unstable
        # (a post appearing on page 1 and again on page 2) — the same
        # deterministic ordering get_posts already enforces.
        if sort == "newest":
            return (_effective_publish_col().desc(), models.Post.id.desc())
        if sort == "oldest":
            return (_effective_publish_col().asc(), models.Post.id.asc())
        if sort == "views":
            # COALESCE NULL views — same PG/SQLite parity as the
            # popular-posts ranking; a NULL counter ranks as 0.
            return (func.coalesce(models.Post.views, 0).desc(), models.Post.id.desc())
        if sort == "relevance" and ts_vector is not None:
            rank = func.ts_rank(ts_vector, ts_query)
            if transcript_vector is not None:
                rank = func.greatest(rank, func.ts_rank(transcript_vector, ts_query))
            return (rank.desc(), models.Post.id.desc())
        return (_effective_publish_col().desc(), models.Post.id.desc())

    if use_tsvector:
        assert ts_query is not None  # set together with use_tsvector above
        ts_vector = func.to_tsvector(
            "english",
            models.Post.title + " " + func.coalesce(models.Post.excerpt, "") + " " + models.Post.content,
        )
        transcript_vector = func.to_tsvector("english", func.coalesce(models.Post.audio_transcript, ""))
        ts_match = or_(
            ts_vector.op("@@")(ts_query),
            transcript_vector.op("@@")(ts_query),
        )

        stmt = (
            select(models.Post)
            .where(models.Post.published.is_(True))
            .where(scheduled_filter)
            .where(*filters)
            .where(ts_match)
            .order_by(*_sort_order(ts_vector, ts_query, transcript_vector))
            .options(*POST_EAGER_WITH_AUTHOR)
            .offset(offset)
            .limit(limit)
        )

        count_stmt = (
            select(func.count(models.Post.id))
            .where(models.Post.published.is_(True))
            .where(scheduled_filter)
            .where(*filters)
            .where(ts_match)
        )
    else:
        # CJK/mixed substring matching: every whitespace-separated term must
        # appear (as a substring) in the title, excerpt, content, or audio
        # transcript. Per-term OR over fields, AND over terms — mirrors
        # plainto_tsquery AND semantics so a query like "TypeScript 类型" matches
        # TypeScript in the title and 类型 in the content. excerpt and the
        # transcript are covered like the tsvector path.
        fields = (
            models.Post.title,
            models.Post.excerpt,
            models.Post.content,
            models.Post.audio_transcript,
        )
        term_clauses = [
            and_(or_(*(field.ilike(f"%{escape_like_pattern(term)}%", escape="\\") for field in fields)))
            for term in terms
        ]
        if exact_terms:
            term_clauses = [clause for term, clause in zip(terms, term_clauses, strict=True) if term not in exact_terms]
        term_predicate = and_(*term_clauses) if term_clauses else true()
        stmt = (
            select(models.Post)
            .where(term_predicate)
            .where(models.Post.published.is_(True))
            .where(scheduled_filter)
            .where(*filters)
            .order_by(*_sort_order())
            .options(*POST_EAGER_WITH_AUTHOR)
            .offset(offset)
            .limit(limit)
        )

        count_stmt = (
            select(func.count(models.Post.id))
            .where(term_predicate)
            .where(models.Post.published.is_(True))
            .where(scheduled_filter)
            .where(*filters)
        )

    # A common exact term has many matching rows; the ordered index is the
    # only plan that can stop at LIMIT. Rare terms keep the default plan (an
    # index walk could traverse most of the table to find a handful of hits).
    if reusable_total is not None and reusable_total > 100 and sort in {"relevance", "newest"}:
        posts = await _ordered_exact_page(db, stmt)
    else:
        posts = list((await db.execute(stmt)).unique().scalars())
    total = reusable_total if reusable_total is not None else (await db.execute(count_stmt)).scalar() or 0
    assert total is not None  # COUNT(*) always yields one row

    return posts, total


def _term_substring_clauses(terms: list[str], *fields) -> list:
    """Per-term substring-AND clauses over ``fields`` (the combined-search path).

    Mirrors search_posts's dialect-agnostic branch: every
    whitespace-separated term must appear as a substring in at least one of the
    given columns, with LIKE metacharacters escaped so a literal ``%``/``_`` is
    matched, never treated as a wildcard. ILIKE is inherently CJK-aware and
    dialect-parity (SQLite/Postgres), which is exactly why the new non-post
    search targets use it uniformly — no tsvector, keeping every backend's
    substring semantics identical.
    """
    return [and_(or_(*(field.ilike(f"%{escape_like_pattern(t)}%", escape="\\") for field in fields))) for t in terms]


async def search_series(
    db: AsyncSession,
    query: str,
    limit: int = 10,
    offset: int = 0,
) -> tuple[list[models.Series], int]:
    """Series window for the combined search (COMBINED-ALL search).

    Series have no published flag — the public list (list_series) exposes every
    one of them — so the whole table is indexed, matching its read API exactly.
    Matches title OR description with the shared substring-AND discipline
    (CJK-aware, dialect-parity). Newest first with an id tiebreak.
    """
    if not query.strip():
        return [], 0
    terms = [t for t in query.split() if t] or [query]
    base = select(models.Series).where(*_term_substring_clauses(terms, models.Series.title, models.Series.description))
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0
    items = list(
        (
            await db.execute(
                base.order_by(models.Series.created_at.desc(), models.Series.id.desc()).offset(offset).limit(limit)
            )
        ).scalars()
    )
    return items, total


async def search_pages(
    db: AsyncSession,
    query: str,
    limit: int = 10,
    offset: int = 0,
    language: ContentLanguage | None = None,
) -> tuple[list[models.Page], int]:
    """Static-page window for the combined search (COMBINED-ALL search).

    Published pages only — the same ``published`` gate the public /api/pages
    read route applies, so a draft page never leaks into search. Matches title
    OR content. ``language`` narrows pages to one content language; omitted
    keeps every language. Newest-touched first with an id tiebreak.
    """
    if not query.strip():
        return [], 0
    terms = [t for t in query.split() if t] or [query]
    base = (
        select(models.Page)
        .where(models.Page.published.is_(True))
        .where(*_term_substring_clauses(terms, models.Page.title, models.Page.content))
    )
    if language is not None:
        base = base.where(models.Page.language == language)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0
    items = list(
        (
            await db.execute(
                base.order_by(models.Page.updated_at.desc(), models.Page.id.desc()).offset(offset).limit(limit)
            )
        ).scalars()
    )
    return items, total


async def search_authors(
    db: AsyncSession,
    query: str,
    limit: int = 10,
    offset: int = 0,
) -> tuple[list[auth.User], int]:
    """Author-archive window for the combined search (COMBINED-ALL search).

    Pen-named admins only — ``display_name`` not null, the same gate the
    /api/authors surface uses, so a username-only admin (no public identity)
    never appears and the login username is never indexed. Matches the public
    pen name OR the public bio. Name order with an id tiebreak.
    """
    if not query.strip():
        return [], 0
    terms = [t for t in query.split() if t] or [query]
    base = (
        select(auth.User)
        .where(auth.User.display_name.isnot(None))
        .where(*_term_substring_clauses(terms, auth.User.display_name, auth.User.bio))
    )
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0
    items = list(
        (
            await db.execute(
                base.order_by(auth.User.display_name.asc(), auth.User.id.asc()).offset(offset).limit(limit)
            )
        ).scalars()
    )
    return items, total


async def log_search_query(db: AsyncSession, query: str | None, *, zero_result: bool = False) -> None:
    """Best-effort aggregate of a public search term.

    Normalizes to lowercased, trimmed (≤200 chars) and upserts a counter on the
    matching row. ``zero_result`` also bumps the separate zero-hit counter so
    the admin can spot content gaps without affecting the total search count.
    Never tied to a reader. A logging failure is swallowed — it must never
    break search.

    The counter increment is an atomic UPDATE expression (``count = count + 1``),
    never a read-modify-write: two concurrent searches for the same term each
    issuing SELECT-then-assign would both read N and both write N+1, silently
    dropping one increment (the same lost-update class the
    daily-views counter was hardened against). The first-seen path inserts with
    count=1 and keeps the IntegrityError retry for the racing-first-insert case.
    """
    q = (query or "").strip().lower()[:200]
    if not q:
        return
    now = datetime.now(UTC).replace(tzinfo=None)
    values: dict[str, Any] = {"count": models.SearchLog.count + 1, "last_searched_at": now}
    if zero_result:
        values["zero_count"] = models.SearchLog.zero_count + 1
    bumped = cast(
        CursorResult[Any],
        await db.execute(update(models.SearchLog).where(models.SearchLog.query == q).values(**values)),
    )
    try:
        if bumped.rowcount == 0:
            db.add(
                models.SearchLog(
                    query=q,
                    count=1,
                    zero_count=1 if zero_result else 0,
                    last_searched_at=now,
                )
            )
        await db.commit()
    except IntegrityError:
        # Two first-time searches for the same term raced: the other request
        # inserted the row between our UPDATE-miss and INSERT. Roll back and
        # re-apply the atomic increment so the count is never stuck at 0.
        await db.rollback()
        await db.execute(update(models.SearchLog).where(models.SearchLog.query == q).values(**values))
        await db.commit()


async def get_search_stats(db: AsyncSession, limit: int = 10) -> dict:
    """Top public search terms plus the biggest zero-result content gaps."""
    top_rows = (
        await db.execute(
            select(models.SearchLog.query, models.SearchLog.count, models.SearchLog.zero_count)
            .order_by(models.SearchLog.count.desc(), models.SearchLog.last_searched_at.desc())
            .limit(limit)
        )
    ).all()
    zero_rows = (
        await db.execute(
            select(models.SearchLog.query, models.SearchLog.count, models.SearchLog.zero_count)
            .where(models.SearchLog.zero_count > 0)
            .order_by(
                models.SearchLog.zero_count.desc(),
                models.SearchLog.count.desc(),
                models.SearchLog.last_searched_at.desc(),
            )
            .limit(limit)
        )
    ).all()
    return {
        "top_terms": [{"query": q, "count": int(c), "zero_count": int(z)} for q, c, z in top_rows],
        "zero_result_terms": [{"query": q, "count": int(c), "zero_count": int(z)} for q, c, z in zero_rows],
    }
