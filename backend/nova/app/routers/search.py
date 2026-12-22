from __future__ import annotations

import asyncio
import html
import re
import time
from contextlib import suppress
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ContentLanguage, settings
from app.core.database import AsyncSessionLocal, get_db
from app.core.pagination import pagination_dict
from app.infra import shared_cache
from app.middleware.logging import get_logger
from app.services import posts as posts_service
from app.services import search as search_service
from app.services.search import (
    _has_cjk,
    _has_searchable_token,
    log_search_query,
    search_posts,
    suggest_terms,
)

from .. import models
from ..content.suggest import SUGGEST_LIMIT
from ..core.dates import inclusive_end_of_day, parse_bound
from ..infra.limiter import RATE_LIMIT_SEARCH, limiter
from ..models import Post
from ..schemas import CommentPostBrief, CommentPublic, IdInt, NonNulStr, PageInt, PaginationMeta, PostList

router = APIRouter(prefix="/api/search", tags=["search"])
logger = get_logger(__name__)

SEARCH_CACHE_FRESH_SECONDS = 60.0
SEARCH_CACHE_STALE_SECONDS = 300.0
_SEARCH_REFRESH_TASKS: set[asyncio.Task[None]] = set()
_SEARCH_REFRESH_KEYS: set[tuple] = set()

# Cap query length/term count so malicious input cannot drive expensive
# regex/DB work. Every extra term adds a route decision and an ILIKE predicate.
MAX_QUERY_LENGTH = 200
MAX_QUERY_TERMS = 10


def _reject_too_many_terms(q: str) -> None:
    if len(q.split()) > MAX_QUERY_TERMS:
        raise HTTPException(status_code=422, detail=f"q must contain at most {MAX_QUERY_TERMS} terms")


def _reject_single_cjk(q: str) -> None:
    """A single CJK character is a full-corpus substring scan on every backend.

    The bigram/trigram accelerators need at least two characters, so ``q=的``
    still scans ~46k posts (~5s on the 50k benchmark) while returning almost
    nothing useful. Reject it at the API boundary; the search page shows a
    localized hint instead of firing the query.
    """
    stripped = q.strip()
    if len(stripped) == 1 and _has_cjk(stripped):
        raise HTTPException(status_code=422, detail="CJK search needs at least two characters")


# Snippet output budget (chars) and the context window around the first match.
SNIPPET_MAX = 500
SNIPPET_CONTEXT = 120


class SearchPostItem(PostList):
    """One post search hit: the list payload plus a mark-safe snippet."""

    snippet: str | None = None


class SearchPostResponse(BaseModel):
    """Paginated post search envelope."""

    items: list[SearchPostItem]
    pagination: PaginationMeta


class SearchAllItem(BaseModel):
    """One merged-search hit, deep-linkable across content types."""

    type: Literal["post", "series", "page", "author"]
    id: int
    title: str
    slug: str | None
    path: str
    snippet: str | None = None


class SearchAllResponse(BaseModel):
    """Paginated combined-search envelope."""

    items: list[SearchAllItem]
    pagination: PaginationMeta


class CommentSearchItem(CommentPublic):
    """One comment search hit: the public comment plus its post brief."""

    snippet: str | None = None
    post: CommentPostBrief | None = None


class CommentSearchResponse(BaseModel):
    """Paginated comment search envelope."""

    items: list[CommentSearchItem]
    pagination: PaginationMeta


class SearchSuggestion(BaseModel):
    """One "did you mean" candidate with its live public hit count."""

    text: str
    kind: Literal["tag", "category", "post", "page"]
    hits: int


class SearchSuggestResponse(BaseModel):
    """Zero-hit recovery suggestions for a query."""

    query: str
    suggestions: list[SearchSuggestion]


