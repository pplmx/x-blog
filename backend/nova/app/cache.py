"""Application cache definitions: in-process L1 plus optional Valkey L2.

Expensive caches that are actually read by the application live here; the
posts/series/feeds namespaces are registered with ``shared_cache`` so an L1 miss
can read through to Valkey and writes populate both layers.
- categories_cache / tags_cache: long-lived (30 min) for enum-like data.
- posts_list_cache: short-lived (5 min TTL) serialized PostListResponse
  payloads keyed by (page, limit, category_id, tag_id). Values are plain dicts
  (never live ORM objects) so they survive across per-request Sessions.
  Invalidated on post create/update/delete (admin writes) and on every
  increment of a post's live counters — the payloads embed views/likes, so a
  pageview/like must drop them too or public lists show stale counts until the
  TTL (the counters do not, however, affect list ordering).
"""

from __future__ import annotations

import json

from cachetools import TTLCache

from app import shared_cache
from app.middleware.logging import get_logger
from app.valkey import publish_invalidation

logger = get_logger(__name__)

# Cache instances. Key/value types are explicit (3-arg cachetools generic:
# key, value, size type) so pyright can type the subscript reads in
# crud.get_categories/get_tags. The constructor cannot bind KT/VT from its
# args, so assignments are typed-declared with an ignore; readers see the
# declared type.
# Category/Tag lists cached as plain dicts (not ORM objects) so they survive
# across per-request Sessions; see get_categories/get_tags in crud.py.
categories_cache: TTLCache[str, list[dict], float] = TTLCache(  # type: ignore[reportAssignmentType]
    maxsize=20,
    ttl=1800,  # 30 minutes for categories
)
tags_cache: TTLCache[str, list[dict], float] = TTLCache(  # type: ignore[reportAssignmentType]
    maxsize=20,
    ttl=1800,  # 30 minutes for tags
)
# Serialized PostListResponse payloads keyed by (page, limit, category_id, tag_id).
# Stores dicts, not ORM objects, so values survive across request Sessions.
# A 5-minute TTL is a safety net: writes invalidate explicitly, but a scheduled
# post crossing its publish_at without a write still refreshes within the TTL.
posts_list_cache: TTLCache[tuple, dict, float] = TTLCache(  # type: ignore[reportAssignmentType]
    maxsize=256, ttl=300
)
# Serialized series detail payloads keyed by series slug. Building the detail
# costs a post-list query + per-post reading_time (markdown), so cache it; any
# post write (publish/unpublish/reorder/delete) and any series write must
# invalidate it (wired into clear_posts_list_cache and clear_series_cache).
series_cache: TTLCache[str, dict, float] = TTLCache(  # type: ignore[reportAssignmentType]
    maxsize=64, ttl=300
)
# Rendered RSS/Atom/sitemap bodies keyed by feed name ("feed", "atom", "sitemap").
# Rendering markdown per request is expensive (full DB query + sanitizer), so
# cache the serialized XML and invalidate on any post write. A 5-minute TTL is
# a safety net (same refresh window as the posts list). Sitemap also depends on
# categories/tags, which changes on those writes via their own clears, but a
# stale sitemap for up to 5 min is acceptable.
# maxsize 64: the distinct key shapes are already ~8 ("feed"/"atom" × (full,
# category, tag), "rss-category"/"atom-category", "rss-tag", "rss-series",
# "rss-author", "sitemap", comment feeds), and multiple categories/tags spread
# them further — a maxsize of 8 evicted everything but the single busiest feed
# under a modest crawl (sitemap + a couple of subscriptions), forcing a DB
# re-query + full markdown re-render per poll.
feed_cache: TTLCache[tuple | str, str, float] = TTLCache(  # type: ignore[reportAssignmentType]
    maxsize=64, ttl=300
)
# Final post-search response payloads. Broad CJK queries take seconds on the
# 50k corpus, and the result window embeds live view/like counters, so a short
# TTL plus the existing post/counter invalidation keeps it correct. Values are
# JSON-mode dicts, never ORM objects.
search_cache: TTLCache[tuple, dict, float] = TTLCache(  # type: ignore[reportAssignmentType]
    maxsize=128, ttl=300
)
# Media-library reference map: the per-upload
# "which posts reference me" map built by uploading posts' stored markdown.
# Building it streams every post's full content, so a media list render (and
# its search/pagination) must not pay that each request. Short 30s TTL is a
# safety net only — every post write invalidates via clear_posts_list_cache
# (the URLs this map tracks are what post content/cover_image embed). The map
# is display-only decoration: the delete/batch-delete guards probe the DB live
# (_referencing_posts), so staleness here can never bypass the reference check.
upload_refs_cache: TTLCache[str, dict[str, list[tuple[int, str]]], float] = TTLCache(  # type: ignore[reportAssignmentType]
    maxsize=8, ttl=30
)


