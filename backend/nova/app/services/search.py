"""
Search service: full-text post/series/page/author/comment search and search-query logging.
"""

from __future__ import annotations

import html
import re

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.content.suggest import (
    SUGGEST_LIMIT,
    VOCAB_PAGE_TITLE_LIMIT,
    VOCAB_TITLE_LIMIT,
    score_candidate,
    should_suggest,
)
from app.core.config import ContentLanguage
from app.core.dates import utc_now_naive
from app.repositories._base import _effective_publish_col, public_post_clause
from app.repositories.categories import get_categories
from app.repositories.comments import (
    search_comments,
)
from app.repositories.notifications import (
    maybe_notify_due_scheduled_posts_throttled as maybe_notify_due_scheduled_posts,
)
from app.repositories.search import (
    _has_cjk,
    _has_searchable_token,
    log_search_query,
    search_authors,
    search_pages,
    search_posts,
    search_series,
)
from app.repositories.tags import get_tags

# Snippet output budget (chars) and the context window around the first match.
SNIPPET_MAX = 500
SNIPPET_CONTEXT = 120

__all__ = [
    "_build_postgres_snippets",
    "_build_snippet",
    "_fallback_snippet",
    "_has_cjk",
    "_has_searchable_token",
    "_highlight_sqlite",
    "build_search_vocabulary",
    "is_postgres",
    "log_search_query",
    "maybe_notify_due_scheduled_posts",
    "search_authors",
    "search_comments",
    "search_pages",
    "search_posts",
    "search_series",
    "suggest_terms",
]


def is_postgres(db: AsyncSession) -> bool:
    return db.get_bind().dialect.name == "postgresql"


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

    pattern = re.compile(f"({'|'.join(re.escape(w) for w in terms)})", re.IGNORECASE)
    pieces: list[str] = []
    last = 0
    for match in pattern.finditer(content):
        if match.start() > last:
            pieces.append(html.escape(content[last : match.start()]))
        pieces.append(f"<mark>{html.escape(match.group(0))}</mark>")
        last = match.end()
    if last < len(content):
        pieces.append(html.escape(content[last:]))
    highlighted = "".join(pieces)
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


def _fallback_snippet(post: models.Post, query: str) -> str:
    """Escaped excerpt/content snippet when ts_headline has no result."""
    for text in (post.excerpt, post.content):
        if text and _contains_any_term(text, query):
            return _highlight_sqlite(text, query)
    return html.escape(post.excerpt or post.content[:200])


async def _build_snippet(post: models.Post, query: str, is_postgres: bool, db: AsyncSession) -> str | None:
    """Generate a search snippet with highlighted matches.

    Routing mirrors search_posts: CJK/mixed queries use the
    dialect-agnostic highlighter on every backend (ts_headline('english')
    cannot reliably highlight CJK on Postgres); only pure-ASCII Postgres
    queries keep ts_headline."""
    if not query.strip():
        return None
    if is_postgres and not _has_cjk(query) and _has_searchable_token(query):
        ts_query = func.plainto_tsquery("english", query)
        document = post.content or ""
        headline = func.ts_headline(
            "english",
            document,
            ts_query,
            "StartSel=<mark>, StopSel=</mark>, MaxWords=40, MinWords=20, ShortWord=3",
        )
        result = (await db.execute(headline)).scalar()
        if not result:
            # Raw excerpt/content fallback: same escaping guarantee as the
            # ts_headline branch (the module's snippet-XSS contract holds for
            # every path, not only the highlighted one).
            return _fallback_snippet(post, query)
        # ts_headline output is NOT guaranteed HTML-safe (see PostgreSQL docs
        # "Cross-site Scripting (XSS) Safety"): escape it, then restore only
        # the <mark> highlight delimiters we configured above.
        escaped = html.escape(result)
        return escaped.replace("&lt;mark&gt;", "<mark>").replace("&lt;/mark&gt;", "</mark>")
    # Prefer the first matching field; otherwise window the full content so a
    # match deep in a long post still surfaces.
    for text in (post.excerpt, post.content):
        if text and _contains_any_term(text, query):
            return _highlight_sqlite(text, query)
    return _highlight_sqlite(post.content or "", query)


async def _build_postgres_snippets(db: AsyncSession, posts: list[models.Post], query: str) -> dict[int, str | None]:
    """Compute ts_headline for a page of posts in ONE query (avoids N+1).

    Each per-post ts_headline call was a round-trip; a 50-post page meant up to
    51 queries. Batch with a single GROUP BY result of headline per post id.
    """
    if not posts or not query.strip():
        return {}
    ts_query = func.plainto_tsquery("english", query)
    document = func.coalesce(models.Post.content, "")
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


