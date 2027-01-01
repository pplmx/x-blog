"""Application cache definitions: in-process L1 plus optional Valkey L2.

Expensive caches that are actually read by the application live here; the
posts/series/feeds namespaces are registered with ``shared_cache`` so an L1 miss
can read through to Valkey and writes populate both layers.
- categories_cache / tags_cache: long-lived (30 min) for enum-like data.
- posts_list_cache: short-lived (5 min TTL) serialized PostListResponse
  payloads keyed by the full public filter tuple (page, limit, filters...).
  Values are plain dicts (never live ORM objects) so they survive across
  per-request Sessions. Invalidated on post create/update/delete (admin
  writes) and on every increment of a post's live counters — the payloads
  embed views/likes, so a pageview/like must drop them too or public lists
  show stale counts until the TTL (the counters do not, however, affect list
  ordering).
"""

from __future__ import annotations

import json

from cachetools import TTLCache

from app.infra import shared_cache
from app.infra.valkey import publish_invalidation
from app.middleware.logging import get_logger

logger = get_logger(__name__)

# Explicit 3-arg generic (key, value, size) so ``ty`` types cache reads and
# writes; cachetools cannot infer KT/VT from its constructor arguments.
# Category/Tag lists cached as plain dicts (not ORM objects) so they survive
# across per-request Sessions; see repositories/categories.py and tags.py.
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
# Series detail caches keyed by slug; invalidated by post/series writes.
series_cache: TTLCache[str, dict, float] = TTLCache(  # type: ignore[reportAssignmentType]
    maxsize=64, ttl=300
)
# Rendered feed/sitemap XML cache; invalidated on post/taxonomy writes, 5m TTL
# safety net, maxsize 64 to avoid evicting every feed under normal crawls.
feed_cache: TTLCache[tuple | str, str, float] = TTLCache(  # type: ignore[reportAssignmentType]
    maxsize=64, ttl=300
)
# Search-endpoint feeds carry arbitrary query-derived keys; keep them out of
# the main feed/sitemap cache so hostile/broad? search RSS traffic cannot evict
# core RSS/sitemap entries or bloat the shared feed namespace.
search_feed_cache: TTLCache[tuple | str, str, float] = TTLCache(  # type: ignore[reportAssignmentType]
    maxsize=32, ttl=300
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
shared_cache.register("rss_search", search_feed_cache, 300)
shared_cache.register("search", search_cache, 300)
shared_cache.register("categories", categories_cache, int(categories_cache.ttl))
shared_cache.register("tags", tags_cache, int(tags_cache.ttl))
shared_cache.register("upload_refs", upload_refs_cache, int(upload_refs_cache.ttl))

# Single source of truth for which local caches each invalidation scope drops.
# Both local clear_* calls and cross-worker pub/sub messages use the same table
# so a new dependency added to one branch cannot silently drift on the peer.
_SCOPE_CACHES: dict[str, tuple[TTLCache, ...]] = {
    "posts": (
        posts_list_cache,
        feed_cache,
        search_feed_cache,
        series_cache,
        upload_refs_cache,
        search_cache,
    ),
    "counters": (posts_list_cache, series_cache, search_cache),
    "search": (search_cache, search_feed_cache),
    "feeds": (feed_cache, search_feed_cache, upload_refs_cache, search_cache),
    "series": (series_cache, search_cache, search_feed_cache),
    "upload_refs": (upload_refs_cache,),
    "categories": (categories_cache, search_cache, search_feed_cache),
    "tags": (tags_cache, search_cache, search_feed_cache),
}
_ALL_CACHES: tuple[TTLCache, ...] = (
    categories_cache,
    tags_cache,
    posts_list_cache,
    feed_cache,
    search_feed_cache,
    series_cache,
    upload_refs_cache,
    search_cache,
)


def _publish(scope: str, versions: dict[str, str] | None = None) -> None:
    publish_invalidation(json.dumps({"scope": scope, "versions": versions or {}}, sort_keys=True))


def _clear_scope(scope: str) -> None:
    caches = _ALL_CACHES if scope in {"*", "all"} else _SCOPE_CACHES.get(scope, ())
    for cache in caches:
        cache.clear()


def clear_all_local():
    """Drop every in-process cache without publishing an invalidation.

    Used by the pub/sub listener and by ``cache_clear``; keeping this separate
    prevents a peer's invalidation message from being re-broadcast.
    """
    _clear_scope("*")


def invalidate_from_peer(message: str) -> None:
    """Pub/sub callback: another worker wrote, so drop this worker's copies.

    Messages must be the versioned JSON payload ``{"scope": ..., "versions":
    {...}}`` (versions may be empty for local-only namespaces). Malformed or
    incomplete messages are ignored without touching caches or versions.
    """
    if message == "__resync__":
        shared_cache.resync()
        clear_all_local()
        return
    try:
        payload = json.loads(message)
    except ValueError, TypeError:
        return
    if not isinstance(payload, dict):
        return
    scope = payload.get("scope")
    versions = payload.get("versions")
    if (
        not isinstance(scope, str)
        or not isinstance(versions, dict)
        or not all(isinstance(k, str) and isinstance(v, str) for k, v in versions.items())
    ):
        return
    shared_cache.set_versions(versions)
    _clear_scope(scope)
    logger.info("cache_invalidated_by_peer", extra={"scope": scope, "versions": sorted(versions)})


def cache_clear():
    """Clear all caches."""
    tokens = shared_cache.bump(
        ["posts", "feeds", "rss_search", "series", "search", "upload_refs", "categories", "tags"]
    )
    clear_all_local()
    _publish("*", tokens)
    logger.info("cache_cleared")


def clear_feeds_cache():
    """Clear the rendered RSS/Atom/sitemap cache plus page-reference metadata.

    Post writes bust feeds via clear_posts_list_cache, but page writes (round
    347) only change the sitemap (they never surface in RSS/Atom), so they bust
    just the feed cache — NOT the posts list / series / upload-refs caches a
    post write invalidates. A page create/update/delete must re-render the
    sitemap so a newly published page reaches crawlers within a write, not a
    TTL expiry, and must refresh the cached media-reference map because page
    Markdown can embed uploads the delete guard protects.
    """
    tokens = shared_cache.bump(["feeds", "rss_search", "upload_refs", "search"])
    _clear_scope("feeds")
    _publish("feeds", tokens)
    logger.info("feeds_cache_cleared")


def clear_categories_cache():
    """Clear categories cache and search results filtered by category name."""
    tokens = shared_cache.bump(["categories", "search", "rss_search"])
    _clear_scope("categories")
    _publish("categories", tokens)
    logger.info("categories_cache_cleared")


def clear_tags_cache():
    """Clear tags cache and search results filtered by tag name."""
    tokens = shared_cache.bump(["tags", "search", "rss_search"])
    _clear_scope("tags")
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
    tokens = shared_cache.bump(["posts", "feeds", "rss_search", "series", "search", "upload_refs"])
    _clear_scope("posts")
    _publish("posts", tokens)
    logger.info("posts_list_cache_cleared")


def clear_counter_caches():
    """Explicitly drop caches that embed post-view/like counters.

    Routine pageviews and likes intentionally leave the short-TTL posts/series/
    search caches warm (counter fields may lag by at most their TTL); calling a
    global invalidation per view made hot caches almost permanently cold and
    fanned a Valkey publish out on every request. This helper remains for
    occasional bulk counter rewrites (backup restore, account deletion, admin
    maintenance) where waiting for the TTL would be surprising.
    """
    tokens = shared_cache.bump(["posts", "series", "search"])
    _clear_scope("counters")
    _publish("counters", tokens)
    logger.info("counter_caches_cleared")


def clear_series_cache():
    """Clear the series cache (invalidated on any series write)."""
    tokens = shared_cache.bump(["series", "search", "rss_search"])
    _clear_scope("series")
    _publish("series", tokens)
    logger.info("series_cache_cleared")


def clear_upload_refs_cache():
    """Clear the media-library reference map (post-write invalidation).

    Called by clear_posts_list_cache on every post write, and by the test
    fixture so cross-test DB rollbacks never leak a stale reference map.
    """
    tokens = shared_cache.bump(["upload_refs"])
    _clear_scope("upload_refs")
    _publish("upload_refs", tokens)
    logger.info("upload_refs_cache_cleared")


def get_cache_info() -> dict[str, dict[str, int | float]]:
    """Get cache statistics."""
    return {
        "categories": {"size": len(categories_cache), "maxsize": categories_cache.maxsize, "ttl": categories_cache.ttl},
        "tags": {"size": len(tags_cache), "maxsize": tags_cache.maxsize, "ttl": tags_cache.ttl},
        "posts": {"size": len(posts_list_cache), "maxsize": posts_list_cache.maxsize, "ttl": posts_list_cache.ttl},
        "feeds": {"size": len(feed_cache), "maxsize": feed_cache.maxsize, "ttl": feed_cache.ttl},
        "rss_search": {
            "size": len(search_feed_cache),
            "maxsize": search_feed_cache.maxsize,
            "ttl": search_feed_cache.ttl,
        },
        "series": {"size": len(series_cache), "maxsize": series_cache.maxsize, "ttl": series_cache.ttl},
        "search": {"size": len(search_cache), "maxsize": search_cache.maxsize, "ttl": search_cache.ttl},
        "upload_refs": {
            "size": len(upload_refs_cache),
            "maxsize": upload_refs_cache.maxsize,
            "ttl": upload_refs_cache.ttl,
        },
    }