# Route the expensive, cross-worker-shared caches through L1 + Valkey L2.
# Categories/tags are tiny and long-lived; their local copies are enough.
shared_cache.register("posts", posts_list_cache, 300)
shared_cache.register("series", series_cache, 300)
shared_cache.register("feeds", feed_cache, 300)
shared_cache.register("search", search_cache, 300)


def _publish(scope: str, versions: dict[str, str] | None = None) -> None:
    publish_invalidation(json.dumps({"scope": scope, "versions": versions or {}}, sort_keys=True))


def clear_all_local():
    """Drop every in-process cache without publishing an invalidation.

    Used by the pub/sub listener and by ``cache_clear``; keeping this separate
    prevents a peer's invalidation message from being re-broadcast.
    """
    categories_cache.clear()
    tags_cache.clear()
    posts_list_cache.clear()
    feed_cache.clear()
    series_cache.clear()
    upload_refs_cache.clear()
    search_cache.clear()


def invalidate_from_peer(message: str) -> None:
    """Pub/sub callback: another worker wrote, so drop this worker's copies.

    New messages carry a version token per namespace; adopting the token makes
    this worker's next L2 read use the new keys. Legacy scope-only messages
    (rolling deploy) fall back to unseen local tokens, trading L2 hits for
    safety until the TTL expires.
    """
    try:
        payload = json.loads(message)
        scope = str(payload["scope"])
        versions = payload.get("versions") or {}
        if isinstance(versions, dict):
            shared_cache.set_versions({str(k): str(v) for k, v in versions.items()})
    except ValueError, KeyError, TypeError:
        scope = message
        versions = {}
        legacy_namespaces = {
            "*": ["posts", "feeds", "series", "search"],
            "all": ["posts", "feeds", "series", "search"],
            "posts": ["posts", "feeds", "series", "search"],
            "counters": ["posts", "series", "search"],
            "feeds": ["feeds"],
            "series": ["series", "search"],
            "categories": ["categories", "search"],
            "tags": ["tags", "search"],
        }.get(scope, [])
        if legacy_namespaces:
            shared_cache.reset_local_versions(legacy_namespaces)

    if scope in {"*", "all"}:
        clear_all_local()
    elif scope == "posts":
        posts_list_cache.clear()
        feed_cache.clear()
        series_cache.clear()
        upload_refs_cache.clear()
        search_cache.clear()
    elif scope == "counters":
        posts_list_cache.clear()
        series_cache.clear()
        search_cache.clear()
    elif scope == "search":
        search_cache.clear()
    elif scope == "feeds":
        feed_cache.clear()
    elif scope == "series":
        series_cache.clear()
    elif scope == "upload_refs":
        upload_refs_cache.clear()
    elif scope == "categories":
        categories_cache.clear()
        search_cache.clear()
    elif scope == "tags":
        tags_cache.clear()
        search_cache.clear()
    logger.info("cache_invalidated_by_peer", extra={"scope": scope, "versions": sorted(versions)})


def cache_clear():
    """Clear all caches."""
    tokens = shared_cache.bump(["posts", "feeds", "series", "search"])
    clear_all_local()
    _publish("*", tokens)
    logger.info("cache_cleared")


