"""
Search service: full-text post/series/page/author/comment search and search-query logging.
"""

from __future__ import annotations

from sqlalchemy import func, or_, select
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
from app.repositories._base import _effective_publish_col
from app.repositories.categories import get_categories
from app.repositories.comments import (
    search_comments,
)
from app.repositories.notifications import (
    maybe_notify_due_scheduled_posts,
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

__all__ = [
    "_has_cjk",
    "_has_searchable_token",
    "build_search_vocabulary",
    "log_search_query",
    "maybe_notify_due_scheduled_posts",
    "search_authors",
    "search_comments",
    "search_pages",
    "search_posts",
    "search_series",
    "suggest_terms",
]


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
            models.Post.published.is_(True),
            or_(models.Post.publish_at.is_(None), models.Post.publish_at <= now),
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
        models.Post.published.is_(True),
        or_(models.Post.publish_at.is_(None), models.Post.publish_at <= now),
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