def _highlight_sqlite(content: str, query: str) -> str:
    """Build an HTML snippet around the first matched term, highlighting matches.

    Dialect-agnostic (works for CJK and ASCII alike — the CJK/Postgres snippet
    path ). Windows around the first occurrence of any
    query term in the FULL content, so hits deep in long posts surface context
    instead of an arbitrary content[:300] prefix. Content is HTML-escaped
    *before* highlighting so the ``<mark>`` tags we inject are the only markup
    present in the result — article text can never smuggle raw HTML into the
    snippet.
    """
    terms = [t for t in query.split() if t]
    if not terms:
        return html.escape(content[:SNIPPET_MAX])

    # Window around the earliest match so the term is visible even mid-body.
    lower = content.lower()
    positions = [lower.find(t.lower()) for t in terms]
    positions = [p for p in positions if p != -1]
    if positions:
        start = max(0, min(positions) - SNIPPET_CONTEXT)
        content = content[start:]

    pattern = f"({'|'.join(re.escape(w) for w in terms)})"
    escaped = html.escape(content)
    highlighted = re.sub(pattern, r"<mark>\1</mark>", escaped, flags=re.IGNORECASE)
    if len(highlighted) <= SNIPPET_MAX:
        return highlighted
    # Truncate to a balanced snippet: never emit an unclosed <mark>. Scan from
    # the longest valid prefix that leaves equal <mark> and </mark> counts so we
    # keep as much highlighted context as possible.
    best = 0
    for cut in range(min(SNIPPET_MAX, len(highlighted)), 0, -1):
        prefix = highlighted[:cut]
        if prefix.count("<mark>") == prefix.count("</mark>"):
            best = cut
            break
    return highlighted[:best]


def _contains_any_term(text: str, query: str) -> bool:
    lower = text.lower()
    return any(t.lower() in lower for t in query.split() if t)


def _fallback_snippet(post: Post, query: str) -> str:
    """Escaped excerpt/content/transcript snippet when ts_headline has no result."""
    for text in (post.excerpt, post.content, post.audio_transcript):
        if text and _contains_any_term(text, query):
            return _highlight_sqlite(text, query)
    return html.escape(post.excerpt or post.content[:200])


async def _build_snippet(post: Post, query: str, is_postgres: bool, db: AsyncSession) -> str | None:
    """Generate a search snippet with highlighted matches.

    Routing mirrors search_posts: CJK/mixed queries use the
    dialect-agnostic highlighter on every backend (ts_headline('english')
    cannot reliably highlight CJK on Postgres); only pure-ASCII Postgres
    queries keep ts_headline."""
    if not query.strip():
        return None
    if is_postgres and not _has_cjk(query) and _has_searchable_token(query):
        ts_query = func.plainto_tsquery("english", query)
        document = f"{post.content or ''} {post.audio_transcript or ''}"
        headline = func.ts_headline(
            "english",
            document,
            ts_query,
            "StartSel=<mark>, StopSel=</mark>, MaxWords=40, MinWords=20, ShortWord=3",
        )
        result = (await db.execute(headline)).scalar()
        if not result:
            # Raw excerpt/content/transcript fallback: same escaping guarantee
            # as the ts_headline branch (the module's snippet-XSS contract holds
            # for every path, not only the highlighted one).
            return _fallback_snippet(post, query)
        # ts_headline output is NOT guaranteed HTML-safe (see PostgreSQL docs
        # "Cross-site Scripting (XSS) Safety"): escape it, then restore only
        # the <mark> highlight delimiters we configured above.
        escaped = html.escape(result)
        return escaped.replace("&lt;mark&gt;", "<mark>").replace("&lt;/mark&gt;", "</mark>")
    # Prefer the first matching field; otherwise window the full content so a
    # match deep in a long post still surfaces. Transcripts are searched too
    # (audio articles are indexed for both ASCII and CJK queries).
    for text in (post.excerpt, post.content, post.audio_transcript):
        if text and _contains_any_term(text, query):
            return _highlight_sqlite(text, query)
    return _highlight_sqlite(post.content or "", query)


async def _build_postgres_snippets(db: AsyncSession, posts: list[Post], query: str) -> dict[int, str | None]:
    """Compute ts_headline for a page of posts in ONE query (avoids N+1).

    Each per-post ts_headline call was a round-trip; a 50-post page meant up to
    51 queries. Batch with a single GROUP BY result of headline per post id.
    """
    if not posts or not query.strip():
        return {}
    ts_query = func.plainto_tsquery("english", query)
    document = func.coalesce(models.Post.content, "") + " " + func.coalesce(models.Post.audio_transcript, "")
    q = func.ts_headline(
        "english",
        document,
        ts_query,
        "StartSel=<mark>, StopSel=</mark>, MaxWords=40, MinWords=20, ShortWord=3",
    )
    post_ids = [p.id for p in posts]
    stmt = select(models.Post.id, q).where(models.Post.id.in_(post_ids)).group_by(models.Post.id, q)
    rows = (await db.execute(stmt)).all()
    out: dict[int, str | None] = dict.fromkeys(post_ids)
    for pid, headline in rows:
        if not headline:
            continue
        # Escape, then restore only our <mark> delimiters (XSS-safe).
        escaped = html.escape(headline)
        out[pid] = escaped.replace("&lt;mark&gt;", "<mark>").replace("&lt;/mark&gt;", "</mark>")
    return out