async def build_search_vocabulary(db: AsyncSession, language: ContentLanguage | None = None) -> list[dict]:
    """The canonical topics a reader might type: tags, categories, titles.

    Each entry is ``{"text", "kind", "hits"}`` where ``hits`` is the count of
    PUBLICLY VISIBLE posts that would actually match the term (so a zero-hit
    tag/category — a draft-only topic — is never offered as a live suggestion).

    ``language`` scopes every source — taxonomy hit counts, the taxonomy rows
    themselves, the recent post titles, and published page titles — to that
    content language, so a filtered suggestion can never surface another
    language's title or count.
    """
    vocab: list[dict] = []
    now = utc_now_naive()

    if language is None:
        # Tag/category names with their public post counts — the payloads the tags
        # and categories APIs already serve (cached guards count the
        # published+effective-publish-passed posts that a tag listing returns).
        for tag in await get_tags(db):
            if tag["post_count"] > 0:
                vocab.append({"text": tag["name"], "kind": "tag", "hits": tag["post_count"]})
        for cat in await get_categories(db):
            if cat["post_count"] > 0:
                vocab.append({"text": cat["name"], "kind": "category", "hits": cat["post_count"]})
    else:
        visible = (
            public_post_clause(now),
            models.Post.language == language,
        )
        tag_rows = (
            await db.execute(
                select(models.Tag.name, func.count(models.post_tags.c.post_id))
                .join(models.post_tags, models.post_tags.c.tag_id == models.Tag.id)
                .join(models.Post, models.Post.id == models.post_tags.c.post_id)
                .where(*visible)
                .group_by(models.Tag.id, models.Tag.name)
            )
        ).all()
        for name, count in tag_rows:
            if count > 0:
                vocab.append({"text": name, "kind": "tag", "hits": int(count)})
        category_rows = (
            await db.execute(
                select(models.Category.name, func.count(models.Post.id))
                .join(models.Post, models.Post.category_id == models.Category.id)
                .where(*visible)
                .group_by(models.Category.id, models.Category.name)
            )
        ).all()
        for name, count in category_rows:
            if count > 0:
                vocab.append({"text": name, "kind": "category", "hits": int(count)})

    # Bounded recent POST TITLES (titles only — no content leaves the DB, and
    # every row is public: published + effective publish time passed). Ordered
    # newest-first exactly like the home list so the freshest topics win ties.
    title_filters = [
        public_post_clause(now),
    ]
    if language is not None:
        title_filters.append(models.Post.language == language)
    rows = (
        await db.scalars(
            select(models.Post.title)
            .where(*title_filters)
            .order_by(_effective_publish_col().desc(), models.Post.id.desc())
            .limit(VOCAB_TITLE_LIMIT)
        )
    ).all()
    for title in rows:
        if title:
            vocab.append({"text": title, "kind": "post", "hits": 1})

    # Bounded PUBLIC page titles (published only + optional content-language
    # filter; drafts never enter the vocabulary).
    page_filters = [models.Page.published.is_(True)]
    if language is not None:
        page_filters.append(models.Page.language == language)
    page_rows = (
        await db.scalars(
            select(models.Page.title)
            .where(*page_filters)
            .order_by(models.Page.updated_at.desc(), models.Page.id.desc())
            .limit(VOCAB_PAGE_TITLE_LIMIT)
        )
    ).all()
    for title in page_rows:
        if title:
            vocab.append({"text": title, "kind": "page", "hits": 1})

    return vocab


async def suggest_terms(
    db: AsyncSession,
    query: str,
    limit: int = SUGGEST_LIMIT,
    language: ContentLanguage | None = None,
) -> list[dict]:
    """Top ``limit`` candidate terms closest to ``query``, best first.

    Excludes the query itself (an exact match is real results, not a
    suggestion), deduplicates identical texts (a topic that is both a tag and
    a post title surfaces once), and stops at the score floor so a nonsense
    query returns an empty list instead of noise.
    """
    if not query or not query.strip():
        return []
    best: list[tuple[float, dict]] = []
    seen: set[str] = set()
    ql = query.strip().lower()
    for cand in await build_search_vocabulary(db, language=language):
        score = score_candidate(query, cand["text"])
        if not should_suggest(query, cand["text"], score):
            continue
        if cand["text"].lower() == ql:
            continue  # exact match = already-searchable, not a suggestion
        key = cand["text"].lower()
        if key in seen:
            # Same text at equal score: keep the earlier source so taxonomy
            # (tags/categories, with richer hit counts) beats a post title.
            continue
        seen.add(key)
        best.append((score, cand))
    best.sort(key=lambda pair: (-pair[0], -pair[1]["hits"]))
    return [cand for _, cand in best[:limit]]
