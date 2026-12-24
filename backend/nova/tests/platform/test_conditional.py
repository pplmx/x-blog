"""Conditional-response + cache headers on cacheable public GETs.

Cacheable public endpoints build their responses via ``app.core.conditional``: a
200 carries a strong ETag + ``Cache-Control: public, max-age=60``, and a
matching ``If-None-Match`` revalidation returns a 304 without a body. The same
ETag must be stable across an in-memory cache hit/miss so revalidation works.
"""

import pytest

PUBLIC_CACHE_CONTROL = "public, max-age=60"


def _etag_of(response) -> str | None:
    return response.headers.get("etag")


async def test_posts_list_has_etag_cache_control_and_304(client, auth_headers):
    created = await client.post(
        "/api/posts",
        json={"title": "Cond", "slug": "cond-list", "content": "C", "published": True},
        headers=auth_headers,
    )
    assert created.status_code == 201

    first = await client.get("/api/posts")
    assert first.status_code == 200
    etag = _etag_of(first)
    assert etag
    assert first.headers.get("Cache-Control") == PUBLIC_CACHE_CONTROL

    second = await client.get("/api/posts")
    assert second.status_code == 200
    assert _etag_of(second) == etag, "ETag must be stable across cache hit"

    not_modified = await client.get("/api/posts", headers={"If-None-Match": etag})
    assert not_modified.status_code == 304
    assert not_modified.content == b""
    assert _etag_of(not_modified) == etag


async def test_archive_is_conditional(client):
    response = await client.get("/api/posts/archive")
    assert response.status_code == 200
    etag = _etag_of(response)
    assert etag
    assert response.headers.get("Cache-Control") == PUBLIC_CACHE_CONTROL
    assert (await client.get("/api/posts/archive", headers={"If-None-Match": etag})).status_code == 304


async def test_popular_related_adjacent_are_conditional(client, auth_headers):
    created = await client.post(
        "/api/posts",
        json={"title": "Pop", "slug": "cond-pop", "content": "C", "published": True},
        headers=auth_headers,
    )
    post_id = created.json()["id"]
    for path in ("/api/posts/popular/list", f"/api/posts/{post_id}/related", f"/api/posts/{post_id}/adjacent"):
        response = await client.get(path)
        assert response.status_code == 200, path
        etag = _etag_of(response)
        assert etag, path
        assert response.headers.get("Cache-Control") == PUBLIC_CACHE_CONTROL, path
        assert (await client.get(path, headers={"If-None-Match": etag})).status_code == 304, path


async def test_categories_and_tags_are_conditional(client, auth_headers):
    await client.post("/api/categories", json={"name": "CondCat"}, headers=auth_headers)
    await client.post("/api/tags", json={"name": "CondTag"}, headers=auth_headers)

    for path in ("/api/categories", "/api/tags"):
        response = await client.get(path)
        assert response.status_code == 200
        etag = _etag_of(response)
        assert etag
        assert response.headers.get("Cache-Control") == PUBLIC_CACHE_CONTROL
        not_modified = await client.get(path, headers={"If-None-Match": etag})
        assert not_modified.status_code == 304

    categories = (await client.get("/api/categories")).json()
    assert categories, "expected the created category to be listed"
    cat_id = categories[0]["id"]
    response = await client.get(f"/api/categories/{cat_id}")
    assert response.status_code == 200
    assert _etag_of(response)
    assert response.headers.get("Cache-Control") == PUBLIC_CACHE_CONTROL


async def test_series_list_and_detail_are_conditional(client, auth_headers):
    created = await client.post(
        "/api/series",
        json={"title": "Cond Series", "slug": "cond-series", "description": "d"},
        headers=auth_headers,
    )
    assert created.status_code == 201
    # Assign a post to the series so the detail has content.
    post = await client.post(
        "/api/posts",
        json={
            "title": "SeriesPost",
            "slug": "cond-sp",
            "content": "C",
            "published": True,
            "series_id": created.json()["id"],
        },
        headers=auth_headers,
    )
    assert post.status_code == 201

    for path in ("/api/series", "/api/series/cond-series"):
        response = await client.get(path)
        assert response.status_code == 200
        etag = _etag_of(response)
        assert etag
        assert response.headers.get("Cache-Control") == PUBLIC_CACHE_CONTROL
        assert (await client.get(path, headers={"If-None-Match": etag})).status_code == 304


async def test_feed_304_now_carries_cache_control(client):
    """Feeds keep their ETag/304 and now also set Cache-Control so
    the earlier no-store default cannot neuter feed caching."""
    response = await client.get("/rss/feed.xml")
    assert response.status_code == 200
    etag = _etag_of(response)
    assert etag
    assert response.headers.get("Cache-Control") == PUBLIC_CACHE_CONTROL
    not_modified = await client.get("/rss/feed.xml", headers={"If-None-Match": etag})
    assert not_modified.status_code == 304
    assert not_modified.headers.get("Cache-Control") == PUBLIC_CACHE_CONTROL


async def test_if_none_match_accepts_weak_and_wildcard_forms(client):
    """RFC 9110 weak comparison: W/ ETags match and ``*`` matches any current tag."""
    response = await client.get("/api/posts/archive")
    etag = _etag_of(response)
    assert etag
    assert (await client.get("/api/posts/archive", headers={"If-None-Match": f"W/{etag}"})).status_code == 304
    assert (await client.get("/api/posts/archive", headers={"If-None-Match": "*"})).status_code == 304


@pytest.mark.parametrize(
    "path",
    [
        "/rss/feed.xml",
        "/rss/atom.xml",
        "/sitemap.xml",
        "/api/posts",
        "/api/series",
        "/api/categories",
        "/api/tags",
        "/api/posts/archive",
    ],
)
async def test_conditional_responses_never_store(client, path):
    """Every cacheable conditional response must still respect If-None-Match
    (200 -> 304) end to end; this is a smoke that the helper wires correctly
    across the router families."""
    response = await client.get(path)
    etag = _etag_of(response)
    assert etag, f"expected an ETag on {path}"
    assert response.headers.get("Cache-Control") == PUBLIC_CACHE_CONTROL, path
    assert (await client.get(path, headers={"If-None-Match": etag})).status_code == 304, path