# Sort orders accepted by /api/search. "relevance" is the
# only one that needs the tsvector rank (and degrades to newest on the CJK
# substring path); the rest are plain column orders.
VALID_SORTS = ("relevance", "newest", "oldest", "views")


@router.get("", response_model=SearchPostResponse)
@limiter.limit(f"{RATE_LIMIT_SEARCH}/minute")
async def search(
    request: Request,  # noqa: ARG001
    q: Annotated[NonNulStr, Query(min_length=1, max_length=MAX_QUERY_LENGTH)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
    category: Annotated[NonNulStr | None, Query(max_length=50, description="narrow to a category by name")] = None,
    tag: Annotated[NonNulStr | None, Query(max_length=50, description="narrow to a tag by name")] = None,
    series: Annotated[NonNulStr | None, Query(max_length=200, description="narrow to a series by slug")] = None,
    author_id: Annotated[IdInt | None, Query(description="narrow to an author id")] = None,
    date_from: Annotated[
        str | None,
        Query(max_length=40, description="effective publish time >= (ISO date or datetime) — publish_at ?? created_at"),
    ] = None,
    date_to: Annotated[
        str | None,
        Query(
            max_length=40,
            description="effective publish time <= (ISO date or datetime; a bare date includes the whole day)",
        ),
    ] = None,
    sort: Annotated[str, Query(description="relevance | newest | oldest | views")] = "relevance",
    language: Annotated[ContentLanguage | None, Query(description="narrow to one content language")] = None,
):
    if not q.strip():
        # A whitespace-only q passes min_length=1 but tokenizes to an empty
        # term, so search_service.search_posts' `[t for t in query.split() if t] or [query]`
        # falls back to the raw " " → a content ILIKE '% %' matching nearly every
        # published post: an anonymous full-table scan on an unauthenticated
        # endpoint. Reject it at the boundary instead.
        raise HTTPException(status_code=422, detail="q must be a non-blank search term")
    _reject_single_cjk(q)
    _reject_too_many_terms(q)
    if sort not in VALID_SORTS:
        raise HTTPException(status_code=422, detail=f"sort must be one of {list(VALID_SORTS)}")
    # Fire the scheduled-post publish-time fan-out: search
    # surfaces a crossed scheduled post like any public surface, so it must
    # trigger the same exactly-once announce. Cheap indexed no-op when nothing
    # crossed; the durable stamp prevents duplicates.
    await search_service.maybe_notify_due_scheduled_posts(db)
    is_postgres = db.get_bind().dialect.name == "postgresql"
    # date-only "to" bounds are inclusive of the picked day (see
    # dates.inclusive_end_of_day); parse both raw strings back to naive-UTC
    # datetimes, widening a bare-date date_to to end-of-day first.
    date_to = date_to and inclusive_end_of_day(date_to)
    parsed_from = parse_bound(date_from)
    parsed_to = parse_bound(date_to)
    cache_key = (
        q,
        page,
        limit,
        category or None,
        tag or None,
        series or None,
        author_id or None,
        parsed_from,
        parsed_to,
        sort,
        language,
    )

    def schedule_refresh() -> None:
        if cache_key in _SEARCH_REFRESH_KEYS:
            return
        _SEARCH_REFRESH_KEYS.add(cache_key)
        task = asyncio.create_task(
            _refresh_search_cache(
                cache_key,
                q=q,
                page=page,
                limit=limit,
                category=category or None,
                tag=tag or None,
                series=series or None,
                author_id=author_id or None,
                parsed_from=parsed_from,
                parsed_to=parsed_to,
                sort=sort,
                language=language,
                is_postgres=is_postgres,
            )
        )
        _SEARCH_REFRESH_TASKS.add(task)

        def done(_task: asyncio.Task[None]) -> None:
            _SEARCH_REFRESH_TASKS.discard(_task)
            _SEARCH_REFRESH_KEYS.discard(cache_key)

        task.add_done_callback(done)

    payload, phase = _search_cache_phase(await shared_cache.get("search", cache_key))
    if payload is not None and phase in {"fresh", "stale"}:
        with suppress(Exception):
            await log_search_query(db, q, zero_result=_search_payload_is_zero_result(payload))
        if phase == "stale":
            schedule_refresh()
        return payload

    # A cross-worker lease prevents every worker from running the same cold
    # query. Wait briefly for the owner's result, then fall through if the
    # owner is slow or Valkey is unavailable (local single-flight still helps).
    lock_token = await shared_cache.acquire_lock("search", cache_key, ttl_ms=15_000)
    if lock_token == "":
        for _ in range(100):
            await asyncio.sleep(0.05)
            payload, phase = _search_cache_phase(await shared_cache.get("search", cache_key))
            if payload is not None and phase in {"fresh", "stale"}:
                with suppress(Exception):
                    await log_search_query(db, q, zero_result=_search_payload_is_zero_result(payload))
                if phase == "stale":
                    schedule_refresh()
                return payload

    try:
        async with shared_cache.single_flight("search", cache_key):
            payload, phase = _search_cache_phase(await shared_cache.get("search", cache_key))
            if payload is not None and phase in {"fresh", "stale"}:
                with suppress(Exception):
                    await log_search_query(db, q, zero_result=_search_payload_is_zero_result(payload))
                if phase == "stale":
                    schedule_refresh()
                return payload
            cache_version = await shared_cache.version("search")
            try:
                response = await asyncio.wait_for(
                    _build_search_response(
                        db,
                        q=q,
                        page=page,
                        limit=limit,
                        category=category or None,
                        tag=tag or None,
                        series=series or None,
                        author_id=author_id or None,
                        parsed_from=parsed_from,
                        parsed_to=parsed_to,
                        sort=sort,
                        language=language,
                        is_postgres=is_postgres,
                    ),
                    timeout=settings.search_timeout_seconds,
                )
            except TimeoutError as exc:
                raise HTTPException(status_code=503, detail="Search timed out; retry") from exc
            with suppress(Exception):
                await log_search_query(db, q, zero_result=_search_payload_is_zero_result(response))
            await shared_cache.set_value(
                "search",
                cache_key,
                {"payload": response, "stored_at": time.time()},
                expected_version=cache_version,
            )
            return response
    finally:
        await shared_cache.release_lock("search", cache_key, lock_token)


def _sort_epoch(dt) -> float:
    """Comparable epoch for the combined search's cross-type sort.

    The per-type columns are all naive-UTC datetimes by ORM convention
    (utc_now_naive); ``timestamp()`` interprets a naive datetime as local
    time, but every value here is naive UTC, so the uniform offset preserves
    relative ordering across SQLite/Postgres and across runs. NULL → 0.0 so an
    item with no timestamp sorts last in a newest-first list.
    """
    return dt.timestamp() if dt is not None else 0.0


# Canonical cross-type item builders for the combined search (/api/search/all).
# Each returns the uniform envelope the frontend renders: a ``type`` tag, the
# deep-linkable ``path``, and a mark-safe highlighted snippet (escaped before
# <mark> — the same snippet-XSS guarantee the post/comment search holds).


async def _all_post_item(post, query: str, is_postgres: bool, db: AsyncSession, snippet: str | None = None) -> dict:
    """One merged-search post hit; ``snippet`` is precomputed by the caller.

    ``search_all`` batches every post's Postgres ts_headline in ONE query
    (mirroring /search) and passes the result in, so no per-post DB
    round-trip happens inside the merged loop. Falling back to ``_build_snippet``
    here is the non-Postgres/CJK path, which is pure Python (no round-trip).
    """
    return {
        "type": "post",
        "id": post.id,
        "title": post.title,
        "slug": post.slug,
        "path": f"/posts/{post.slug}",
        "snippet": snippet or await _build_snippet(post, query, is_postgres, db),
    }


def _all_series_item(series, query: str) -> dict:
    return {
        "type": "series",
        "id": series.id,
        "title": series.title,
        "slug": series.slug,
        "path": f"/series/{series.slug}",
        "snippet": _highlight_sqlite(series.description or series.title, query) if series.description else None,
    }


def _all_page_item(page, query: str) -> dict:
    return {
        "type": "page",
        "id": page.id,
        "title": page.title,
        "slug": page.slug,
        "path": f"/pages/{page.slug}",
        "snippet": _highlight_sqlite(page.content or page.title, query),
    }


def _all_author_item(author, query: str) -> dict:
    return {
        "type": "author",
        "id": author.id,
        "title": author.display_name,
        "slug": None,
        "path": f"/authors/{author.id}",
        "snippet": _highlight_sqlite(author.bio, query) if author.bio else None,
    }


# Type rank order for a deterministic cross-type tiebreak in the merged sort.
_TYPE_RANK = {"post": 0, "series": 1, "page": 2, "author": 3}


@router.get("/all", response_model=SearchAllResponse)
@limiter.limit(f"{RATE_LIMIT_SEARCH}/minute")
async def search_all(
    request: Request,  # noqa: ARG001
    q: Annotated[NonNulStr, Query(min_length=1, max_length=MAX_QUERY_LENGTH)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
    language: Annotated[ContentLanguage | None, Query(description="narrow to one content language")] = None,
):
    """Combined search across posts, series, published static pages and authors.

    Broadens /search beyond posts (and comments) so a term that lives only in a
    series title, a static page body, or an author pen name still lands the
    reader somewhere (the search box was otherwise a dead end for those
    surfaces). Each hit carries a ``type`` tag and a deep-linkable ``path``;
    results are merged newest-first with a deterministic cross-type tiebreak.

    Public-visibility gates match each surface's read API exactly: posts go
    through the same published + scheduled-passthrough predicate as /api/search
    (no draft/scheduled leak), pages are ``published`` only, series are all
    public (they have no draft state), and authors are pen-named admins only
    (a username-only admin has no public identity and is never indexed). An
    optional ``language`` narrows posts and pages to that content language;
    series and authors stay language-neutral.

    Pagination: each source contributes its top ``offset+limit`` newest matches
    (a window that always covers the merged page — one source can supply at
    most ``offset+limit`` of the top ``offset+limit`` merged items), then the
    windows are merged, globally sorted and sliced. Same CJK-aware, dialect
    -parity substring matching as the post search.
    """
    if not q.strip():
        # Same non-blank guard as /api/search: a whitespace-only q
        # would otherwise ILIKE '% %' nearly every public row.
        raise HTTPException(status_code=422, detail="q must be a non-blank search term")
    _reject_single_cjk(q)
    _reject_too_many_terms(q)
    # Scheduled-post fan-out: a crossed scheduled post is a public surface and
    # must announce exactly once (same rule as the other public surfaces).
    await search_service.maybe_notify_due_scheduled_posts(db)
    is_postgres = db.get_bind().dialect.name == "postgresql"

    offset = (page - 1) * limit
    window = offset + limit

    series, series_total = await search_service.search_series(db, q, limit=window)
    pages, pages_total = await search_service.search_pages(db, q, limit=window, language=language)
    authors, authors_total = await search_service.search_authors(db, q, limit=window)
    # Language narrows posts and static pages, which both carry a content
    # language; series and authors have no content language and stay neutral.
    posts, posts_total = await search_service.search_posts(
        db, q, page=1, limit=window, sort="newest", language=language
    )

    # Post snippets: batch the Postgres ts_headline in ONE query (mirrors
    # /search) rather than one round-trip per merged post. CJK/pure-
    # ASCII routing must match _build_snippet so highlighting is identical.
    use_headline = is_postgres and not _has_cjk(q) and _has_searchable_token(q)
    post_snippets = await _build_postgres_snippets(db, posts, q) if use_headline else {}

    ranked: list[tuple[float, dict]] = []
    for s in series:
        ranked.append((_sort_epoch(s.created_at), _all_series_item(s, q)))
    for pg in pages:
        ranked.append((_sort_epoch(pg.updated_at), _all_page_item(pg, q)))
    for a in authors:
        ranked.append((_sort_epoch(a.created_at), _all_author_item(a, q)))
    for p in posts:
        if use_headline:
            # Same fallback as /search: no ts_headline match for this post ->
            # escaped raw excerpt/content (keeps the snippet XSS-safe contract).
            snippet = post_snippets.get(p.id)
            if snippet is None and q.strip():
                snippet = _fallback_snippet(p, q)
        else:
            snippet = await _build_snippet(p, q, is_postgres, db)
        ranked.append((_sort_epoch(p.publish_at or p.created_at), await _all_post_item(p, q, is_postgres, db, snippet)))

    ranked.sort(key=lambda pair: (pair[0], _TYPE_RANK[pair[1]["type"]], pair[1]["id"]), reverse=True)
    items = [item for _, item in ranked[offset : offset + limit]]
    total = series_total + pages_total + authors_total + posts_total

    return {
        "items": items,
        "pagination": pagination_dict(total, page, limit),
    }


@router.get("/comments", response_model=CommentSearchResponse)
@limiter.limit(f"{RATE_LIMIT_SEARCH}/minute")
async def search_comments(
    request: Request,  # noqa: ARG001
    q: Annotated[NonNulStr, Query(min_length=1, max_length=MAX_QUERY_LENGTH)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    language: Annotated[ContentLanguage | None, Query(description="narrow to one content language")] = None,
):
    """Find a discussion: approved comments on public posts whose content
    matches every term.

    The search box currently spans posts only; a reader who remembers a terse
    take in the thread (or wants every approved comment that mentions a topic)
    had no way to find it. Same public-visibility gate as the post search and
    list_reader_public_comments — is_approved AND the commented post is
    published with its publish_at passed — so a draft/scheduled post never
    leaks its discussion, and pending/rejected comments stay out. Threads on
    comment-DISABLED posts remain public, so they keep matching. Every hit
    carries a mark-safe highlighted snippet plus the post brief, so the result
    can land the reader ON the comment (#comment-{id}). Newest first
    with an id tiebreak.
    """
    if not q.strip():
        # Whitespace-only q tokenizes to " " and would ILIKE '% %' nearly every
        # public comment — reject at the boundary (same guard as /search,
        # deep-dive).
        raise HTTPException(status_code=422, detail="q must be a non-blank search term")
    _reject_single_cjk(q)
    _reject_too_many_terms(q)
    comments, total = await search_service.search_comments(db, query=q, page=page, limit=limit, language=language)

    items = []
    for c in comments:
        base = CommentPublic.model_validate(c).model_dump()
        post = c.post  # joinedload in search_service.search_comments
        items.append(
            {
                **base,
                # Highlighted <mark>-safe snippet from the shared highlighter
                # (escapes before marking, so comment text can never smuggle
                # raw HTML — the same guarantee /search's snippets hold).
                "snippet": _highlight_sqlite(c.content or "", q),
                "post": (CommentPostBrief(id=post.id, title=post.title, slug=post.slug) if post else None),
            }
        )

    return {
        "items": items,
        "pagination": pagination_dict(total, page, limit),
    }


@router.get("/suggest", response_model=SearchSuggestResponse)
@limiter.limit(f"{RATE_LIMIT_SEARCH}/minute")
async def search_suggest(
    request: Request,  # noqa: ARG001
    q: Annotated[NonNulStr, Query(min_length=1, max_length=MAX_QUERY_LENGTH)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=6)] = SUGGEST_LIMIT,
    language: Annotated[ContentLanguage | None, Query(description="narrow to one content language")] = None,
):
    """Search-term suggestions for a zero-hit query ("did you mean").

    The post search is exact substring + tsvector with no fuzzy layer, so a
    misspelled or half-remembered term ("recatvie", "响应试") dead-ends on an
    empty page. This endpoint scores a bounded vocabulary of canonical topics
    (tag/category names + recent public post titles) with plain Python edit
    distance — dialect-parity-free: a CJK one-character typo scores exactly
    like an ASCII one, and no Postgres extension is involved. The frontend
    calls it only after the post search returned zero hits, keeping it off the
    hot search path. Same non-blank guard, length cap, and rate-limit bucket
    as /api/search.
    """
    if not q.strip():
        raise HTTPException(status_code=422, detail="q must be a non-blank search term")
    return {"query": q, "suggestions": await suggest_terms(db, query=q, limit=limit, language=language)}


def _search_payload_is_zero_result(payload: object) -> bool:
    """Whether a search payload had zero total hits (not merely an empty page)."""
    if not isinstance(payload, dict):
        return False
    pagination = payload.get("pagination")
    if isinstance(pagination, dict):
        return int(pagination.get("total") or 0) == 0
    items = payload.get("items")
    return isinstance(items, list) and len(items) == 0


def _search_cache_phase(entry: object) -> tuple[dict | None, str]:
    if entry is None:
        return None, "miss"
    if not isinstance(entry, dict):
        return None, "miss"
    if "payload" not in entry:
        # A raw payload from a pre-SWR process is still safe to serve.
        return entry, "fresh"
    age = time.time() - float(entry.get("stored_at", 0.0))
    if age <= SEARCH_CACHE_FRESH_SECONDS:
        return entry["payload"], "fresh"
    if age <= SEARCH_CACHE_STALE_SECONDS:
        return entry["payload"], "stale"
    return None, "expired"


async def _build_search_response(
    db: AsyncSession,
    *,
    q: str,
    page: int,
    limit: int,
    category: str | None,
    tag: str | None,
    series: str | None,
    author_id: int | None,
    parsed_from,
    parsed_to,
    sort: str,
    is_postgres: bool,
    language: ContentLanguage | None = None,
) -> dict:
    """Build one public search payload without touching the response cache."""
    posts, total = await search_posts(
        db,
        query=q,
        page=page,
        limit=limit,
        category=category or None,
        tag=tag or None,
        series=series or None,
        date_from=parsed_from,
        date_to=parsed_to,
        sort=sort,
        language=language,
        author_id=author_id,
    )

    # ts_headline is only useful for ASCII queries — CJK/mixed (and
    # punctuation-only queries that tokenize to an empty tsquery) go through
    # the Python highlighter so Postgres snippets highlight too (scope must
    # mirror search_service.search_posts's use_tsvector).
    use_headline = is_postgres and not _has_cjk(q) and _has_searchable_token(q)
    snippets = await _build_postgres_snippets(db, posts, q) if use_headline else {}

    items = []
    await posts_service.populate_post_metrics(db, posts)
    for p in posts:
        if use_headline:
            snippet = snippets.get(p.id)
            if snippet is None and q.strip():
                # No ts_headline match for this individual post (or query) —
                # mirror the _build_snippet fallback's escaping so a raw
                # excerpt/content/transcript cannot break the snippet
                # XSS-safety guarantee.
                snippet = _fallback_snippet(p, q)
        else:
            snippet = await _build_snippet(p, q, is_postgres, db)
        post_dict = PostList.model_validate(p).model_dump(mode="json")
        post_dict["snippet"] = snippet
        items.append(post_dict)

    response = {
        "items": items,
        "pagination": pagination_dict(total, page, limit),
    }
    return response


async def _refresh_search_cache(
    cache_key: tuple,
    *,
    q: str,
    page: int,
    limit: int,
    category: str | None,
    tag: str | None,
    series: str | None,
    author_id: int | None,
    parsed_from,
    parsed_to,
    sort: str,
    is_postgres: bool,
    language: ContentLanguage | None = None,
) -> None:
    token = await shared_cache.acquire_lock("search", cache_key, ttl_ms=15_000)
    if token == "":
        return
    try:
        payload, phase = _search_cache_phase(await shared_cache.get("search", cache_key))
        if payload is not None and phase == "fresh":
            return
        cache_version = await shared_cache.version("search")
        async with AsyncSessionLocal() as refresh_db:
            response = await asyncio.wait_for(
                _build_search_response(
                    refresh_db,
                    q=q,
                    page=page,
                    limit=limit,
                    category=category,
                    tag=tag,
                    series=series,
                    author_id=author_id,
                    parsed_from=parsed_from,
                    parsed_to=parsed_to,
                    sort=sort,
                    language=language,
                    is_postgres=is_postgres,
                ),
                timeout=settings.search_timeout_seconds,
            )
        await shared_cache.set_value(
            "search",
            cache_key,
            {"payload": response, "stored_at": time.time()},
            expected_version=cache_version,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_cache_refresh_failed", extra={"error": str(exc)})
    finally:
        await shared_cache.release_lock("search", cache_key, token)
