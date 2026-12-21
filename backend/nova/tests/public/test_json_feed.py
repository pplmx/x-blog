"""JSON Feed 1.1 endpoint: schema, scoped/language filtering, safety, conditional GET."""

from __future__ import annotations

import json


async def _make_post(client, auth_headers, title, slug, **extra):
    payload = {
        "title": title,
        "slug": slug,
        "content": f"content of {slug}",
        "excerpt": f"excerpt of {slug}",
        "published": True,
        **extra,
    }
    response = await client.post("/api/posts", json=payload, headers=auth_headers)
    assert response.status_code == 201, response.text
    return response.json()


async def test_json_feed_empty_document(client):
    response = await client.get("/rss/feed.json")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/feed+json"
    payload = json.loads(response.text)
    assert payload["version"] == "https://jsonfeed.org/version/1.1"
    assert payload["title"]
    assert payload["home_page_url"]
    assert payload["feed_url"].endswith("/rss/feed.json")
    assert payload["items"] == []
    assert "language" not in payload


async def test_json_feed_items_dates_and_safe_full_content(client, auth_headers, monkeypatch):
    monkeypatch.setattr("app.routers.rss.settings.site_url", "https://blog.example")
    post = await _make_post(
        client,
        auth_headers,
        "R&D <Notes>",
        "json-feed-post",
        content=(
            "**bold** and `code`.\n\n"
            '<a href="https://ok.example/?a=1">safe</a>'
            '<a href="javascript:alert(1)">bad</a>'
            "<script>alert(1)</script>\n\n"
            "![Diagram](/static/uploads/diagram.png)"
        ),
        publish_at="2026-01-02T03:04:05Z",
    )

    response = await client.get("/rss/feed.json")
    assert response.status_code == 200
    payload = json.loads(response.text)
    assert payload["items"]
    item = next(entry for entry in payload["items"] if entry["id"].endswith(post["slug"]))
    assert item["url"] == "https://blog.example/posts/json-feed-post"
    assert item["title"] == "R&D <Notes>"
    assert item["date_published"] == "2026-01-02T03:04:05Z"
    assert item["date_modified"]
    assert item["summary"] == "excerpt of json-feed-post"
    html = item["content_html"]
    assert "<strong>bold</strong>" in html
    assert "<code>code</code>" in html
    assert "javascript:" not in html
    assert "<script" not in html
    assert 'href="https://ok.example/?a=1"' in html
    assert 'src="https://blog.example/static/uploads/diagram.png"' in html


async def test_json_feed_excerpt_mode_uses_content_text(client, auth_headers):
    await _make_post(client, auth_headers, "Excerpt Post", "json-excerpt", excerpt="Short summary")

    response = await client.get("/rss/feed.json?full=false")
    assert response.status_code == 200
    item = json.loads(response.text)["items"][0]
    assert item["content_text"] == "Short summary"
    assert "content_html" not in item


async def test_json_feed_scoped_and_language_filtering(client, auth_headers):
    category = await client.post("/api/categories", json={"name": "JSON Cat", "slug": "json-cat"}, headers=auth_headers)
    cat_id = category.json()["id"]
    tag = await client.post("/api/tags", json={"name": "jsontag", "slug": "jsontag"}, headers=auth_headers)
    tag_id = tag.json()["id"]
    await _make_post(client, auth_headers, "JSON ZH", "json-zh", category_id=cat_id, language="zh")
    await _make_post(client, auth_headers, "JSON EN", "json-en", tags=["jsontag"], language="en")
    await _make_post(client, auth_headers, "Other", "json-other")

    by_category = await client.get(f"/rss/feed.json?category_id={cat_id}")
    assert by_category.status_code == 200
    payload = json.loads(by_category.text)
    assert [item["title"] for item in payload["items"]] == ["JSON ZH"]
    assert payload["feed_url"].endswith(f"/rss/feed.json?category_id={cat_id}")
    assert "JSON Cat" in payload["title"]

    by_tag = await client.get(f"/rss/feed.json?tag_id={tag_id}")
    assert by_tag.status_code == 200
    payload = json.loads(by_tag.text)
    assert [item["title"] for item in payload["items"]] == ["JSON EN"]
    assert "#jsontag" in payload["title"]
    assert payload["feed_url"].endswith(f"/rss/feed.json?tag_id={tag_id}")

    by_lang = await client.get("/rss/feed.json?lang=en")
    assert by_lang.status_code == 200
    payload = json.loads(by_lang.text)
    assert [item["title"] for item in payload["items"]] == ["JSON EN"]
    assert payload["language"] == "en"
    assert payload["feed_url"].endswith("/rss/feed.json?lang=en")

    assert (await client.get("/rss/feed.json?category_id=1&tag_id=1")).status_code == 400
    assert (await client.get("/rss/feed.json?category_id=999999")).status_code == 404
    assert (await client.get("/rss/feed.json?tag_id=999999")).status_code == 404
    assert (await client.get("/rss/feed.json?lang=fr")).status_code == 422


async def test_json_feed_etag_304_and_language_isolation(client, auth_headers):
    await _make_post(client, auth_headers, "Cache ZH", "json-cache-zh", language="zh")
    await _make_post(client, auth_headers, "Cache EN", "json-cache-en", language="en")

    first = await client.get("/rss/feed.json?lang=zh")
    assert first.status_code == 200
    etag = first.headers.get("etag")
    assert etag
    assert first.headers["content-type"] == "application/feed+json"
    assert (await client.get("/rss/feed.json?lang=zh", headers={"If-None-Match": etag})).status_code == 304
    cross = await client.get("/rss/feed.json?lang=en", headers={"If-None-Match": etag})
    assert cross.status_code == 200
    assert "Cache EN" in cross.text


async def test_json_feed_excludes_draft_and_future_posts(client, auth_headers):
    await client.post(
        "/api/posts",
        json={"title": "Hidden Draft", "slug": "json-draft", "content": "x", "published": False},
        headers=auth_headers,
    )
    await _make_post(
        client,
        auth_headers,
        "Future JSON",
        "json-future",
        publish_at="2999-01-01T00:00:00Z",
    )
    await _make_post(client, auth_headers, "Live JSON", "json-live")
    response = await client.get("/rss/feed.json")
    assert response.status_code == 200
    titles = [item["title"] for item in json.loads(response.text)["items"]]
    assert titles == ["Live JSON"]
