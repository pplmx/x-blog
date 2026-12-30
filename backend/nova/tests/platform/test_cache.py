"""Tests for cache module.

Covers the in-app caches: categories_cache, tags_cache (30-min TTL), and
posts_list_cache (5-min TTL, serialized-dict payloads, write-invalidated).
The posts/detail/stats caches and the cached() decorator were removed in a
prior dead-code cleanup; only the caches the app actually reads are covered.
"""

import json

import pytest

from app.core.database import get_db
from app.infra.cache import (
    cache_clear,
    categories_cache,
    clear_categories_cache,
    clear_counter_caches,
    clear_posts_list_cache,
    clear_tags_cache,
    feed_cache,
    get_cache_info,
    invalidate_from_peer,
    posts_list_cache,
    search_cache,
    series_cache,
    tags_cache,
)


def test_cache_clear():
    """Test clearing all caches and bumping every shared namespace."""
    from app.infra import shared_cache

    # Add something to cache first
    categories_cache["test"] = "value"
    tags_cache["test"] = "value"
    posts_list_cache["test"] = "value"
    search_cache["test"] = "value"

    # Clear
    cache_clear()

    # Verify empty
    assert len(categories_cache) == 0
    assert len(tags_cache) == 0
    assert len(posts_list_cache) == 0
    assert len(search_cache) == 0
    assert {"categories", "tags", "posts", "feeds", "rss_search", "series", "search"} <= set(shared_cache._VERSIONS)


def test_clear_categories_cache():
    """Test clearing categories cache specifically."""
    categories_cache["key"] = "value"

    clear_categories_cache()

    assert len(categories_cache) == 0


def test_clear_tags_cache():
    """Test clearing tags cache specifically."""
    tags_cache["key"] = "value"

    clear_tags_cache()

    assert len(tags_cache) == 0


def test_clear_posts_list_cache():
    """Test clearing the posts list cache specifically."""
    posts_list_cache[(1, 10, None, None)] = [{"id": 1}]
    search_cache[("python", 1)] = {"items": []}

    clear_posts_list_cache()

    assert len(posts_list_cache) == 0
    assert len(search_cache) == 0


def test_clear_feeds_cache_drops_upload_references_too():
    """Page writes call clear_feeds_cache; page Markdown can embed uploads."""
    from app.infra import shared_cache
    from app.infra.cache import clear_feeds_cache, upload_refs_cache

    feed_cache[("feed",)] = "<rss/>"
    upload_refs_cache["all"] = {"/static/uploads/2026/01/x.png": [(1, "Page")]}
    clear_feeds_cache()
    assert not feed_cache
    assert not upload_refs_cache
    assert "upload_refs" in shared_cache._VERSIONS


def test_clear_counter_caches_drops_lists_and_series_but_keeps_feeds():
    """A pageview/like must drop the posts-list AND series-detail caches
    (both embed the same PostList views/likes — the series detail renders
    per-episode counters, so leaving it cached served frozen numbers for the
    300s TTL) while keeping the rendered RSS/Atom/sitemap feeds warm
    (they carry no counters; per-view full-stack clears kept them cold)."""
    posts_list_cache[(1, 10, None, None)] = [{"id": 1}]
    series_cache["deep-dive"] = {"items": [{"slug": "ep", "views": 7, "likes": 1}]}
    feed_cache[("feed",)] = "<rss/>"
    search_cache[("python", 1)] = {"items": [{"views": 7}]}

    clear_counter_caches()

    assert len(posts_list_cache) == 0
    assert len(series_cache) == 0
    assert len(feed_cache) == 1
    assert len(search_cache) == 0


def test_posts_list_cache_set_get():
    """Test set/get lifecycle of the posts list cache."""
    assert posts_list_cache.get((2, 10, None, None)) is None
    payload = {"items": [{"id": 2}], "pagination": {"page": 2}}
    posts_list_cache[(2, 10, None, None)] = payload
    assert posts_list_cache.get((2, 10, None, None)) == payload


def test_get_cache_info():
    """Test getting cache information."""
    info = get_cache_info()

    # Check structure — every cache the app reads is reported
    assert set(info.keys()) == {
        "categories",
        "tags",
        "posts",
        "feeds",
        "rss_search",
        "series",
        "search",
        "upload_refs",
    }

    # Check each cache has required fields
    for _cache_name, cache_info in info.items():
        assert "size" in cache_info
        assert "maxsize" in cache_info
        assert "ttl" in cache_info
        assert isinstance(cache_info["size"], int)
        assert isinstance(cache_info["maxsize"], int)
        assert isinstance(cache_info["ttl"], int)


async def test_get_db_yields_session_and_closes():
    """get_db() should yield a Session instance and close it after use."""
    db_generator = get_db()
    db = await anext(db_generator)
    assert db is not None
    assert hasattr(db, "close")
    # get_db yields an AsyncSession (SQLAlchemy 2.0) — .query was removed; the
    # session exposes .execute for querying now.
    assert hasattr(db, "execute")

    # The generator should raise StopAsyncIteration when exhausted, indicating
    # the finally block (db.close()) has executed.
    with pytest.raises(StopAsyncIteration):
        await anext(db_generator)


def test_peer_invalidation_clears_every_local_cache():
    categories_cache["k"] = [{"id": 1, "name": "x"}]
    posts_list_cache[("p",)] = {"items": []}
    invalidate_from_peer(json.dumps({"scope": "*", "versions": {"posts": "new"}}))
    assert not categories_cache
    assert not posts_list_cache


def test_counter_invalidation_keeps_taxonomy_caches_warm():
    categories_cache["k"] = [{"id": 1, "name": "x"}]
    posts_list_cache[("p",)] = {"items": []}
    invalidate_from_peer(json.dumps({"scope": "counters", "versions": {"posts": "new"}}))
    assert categories_cache
    assert not posts_list_cache


@pytest.mark.parametrize(
    "message",
    [
        "*",
        "posts",
        json.dumps({"scope": "posts"}),
        json.dumps({"versions": {"posts": "new"}}),
        json.dumps({"scope": "posts", "versions": {"posts": 1}}),
        json.dumps(["posts"]),
        "not json",
    ],
)
def test_peer_malformed_messages_are_ignored(message):
    from app.infra import shared_cache

    categories_cache["k"] = [{"id": 1, "name": "x"}]
    posts_list_cache[("p",)] = {"items": []}
    before_versions = dict(shared_cache._VERSIONS)
    invalidate_from_peer(message)

    assert categories_cache == {"k": [{"id": 1, "name": "x"}]}
    assert posts_list_cache == {("p",): {"items": []}}
    assert before_versions == shared_cache._VERSIONS


def test_peer_series_invalidation_clears_search_cache_too():
    series_cache["s"] = {"slug": "s"}
    search_cache[("python", 1)] = {"items": []}
    posts_list_cache[("p",)] = {"items": []}
    invalidate_from_peer(json.dumps({"scope": "series", "versions": {}}))
    assert not series_cache
    assert not search_cache
    assert posts_list_cache


def test_peer_upload_refs_versioned_empty_versions_clears_cache():
    from app.infra.cache import upload_refs_cache

    upload_refs_cache["all"] = {"https://x/y.png": [(1, "post")]}
    invalidate_from_peer(json.dumps({"scope": "upload_refs", "versions": {}}))
    assert not upload_refs_cache
