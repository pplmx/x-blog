"""Search-filtered RSS/JSON subscription feed tests."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse
from xml.etree import ElementTree


async def _make_post(client, auth_headers, title, slug, **extra):
    payload = {
        "title": title,
        "slug": slug,
        "content": f"content of {slug} with searchable token",
        "excerpt": f"excerpt of {slug}",
        "published": True,
        **extra,
    }
    response = await client.post("/api/posts", json=payload, headers=auth_headers)
    assert response.status_code == 201, response.text
    return response.json()


async def _seed_posts(client, auth_headers):
    category = await client.post(
        "/api/categories", json={"name": "Search Feed Cat", "slug": "search-feed-cat"}, headers=auth_headers
    )
    cat_id = category.json()["id"]
    await client.post("/api/tags", json={"name": "searchtag", "slug": "searchtag"}, headers=auth_headers)
    rust = await _make_post(
        client,
        auth_headers,
        "Rust Async <Feed>",
        "search-feed-rust",
        category_id=cat_id,
        tags=["searchtag"],
        language="en",
        content="**safe** rust concurrency content",
        publish_at="2026-01-02T03:04:05Z",
    )
    await _make_post(
        client,
        auth_headers,
        "Baking Bread",
        "search-feed-baking",
        language="zh",
        content="baking content",
        publish_at="2026-01-03T03:04:05Z",
    )
    await _make_post(
        client,
        auth_headers,
        "Rust Draft",
        "search-feed-draft",
        published=False,
        language="en",
        content="rust draft",
    )
    return rust, cat_id


class TestSearchFeedValidation:
    async def test_requires_query_and_validates_params(self, client):
        assert (await client.get("/rss/search.xml")).status_code == 422
        assert (await client.get("/rss/search.xml", params={"q": " "})).status_code == 422
        assert (await client.get("/rss/search.json", params={"q": "的"})).status_code == 422
        too_many = " ".join(f"term{i}" for i in range(11))
        assert (await client.get("/rss/search.xml", params={"q": too_many})).status_code == 422
        assert (await client.get("/rss/search.xml", params={"q": "rust", "sort": "bogus"})).status_code == 422
        assert (await client.get("/rss/search.xml", params={"q": "rust", "date_from": "not-a-date"})).status_code == 422


class TestSearchFeedCaching:
    async def test_search_feeds_use_dedicated_cache_namespace(self, client, auth_headers):
        from app.infra import cache as cache_module

        await _seed_posts(client, auth_headers)
        cache_module.feed_cache.clear()
        cache_module.search_feed_cache.clear()
        response = await client.get("/rss/search.xml", params={"q": "rust"})
        assert response.status_code == 200, response.text
        assert any(key[0] == "rss-search" for key in cache_module.search_feed_cache)
        assert not cache_module.feed_cache
        # Core feed/sitemap entries share the main feed namespace and are not
        # displaced by arbitrary query-derived search-feed keys.
        assert (await client.get("/rss/feed.xml")).status_code == 200
        assert (await client.get("/sitemap.xml")).status_code == 200
        for _ in range(40):
            assert (await client.get("/rss/search.xml", params={"q": f"unique-query-{_}"})).status_code == 200
        assert any(key[0] == "rss-search" for key in cache_module.search_feed_cache)
        assert any(key[0] == "feed" for key in cache_module.feed_cache)
        assert "sitemap" in cache_module.feed_cache


class TestSearchFeedContent:
    async def test_raw_date_bounds_isolated_in_cache_and_self_link(self, client, auth_headers, monkeypatch):
        """Equivalent parsed dates with different raw spelling must not share a cached self URL."""
        monkeypatch.setattr("app.routers.rss.settings.site_url", "https://blog.example")
        await _seed_posts(client, auth_headers)

        bare = await client.get(
            "/rss/search.xml",
            params={"q": "rust", "date_from": "2026-01-01", "date_to": "2026-01-02"},
        )
        full = await client.get(
            "/rss/search.xml",
            params={
                "q": "rust",
                "date_from": "2026-01-01T00:00:00",
                "date_to": "2026-01-02T23:59:59",
            },
        )
        assert bare.status_code == 200, bare.text
        assert full.status_code == 200, full.text
        atom = "{http://www.w3.org/2005/Atom}"
        bare_self = ElementTree.fromstring(bare.text).find(f".//{atom}link[@rel='self']")
        full_self = ElementTree.fromstring(full.text).find(f".//{atom}link[@rel='self']")
        assert bare_self is not None and full_self is not None
        assert parse_qs(urlparse(bare_self.attrib["href"]).query)["date_from"] == ["2026-01-01"]
        assert parse_qs(urlparse(full_self.attrib["href"]).query)["date_from"] == ["2026-01-01T00:00:00"]

    async def test_rss_feed_filters_by_query_and_language_and_self_links(self, client, auth_headers, monkeypatch):
        monkeypatch.setattr("app.routers.rss.settings.site_url", "https://blog.example")
        rust, _ = await _seed_posts(client, auth_headers)

        response = await client.get(
            "/rss/search.xml",
            params={"q": "rust", "language": "en", "category": "Search Feed Cat", "tag": "searchtag"},
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/rss+xml"
        content = response.text
        assert 'Search "rust"' in content
        assert "Baking Bread" not in content
        assert "Rust Draft" not in content
        assert "<content:encoded>" in content
        assert "<strong>safe</strong>" in content

        root = ElementTree.fromstring(content)
        assert root.findtext(".//item/title") == "Rust Async <Feed>"
        assert rust["slug"] in root.findtext(".//item/link")
        atom = "{http://www.w3.org/2005/Atom}"
        self_link = root.find(f".//{atom}link[@rel='self']")
        assert self_link is not None
        parsed = urlparse(self_link.attrib["href"])
        assert parsed.path == "/rss/search.xml"
        assert parse_qs(parsed.query) == {
            "q": ["rust"],
            "category": ["Search Feed Cat"],
            "tag": ["searchtag"],
            "language": ["en"],
        }

    async def test_json_feed_supports_filters_sort_excerpt_mode_and_conditional_get(
        self, client, auth_headers, monkeypatch
    ):
        monkeypatch.setattr("app.routers.rss.settings.site_url", "https://blog.example")
        rust, _ = await _seed_posts(client, auth_headers)

        response = await client.get(
            "/rss/search.json",
            params={
                "q": "rust",
                "category": "Search Feed Cat",
                "language": "en",
                "sort": "newest",
                "full": "false",
            },
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/feed+json"
        payload = json.loads(response.text)
        assert payload["version"] == "https://jsonfeed.org/version/1.1"
        assert 'Search "rust"' in payload["title"]
        assert [item["title"] for item in payload["items"]] == ["Rust Async <Feed>"]
        assert payload["items"][0]["id"].endswith(rust["slug"])
        assert payload["items"][0]["content_text"] == "excerpt of search-feed-rust"
        assert "content_html" not in payload["items"][0]
        parsed = urlparse(payload["feed_url"])
        assert parsed.path == "/rss/search.json"
        assert parse_qs(parsed.query) == {
            "q": ["rust"],
            "category": ["Search Feed Cat"],
            "language": ["en"],
            "sort": ["newest"],
            "full": ["false"],
        }

        etag = response.headers.get("etag")
        assert etag
        cached = await client.get(
            "/rss/search.json",
            params={
                "q": "rust",
                "category": "Search Feed Cat",
                "language": "en",
                "sort": "newest",
                "full": "false",
            },
            headers={"If-None-Match": etag},
        )
        assert cached.status_code == 304

    async def test_search_feed_date_range_filter(self, client, auth_headers):
        await _seed_posts(client, auth_headers)
        response = await client.get(
            "/rss/search.xml",
            params={
                "q": "rust",
                "language": "en",
                "date_from": "2026-01-02",
                "date_to": "2026-01-02",
            },
        )
        assert response.status_code == 200, response.text
        assert "search-feed-rust" in response.text
        future = await client.get(
            "/rss/search.xml",
            params={"q": "rust", "language": "en", "date_from": "2026-02-01"},
        )
        assert future.status_code == 200
        assert "search-feed-rust" not in future.text