def clear_feeds_cache():
    """Clear the rendered RSS/Atom/sitemap cache.

    Post writes bust feeds via clear_posts_list_cache, but page writes (round
    347) only change the sitemap (they never surface in RSS/Atom), so they bust
    just the feed cache — NOT the posts list / series / upload-refs caches a
    post write invalidates. A page create/update/delete must re-render the
    sitemap so a newly published page reaches crawlers within a write, not a
    TTL expiry.
    """
    tokens = shared_cache.bump(["feeds"])
    feed_cache.clear()
    _publish("feeds", tokens)
    logger.info("feeds_cache_cleared")


def clear_categories_cache():
    """Clear categories cache and search results filtered by category name."""
    tokens = shared_cache.bump(["categories", "search"])
    categories_cache.clear()
    search_cache.clear()
    _publish("categories", tokens)
    logger.info("categories_cache_cleared")


def clear_tags_cache():
    """Clear tags cache and search results filtered by tag name."""
    tokens = shared_cache.bump(["tags", "search"])
    tags_cache.clear()
    search_cache.clear()
    _publish("tags", tokens)
    logger.info("tags_cache_cleared")


def clear_posts_list_cache():
    """Clear the posts list cache (invalidated on any post write).

    Also clears the rendered RSS/Atom/sitemap feeds — they derive from the same
    published post set (and content), so a write must invalidate them too.
    And the series detail cache: a post write can change which posts appear in
    a series and their order.
    And the media-library reference map: a post's content/cover_image are
    exactly the URL sources that map indexes, so any post write moves it
    .
    """
    tokens = shared_cache.bump(["posts", "feeds", "series", "search"])
    posts_list_cache.clear()
    feed_cache.clear()
    series_cache.clear()
    upload_refs_cache.clear()
    search_cache.clear()
    _publish("posts", tokens)
    logger.info("posts_list_cache_cleared")


def clear_counter_caches():
    """Clear the soon-stale counters from a views/likes bump.

    Pageviews/likes embed in the cached list payloads, so those must drop. The
    series DETAIL cache embeds the same PostList objects (per-episode views/likes
    render on series/[slug].vue), so it must drop too — the old docstring's
    claim that "series details don't contain views/likes" was wrong.
    Only the rendered RSS/Atom/sitemap FEEDS are counter-free, so they stay warm
    across pageviews: a popular post's view burst must not re-render them every
    time. Series/count recalc is cheap (one series recompute on its next view).
    A post write (publish/content/series membership) busts feeds via
    clear_posts_list_cache.
    """
    tokens = shared_cache.bump(["posts", "series", "search"])
    posts_list_cache.clear()
    series_cache.clear()
    search_cache.clear()
    _publish("counters", tokens)
    logger.info("posts_list_cache_cleared")


def clear_series_cache():
    """Clear the series cache (invalidated on any series write)."""
    tokens = shared_cache.bump(["series", "search"])
    series_cache.clear()
    search_cache.clear()
    _publish("series", tokens)
    logger.info("series_cache_cleared")


def clear_upload_refs_cache():
    """Clear the media-library reference map (post-write invalidation).

    Called by clear_posts_list_cache on every post write, and by the test
    fixture so cross-test DB rollbacks never leak a stale reference map.
    """
    upload_refs_cache.clear()
    _publish("upload_refs")
    logger.info("upload_refs_cache_cleared")


def get_cache_info() -> dict[str, dict[str, int | float]]:
    """Get cache statistics."""
    return {
        "categories": {"size": len(categories_cache), "maxsize": categories_cache.maxsize, "ttl": categories_cache.ttl},
        "tags": {"size": len(tags_cache), "maxsize": tags_cache.maxsize, "ttl": tags_cache.ttl},
        "posts": {"size": len(posts_list_cache), "maxsize": posts_list_cache.maxsize, "ttl": posts_list_cache.ttl},
        "feeds": {"size": len(feed_cache), "maxsize": feed_cache.maxsize, "ttl": feed_cache.ttl},
        "search": {"size": len(search_cache), "maxsize": search_cache.maxsize, "ttl": search_cache.ttl},
    }
