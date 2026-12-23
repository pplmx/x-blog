"""Public agent surfaces: llms.txt, markdown posts, and read-only MCP."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from app import auth, models


async def _add_post(
    db_session,
    *,
    slug: str,
    title: str,
    content: str = "# Hello\n\nAgent searchable content.",
    language: str = "zh",
    published: bool = True,
    publish_at: datetime | None = None,
    excerpt: str | None = None,
    author_id: int | None = None,
) -> models.Post:
    post = models.Post(
        title=title,
        slug=slug,
        language=language,
        content=content,
        excerpt=excerpt,
        published=published,
        publish_at=publish_at,
        author_id=author_id,
    )
    db_session.add(post)
    await db_session.flush()
    return post


async def test_llms_txt_lists_only_public_posts_with_markdown_and_mcp(client, db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "site_url", "https://blog.example")
    monkeypatch.setattr(settings, "site_title", "Example Blog")
    monkeypatch.setattr(settings, "site_description", "Notes on systems")
    await _add_post(db_session, slug="hello-world", title="Hello [World]", excerpt="First post")
    series = models.Series(title="Deep Dive", slug="deep-dive", description="Long reads")
    db_session.add(series)
    await db_session.flush()
    await _add_post(
        db_session,
        slug="part-two",
        title="Part Two",
        language="en",
        content="English body",
        publish_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1),
    )
    hidden = await _add_post(db_session, slug="draft-only", title="Secret Draft", published=False)
    hidden.content = "SECRET-CONTENT"
    await _add_post(
        db_session,
        slug="future-post",
        title="Future Post",
        published=True,
        publish_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1),
    )
    db_session.add(models.Page(slug="privacy", title="Privacy [Policy]", content="Page body", published=True))
    db_session.add(models.Page(slug="secret-page", title="Secret Page", content="secret", published=False))
    await db_session.commit()

    response = await client.get("/llms.txt")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/markdown")
    body = response.text
    assert body.startswith("# Example Blog\n\n> Notes on systems")
    assert "[Hello \\[World\\]](https://blog.example/posts/hello-world)" in body
    assert "https://blog.example/posts/part-two" in body
    assert "draft-only" not in body
    assert "future-post" not in body
    assert "SECRET-CONTENT" not in body
    assert "https://blog.example/series/deep-dive" in body
    assert "[Privacy \\[Policy\\]](https://blog.example/pages/privacy)" in body
    assert "secret-page" not in body
    assert "https://blog.example/mcp" in body
    assert "https://blog.example/rss/feed.json" in body
    assert "https://blog.example/rss/podcast.xml" in body
    assert "https://blog.example/rss/podcast.json" in body
    assert "https://blog.example/rss/comments.json" in body
    assert "`list_posts`" in body
    assert "`get_post_manifest`" in body
    assert "`list_pages`" in body
    assert "`get_page`" in body
    assert "`list_categories`" in body
    assert "`list_tags`" in body
    assert "`list_authors`" in body
    assert "`list_archive`" in body
    assert "`get_site_info`" in body
    assert "https://blog.example/posts/{slug}.md" in body
    assert "https://blog.example/api/posts/{slug}/markdown" in body
    assert "https://blog.example/pages/{slug}.md" in body
    assert "https://blog.example/api/pages/{slug}/markdown" in body
    assert response.headers["etag"]
    cached = await client.get("/llms.txt", headers={"If-None-Match": response.headers["etag"]})
    assert cached.status_code == 304


async def test_post_markdown_respects_visibility_and_conditional_get(client, db_session):
    await _add_post(db_session, slug="visible-post", title="Visible", content="# Title\n\nBody text")
    await _add_post(db_session, slug="hidden-post", title="Hidden", content="secret", published=False)
    await db_session.commit()

    response = await client.get("/api/posts/visible-post/markdown")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.text == "# Title\n\nBody text"
    assert response.headers["link"].endswith('/posts/visible-post>; rel="canonical"')
    assert response.headers["x-robots-tag"] == "noindex"
    not_modified = await client.get(
        "/api/posts/visible-post/markdown",
        headers={"If-None-Match": response.headers["etag"]},
    )
    assert not_modified.status_code == 304
    assert (await client.get("/api/posts/hidden-post/markdown")).status_code == 404
    assert (await client.get("/api/posts/missing/markdown")).status_code == 404


async def test_page_markdown_respects_visibility_and_conditional_get(client, db_session):
    db_session.add(models.Page(slug="privacy", title="Privacy", content="# Privacy\n\nBody text", published=True))
    db_session.add(models.Page(slug="draft-page", title="Draft", content="secret", published=False))
    db_session.add(models.SlugRedirect(kind="page", old_slug="old-privacy", new_slug="privacy"))
    db_session.add(models.SlugRedirect(kind="page", old_slug="old-draft", new_slug="draft-page"))
    await db_session.commit()

    response = await client.get("/api/pages/privacy/markdown")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.text == "# Privacy\n\nBody text"
    assert response.headers["link"].endswith('/pages/privacy>; rel="canonical"')
    assert response.headers["x-robots-tag"] == "noindex"
    not_modified = await client.get(
        "/api/pages/privacy/markdown",
        headers={"If-None-Match": response.headers["etag"]},
    )
    assert not_modified.status_code == 304
    assert (await client.get("/api/pages/draft-page/markdown")).status_code == 404
    assert (await client.get("/api/pages/missing/markdown")).status_code == 404
    renamed = await client.get("/api/pages/old-privacy/markdown")
    assert renamed.status_code == 404
    assert renamed.headers.get("x-redirect-to") == "/pages/privacy"
    draft_renamed = await client.get("/api/pages/old-draft/markdown")
    assert draft_renamed.status_code == 404
    assert "x-redirect-to" not in draft_renamed.headers


async def _mcp(client, payload):
    return await client.post("/mcp", json=payload)


def _sample(name: str, labels: dict[str, str]) -> float:
    from prometheus_client import REGISTRY

    return float(REGISTRY.get_sample_value(name, labels) or 0.0)


async def test_agent_surface_metrics_track_requests_and_tool_outcomes(client, db_session):
    await _add_post(db_session, slug="metrics-post", title="Metrics Post", content="metrics body")
    db_session.add(models.Page(slug="metrics-page", title="Metrics Page", content="metrics page body", published=True))
    await db_session.commit()

    before_llms = _sample("xblog_agent_requests_total", {"surface": "llms_txt", "outcome": "ok"})
    before_llms_duration = _sample("xblog_agent_request_duration_seconds_count", {"surface": "llms_txt"})
    assert (await client.get("/llms.txt")).status_code == 200
    assert _sample("xblog_agent_requests_total", {"surface": "llms_txt", "outcome": "ok"}) == before_llms + 1
    assert _sample("xblog_agent_request_duration_seconds_count", {"surface": "llms_txt"}) == before_llms_duration + 1

    before_md = _sample("xblog_agent_requests_total", {"surface": "post_markdown", "outcome": "ok"})
    before_missing = _sample("xblog_agent_requests_total", {"surface": "post_markdown", "outcome": "not_found"})
    assert (await client.get("/api/posts/metrics-post/markdown")).status_code == 200
    assert (await client.get("/api/posts/missing-post/markdown")).status_code == 404
    assert _sample("xblog_agent_requests_total", {"surface": "post_markdown", "outcome": "ok"}) == before_md + 1
    assert (
        _sample("xblog_agent_requests_total", {"surface": "post_markdown", "outcome": "not_found"})
        == before_missing + 1
    )

    before_page_md = _sample("xblog_agent_requests_total", {"surface": "page_markdown", "outcome": "ok"})
    before_page_missing = _sample("xblog_agent_requests_total", {"surface": "page_markdown", "outcome": "not_found"})
    assert (await client.get("/api/pages/metrics-page/markdown")).status_code == 200
    assert (await client.get("/api/pages/missing-page/markdown")).status_code == 404
    assert _sample("xblog_agent_requests_total", {"surface": "page_markdown", "outcome": "ok"}) == before_page_md + 1
    assert (
        _sample("xblog_agent_requests_total", {"surface": "page_markdown", "outcome": "not_found"})
        == before_page_missing + 1
    )

    before_search = _sample("xblog_agent_mcp_tool_calls_total", {"tool": "search_posts", "outcome": "ok"})
    before_tool_error = _sample("xblog_agent_mcp_tool_calls_total", {"tool": "get_post", "outcome": "tool_error"})
    before_invalid = _sample("xblog_agent_mcp_tool_calls_total", {"tool": "get_post", "outcome": "invalid_arguments"})
    before_unknown = _sample("xblog_agent_mcp_tool_calls_total", {"tool": "unknown", "outcome": "unknown_tool"})
    before_mcp_rpc_error = _sample("xblog_agent_requests_total", {"surface": "mcp", "outcome": "rpc_error"})
    await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "search_posts", "arguments": {"query": "metrics"}},
        },
    )
    await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "get_post", "arguments": {"slug": "missing"}},
        },
    )
    await _mcp(
        client,
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_post", "arguments": {}}},
    )
    await _mcp(
        client,
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
    )
    before_list_pages = _sample("xblog_agent_mcp_tool_calls_total", {"tool": "list_pages", "outcome": "ok"})
    before_get_page = _sample("xblog_agent_mcp_tool_calls_total", {"tool": "get_page", "outcome": "ok"})
    before_site_info = _sample("xblog_agent_mcp_tool_calls_total", {"tool": "get_site_info", "outcome": "ok"})
    await _mcp(
        client,
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "list_pages", "arguments": {}}},
    )
    await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "get_page", "arguments": {"slug": "metrics-page"}},
        },
    )
    await _mcp(
        client,
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "get_site_info", "arguments": {}}},
    )
    assert _sample("xblog_agent_mcp_tool_calls_total", {"tool": "search_posts", "outcome": "ok"}) == before_search + 1
    assert (
        _sample("xblog_agent_mcp_tool_calls_total", {"tool": "get_site_info", "outcome": "ok"}) == before_site_info + 1
    )
    assert _sample("xblog_agent_mcp_tool_calls_total", {"tool": "list_pages", "outcome": "ok"}) == before_list_pages + 1
    assert _sample("xblog_agent_mcp_tool_calls_total", {"tool": "get_page", "outcome": "ok"}) == before_get_page + 1
    assert (
        _sample("xblog_agent_mcp_tool_calls_total", {"tool": "get_post", "outcome": "tool_error"})
        == before_tool_error + 1
    )
    assert (
        _sample("xblog_agent_mcp_tool_calls_total", {"tool": "get_post", "outcome": "invalid_arguments"})
        == before_invalid + 1
    )
    assert (
        _sample("xblog_agent_mcp_tool_calls_total", {"tool": "unknown", "outcome": "unknown_tool"})
        == before_unknown + 1
    )
    assert _sample("xblog_agent_requests_total", {"surface": "mcp", "outcome": "rpc_error"}) == before_mcp_rpc_error + 2


async def test_mcp_initialize_list_and_read_tools(client, db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "site_url", "https://blog.example")
    monkeypatch.setattr(settings, "site_title", "Agent Blog")
    monkeypatch.setattr(settings, "site_description", "Agent notes")
    monkeypatch.setattr(settings, "publication_manifest_enabled", False)
    await _add_post(
        db_session,
        slug="agent-post",
        title="Agent Post",
        content="# Agent Post\n\nHello MCP searchable content",
        language="en",
        excerpt="MCP excerpt",
    )
    await _add_post(db_session, slug="draft-post", title="Draft Post", content="hidden", published=False)
    db_session.add(
        models.Page(
            slug="about-page",
            title="About Page",
            language="en",
            content="# About\n\nMCP page body",
            published=True,
        )
    )
    db_session.add(
        models.Page(
            slug="contact-page",
            title="Contact Page",
            language="zh",
            content="Contact body",
            published=True,
        )
    )
    db_session.add(models.Page(slug="draft-page", title="Draft Page", language="en", content="hidden", published=False))
    series = models.Series(title="Series One", slug="series-one", description="Series description")
    db_session.add(series)
    await db_session.flush()
    await db_session.commit()

    init = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test"}},
        },
    )
    assert init.status_code == 200, init.text
    assert init.headers["mcp-protocol-version"] == "2025-06-18"
    result = init.json()["result"]
    assert result["protocolVersion"] == "2025-06-18"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "x-blog"

    # Notifications acknowledge with 202 and an empty body.
    notified = await _mcp(client, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notified.status_code == 202

    tools = await _mcp(client, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    tool_list = tools.json()["result"]["tools"]
    names = {tool["name"] for tool in tool_list}
    search_tool = next(tool for tool in tool_list if tool["name"] == "search_posts")
    assert "audio transcripts" in search_tool["description"]
    assert names == {
        "search_posts",
        "get_post",
        "get_post_manifest",
        "list_posts",
        "list_series",
        "list_categories",
        "list_tags",
        "list_authors",
        "list_archive",
        "list_pages",
        "get_page",
        "get_site_info",
    }

    search = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "search_posts", "arguments": {"query": "searchable"}},
        },
    )
    search_result = search.json()["result"]
    assert search_result["isError"] is False
    payload = json.loads(search_result["content"][0]["text"])
    assert payload["total"] == 1
    assert payload["items"][0]["slug"] == "agent-post"
    assert payload["items"][0]["url"] == "https://blog.example/posts/agent-post"
    assert all(item["slug"] != "draft-post" for item in payload["items"])

    fetched = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "get_post", "arguments": {"slug": "agent-post"}},
        },
    )
    text = fetched.json()["result"]["content"][0]["text"]
    assert fetched.json()["result"]["isError"] is False
    assert "# Agent Post" in text
    assert "- URL: https://blog.example/posts/agent-post" in text
    assert "Hello MCP searchable content" in text

    hidden = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "get_post", "arguments": {"slug": "draft-post"}},
        },
    )
    assert hidden.json()["result"]["isError"] is True

    series_result = await _mcp(
        client,
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "list_series", "arguments": {}}},
    )
    series_payload = json.loads(series_result.json()["result"]["content"][0]["text"])
    assert series_payload["items"][0]["slug"] == "series-one"
    assert series_payload["items"][0]["post_count"] == 0

    pages_result = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "list_pages", "arguments": {"language": "en"}},
        },
    )
    pages_payload = json.loads(pages_result.json()["result"]["content"][0]["text"])
    assert [item["slug"] for item in pages_payload["items"]] == ["about-page"]
    page_item = pages_payload["items"][0]
    assert page_item["title"] == "About Page"
    assert page_item["language"] == "en"
    assert page_item["url"] == "https://blog.example/pages/about-page"
    assert page_item["updated_at"]
    all_pages = await _mcp(
        client,
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "list_pages", "arguments": {}}},
    )
    all_pages_payload = json.loads(all_pages.json()["result"]["content"][0]["text"])
    assert {item["slug"] for item in all_pages_payload["items"]} == {"about-page", "contact-page"}

    page_result = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": "get_page", "arguments": {"slug": "about-page"}},
        },
    )
    page_result_payload = page_result.json()["result"]
    assert page_result_payload["isError"] is False
    page_text = page_result_payload["content"][0]["text"]
    assert "# About Page" in page_text
    assert "- URL: https://blog.example/pages/about-page" in page_text
    assert "- Language: en" in page_text
    assert "MCP page body" in page_text
    hidden_page = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "get_page", "arguments": {"slug": "draft-page"}},
        },
    )
    assert hidden_page.json()["result"]["isError"] is True

    site_info = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "get_site_info", "arguments": {}},
        },
    )
    site_info_result = site_info.json()["result"]
    assert site_info_result["isError"] is False
    info = json.loads(site_info_result["content"][0]["text"])
    assert info["title"] == "Agent Blog"
    assert info["description"] == "Agent notes"
    assert info["site_url"] == "https://blog.example"
    assert info["languages"] == ["zh", "en"]
    assert info["counts"] == {"published_posts": 1, "published_pages": 2, "series": 1}
    assert info["feeds"] == {
        "rss": "https://blog.example/rss/feed.xml",
        "atom": "https://blog.example/rss/atom.xml",
        "json": "https://blog.example/rss/feed.json",
        "podcast_rss": "https://blog.example/rss/podcast.xml",
        "podcast_json": "https://blog.example/rss/podcast.json",
        "discussion_json": "https://blog.example/rss/comments.json",
        "sitemap": "https://blog.example/sitemap.xml",
    }
    assert info["endpoints"] == {
        "llms_txt": "https://blog.example/llms.txt",
        "mcp": "https://blog.example/mcp",
        "post_markdown": "https://blog.example/posts/{slug}.md",
        "page_markdown": "https://blog.example/pages/{slug}.md",
    }

    manifest_disabled = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {"name": "get_post_manifest", "arguments": {"slug": "agent-post"}},
        },
    )
    assert manifest_disabled.json()["result"]["isError"] is True
    assert "disabled" in manifest_disabled.json()["result"]["content"][0]["text"].lower()


async def test_mcp_get_post_manifest_returns_latest_and_specific_version(client, db_session, monkeypatch):
    import base64

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

    from app.core.config import settings
    from app.services import publication_manifest as manifest_service

    raw_key = Ed25519PrivateKey.generate().private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    monkeypatch.setattr(settings, "publication_manifest_enabled", True)
    monkeypatch.setattr(
        settings, "publication_manifest_private_key", base64.urlsafe_b64encode(raw_key).rstrip(b"=").decode("ascii")
    )
    monkeypatch.setattr(settings, "site_url", "https://blog.example")
    post = await _add_post(db_session, slug="signed-agent", title="Signed Agent", content="# v1 body")
    await _add_post(db_session, slug="draft-agent", title="Draft Agent", published=False)
    first, reused = await manifest_service.issue_manifest(db_session, post.id)
    assert reused is False
    post.content = "# v2 body"
    await db_session.flush()
    second, reused = await manifest_service.issue_manifest(db_session, post.id)
    assert reused is False

    latest = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "get_post_manifest", "arguments": {"slug": "signed-agent"}},
        },
    )
    latest_result = latest.json()["result"]
    assert latest_result["isError"] is False
    latest_payload = json.loads(latest_result["content"][0]["text"])
    assert latest_payload["slug"] == "signed-agent"
    assert latest_payload["manifest"] == second
    assert latest_payload["manifest"]["manifest"]["version"] == 2

    version_one = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "get_post_manifest", "arguments": {"slug": "signed-agent", "version": 1}},
        },
    )
    version_one_payload = json.loads(version_one.json()["result"]["content"][0]["text"])
    assert version_one_payload["manifest"] == first

    missing_version = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "get_post_manifest", "arguments": {"slug": "signed-agent", "version": 99}},
        },
    )
    assert missing_version.json()["result"]["isError"] is True

    draft = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "get_post_manifest", "arguments": {"slug": "draft-agent"}},
        },
    )
    assert draft.json()["result"]["isError"] is True

    bad_version = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "get_post_manifest", "arguments": {"slug": "signed-agent", "version": 0}},
        },
    )
    assert bad_version.json()["error"]["code"] == -32602


async def test_mcp_list_posts_respects_visibility_language_and_pagination(client, db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "site_url", "https://blog.example")
    await _add_post(
        db_session,
        slug="older-zh",
        title="Older ZH",
        language="zh",
        publish_at=datetime(2024, 1, 1, tzinfo=UTC).replace(tzinfo=None),
    )
    await _add_post(
        db_session,
        slug="newer-zh",
        title="Newer ZH",
        language="zh",
        publish_at=datetime(2024, 6, 1, tzinfo=UTC).replace(tzinfo=None),
    )
    await _add_post(db_session, slug="only-en", title="Only EN", language="en")
    await _add_post(db_session, slug="draft-post", title="Draft", published=False)
    await _add_post(
        db_session,
        slug="future-post",
        title="Future",
        published=True,
        publish_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1),
    )
    await db_session.commit()

    first_page = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 20,
            "method": "tools/call",
            "params": {"name": "list_posts", "arguments": {"language": "zh", "limit": 1}},
        },
    )
    payload = json.loads(first_page.json()["result"]["content"][0]["text"])
    assert payload["offset"] == 0
    assert payload["limit"] == 1
    assert payload["total"] == 2
    assert [item["slug"] for item in payload["items"]] == ["newer-zh"]
    assert payload["items"][0]["url"] == "https://blog.example/posts/newer-zh"
    assert all(item["slug"] not in {"draft-post", "future-post"} for item in payload["items"])

    second_page = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 21,
            "method": "tools/call",
            "params": {"name": "list_posts", "arguments": {"language": "zh", "limit": 1, "offset": 1}},
        },
    )
    second_payload = json.loads(second_page.json()["result"]["content"][0]["text"])
    assert [item["slug"] for item in second_payload["items"]] == ["older-zh"]

    english = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 22,
            "method": "tools/call",
            "params": {"name": "list_posts", "arguments": {"language": "en"}},
        },
    )
    english_payload = json.loads(english.json()["result"]["content"][0]["text"])
    assert [item["slug"] for item in english_payload["items"]] == ["only-en"]

    for bad_args in (
        {"limit": 0},
        {"limit": 21},
        {"offset": -1},
        {"offset": 1001},
        {"language": "fr"},
        {"extra": True},
    ):
        bad = await _mcp(
            client,
            {
                "jsonrpc": "2.0",
                "id": 23,
                "method": "tools/call",
                "params": {"name": "list_posts", "arguments": bad_args},
            },
        )
        assert bad.json()["error"]["code"] == -32602, bad_args


async def test_mcp_taxonomy_discovery_and_post_filters(client, db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "site_url", "https://blog.example")
    ai = models.Category(name="AI")
    notes = models.Category(name="Notes")
    python = models.Tag(name="Python")
    rust = models.Tag(name="Rust")
    series = models.Series(title="Series One", slug="series-one", description="Series")
    db_session.add_all([ai, notes, python, rust, series])
    await db_session.flush()

    db_session.add_all(
        [
            models.Post(
                title="AI Python",
                slug="ai-python",
                language="zh",
                content="# Hello\n\nAI Python body.",
                published=True,
                publish_at=datetime(2024, 6, 1, tzinfo=UTC).replace(tzinfo=None),
                category_id=ai.id,
                series_id=series.id,
                tags=[python],
            ),
            models.Post(
                title="Notes Rust",
                slug="notes-rust",
                language="en",
                content="# Hello\n\nNotes Rust body.",
                published=True,
                publish_at=datetime(2024, 5, 1, tzinfo=UTC).replace(tzinfo=None),
                category_id=notes.id,
                tags=[rust],
            ),
            models.Post(
                title="AI Draft",
                slug="ai-draft",
                language="zh",
                content="draft",
                published=False,
                category_id=ai.id,
                series_id=series.id,
                tags=[python],
            ),
        ]
    )
    await db_session.commit()

    async def call_tool(name: str, arguments: dict, expected_id: int = 100):
        response = await _mcp(
            client,
            {
                "jsonrpc": "2.0",
                "id": expected_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        assert result["isError"] is False, result
        return json.loads(result["content"][0]["text"])

    categories = await call_tool("list_categories", {})
    assert categories["items"] == [
        {"name": "AI", "post_count": 1},
        {"name": "Notes", "post_count": 1},
    ]
    zh_categories = await call_tool("list_categories", {"language": "zh"})
    assert zh_categories["items"] == [
        {"name": "AI", "post_count": 1},
        {"name": "Notes", "post_count": 0},
    ]
    en_categories = await call_tool("list_categories", {"language": "en"})
    assert en_categories["items"] == [
        {"name": "AI", "post_count": 0},
        {"name": "Notes", "post_count": 1},
    ]

    tags = await call_tool("list_tags", {})
    assert tags["items"] == [
        {"name": "Python", "post_count": 1},
        {"name": "Rust", "post_count": 1},
    ]
    zh_tags = await call_tool("list_tags", {"language": "zh"})
    assert zh_tags["items"] == [
        {"name": "Python", "post_count": 1},
        {"name": "Rust", "post_count": 0},
    ]

    by_category = await call_tool("list_posts", {"category": "AI"})
    assert by_category["total"] == 1
    assert [item["slug"] for item in by_category["items"]] == ["ai-python"]
    by_tag = await call_tool("list_posts", {"tag": "Rust"})
    assert by_tag["total"] == 1
    assert [item["slug"] for item in by_tag["items"]] == ["notes-rust"]
    by_series = await call_tool("list_posts", {"series": "series-one"})
    assert by_series["total"] == 1
    assert [item["slug"] for item in by_series["items"]] == ["ai-python"]
    combined = await call_tool(
        "list_posts",
        {"category": " AI ", "tag": "Python", "series": "series-one", "language": "zh"},
    )
    assert combined["total"] == 1
    assert [item["slug"] for item in combined["items"]] == ["ai-python"]

    for missing in (
        {"category": "Missing"},
        {"tag": "Missing"},
        {"series": "missing-series"},
    ):
        empty = await call_tool("list_posts", missing)
        assert empty["total"] == 0
        assert empty["items"] == []

    for name, arguments in (
        ("list_categories", {"language": "fr"}),
        ("list_tags", {"extra": True}),
        ("list_posts", {"category": "   "}),
        ("list_posts", {"tag": "unknown", "limit": 0}),
    ):
        bad = await _mcp(
            client,
            {
                "jsonrpc": "2.0",
                "id": 200,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        assert bad.json()["error"]["code"] == -32602, (name, arguments)


async def test_mcp_authors_discovery_and_post_filter(client, db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "site_url", "https://blog.example")
    writer = auth.User(
        username="writer-one",
        password=auth.get_password_hash("writerpass123"),
        role=auth.ROLE_EDITOR,
        is_superuser=False,
        display_name="Writer One",
        bio="Writes about systems.",
        avatar_url="/static/avatars/writer-one.png",
    )
    plain = auth.User(
        username="plain-admin",
        password=auth.get_password_hash("plainpass123"),
        role=auth.ROLE_EDITOR,
        is_superuser=False,
        display_name=None,
    )
    db_session.add_all([writer, plain])
    await db_session.flush()
    await _add_post(
        db_session,
        slug="authored-visible",
        title="Authored Visible",
        publish_at=datetime(2024, 6, 1, tzinfo=UTC).replace(tzinfo=None),
        author_id=writer.id,
    )
    await _add_post(
        db_session,
        slug="authored-future",
        title="Authored Future",
        publish_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1),
        author_id=writer.id,
    )
    await _add_post(
        db_session,
        slug="authored-draft",
        title="Authored Draft",
        published=False,
        author_id=writer.id,
    )
    await _add_post(
        db_session,
        slug="plain-visible",
        title="Plain Visible",
        author_id=plain.id,
    )
    await db_session.commit()

    async def call_tool(name: str, arguments: dict):
        response = await _mcp(
            client,
            {
                "jsonrpc": "2.0",
                "id": 300,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        assert result["isError"] is False, result
        return json.loads(result["content"][0]["text"])

    authors = await call_tool("list_authors", {})
    assert authors["items"] == [
        {
            "id": writer.id,
            "display_name": "Writer One",
            "post_count": 1,
            "bio": "Writes about systems.",
            "avatar_url": "/static/avatars/writer-one.png",
            "url": f"https://blog.example/authors/{writer.id}",
        }
    ]

    filtered = await call_tool("list_posts", {"author_id": writer.id})
    assert filtered["total"] == 1
    assert [item["slug"] for item in filtered["items"]] == ["authored-visible"]
    assert filtered["items"][0]["author"] == {
        "id": writer.id,
        "display_name": "Writer One",
        "url": f"https://blog.example/authors/{writer.id}",
    }

    plain_posts = await call_tool("list_posts", {"author_id": plain.id})
    assert plain_posts["total"] == 0
    assert plain_posts["items"] == []
    missing_author = await call_tool("list_posts", {"author_id": 999999})
    assert missing_author["total"] == 0

    fetched = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 303,
            "method": "tools/call",
            "params": {"name": "get_post", "arguments": {"slug": "authored-visible"}},
        },
    )
    fetched_result = fetched.json()["result"]
    assert fetched_result["isError"] is False
    assert "- Author: Writer One" in fetched_result["content"][0]["text"]

    plain_post = await call_tool("list_posts", {"tag": "missing", "author_id": writer.id})
    assert plain_post["total"] == 0

    for bad_args in ({"author_id": 0}, {"author_id": -1}, {"author_id": "abc"}):
        bad = await _mcp(
            client,
            {
                "jsonrpc": "2.0",
                "id": 301,
                "method": "tools/call",
                "params": {"name": "list_posts", "arguments": bad_args},
            },
        )
        assert bad.json()["error"]["code"] == -32602, bad_args

    bad_authors = await _mcp(
        client,
        {
            "jsonrpc": "2.0",
            "id": 302,
            "method": "tools/call",
            "params": {"name": "list_authors", "arguments": {"extra": True}},
        },
    )
    assert bad_authors.json()["error"]["code"] == -32602


async def test_mcp_archive_buckets_respect_language_and_visibility(client, db_session):
    await _add_post(
        db_session,
        slug="archive-zh-june-a",
        title="Archive ZH June A",
        language="zh",
        publish_at=datetime(2024, 6, 1, tzinfo=UTC).replace(tzinfo=None),
    )
    await _add_post(
        db_session,
        slug="archive-zh-june-b",
        title="Archive ZH June B",
        language="zh",
        publish_at=datetime(2024, 6, 15, tzinfo=UTC).replace(tzinfo=None),
    )
    await _add_post(
        db_session,
        slug="archive-en-may",
        title="Archive EN May",
        language="en",
        publish_at=datetime(2024, 5, 1, tzinfo=UTC).replace(tzinfo=None),
    )
    await _add_post(
        db_session,
        slug="archive-zh-draft",
        title="Archive ZH Draft",
        language="zh",
        published=False,
        publish_at=datetime(2024, 6, 1, tzinfo=UTC).replace(tzinfo=None),
    )
    await _add_post(
        db_session,
        slug="archive-zh-future",
        title="Archive ZH Future",
        language="zh",
        publish_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=5),
    )
    await db_session.commit()

    async def call_archive(arguments: dict):
        response = await _mcp(
            client,
            {
                "jsonrpc": "2.0",
                "id": 400,
                "method": "tools/call",
                "params": {"name": "list_archive", "arguments": arguments},
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        assert result["isError"] is False, result
        return json.loads(result["content"][0]["text"])

    all_buckets = await call_archive({})
    assert all_buckets["items"] == [
        {"year": 2024, "month": 6, "count": 2},
        {"year": 2024, "month": 5, "count": 1},
    ]
    zh_buckets = await call_archive({"language": "zh"})
    assert zh_buckets["items"] == [{"year": 2024, "month": 6, "count": 2}]
    en_buckets = await call_archive({"language": "en"})
    assert en_buckets["items"] == [{"year": 2024, "month": 5, "count": 1}]

    for arguments in ({"language": "fr"}, {"extra": True}):
        bad = await _mcp(
            client,
            {
                "jsonrpc": "2.0",
                "id": 401,
                "method": "tools/call",
                "params": {"name": "list_archive", "arguments": arguments},
            },
        )
        assert bad.json()["error"]["code"] == -32602, arguments


async def test_mcp_protocol_errors_and_methods(client):
    bad_json = await client.post("/mcp", content="{not json", headers={"content-type": "application/json"})
    assert bad_json.status_code == 400
    assert bad_json.json()["error"]["code"] == -32700

    unknown_method = await _mcp(client, {"jsonrpc": "2.0", "id": 1, "method": "nope"})
    assert unknown_method.json()["error"]["code"] == -32601

    unknown_tool = await _mcp(
        client,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "delete_everything"}},
    )
    assert unknown_tool.json()["error"]["code"] == -32602

    missing_arg = await _mcp(
        client,
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_post", "arguments": {}}},
    )
    assert missing_arg.json()["error"]["code"] == -32602

    assert (await client.get("/mcp")).status_code == 405
    assert (await client.delete("/mcp")).status_code == 405

    batch = await _mcp(
        client,
        [
            {"jsonrpc": "2.0", "id": 7, "method": "ping"},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ],
    )
    assert batch.status_code == 200
    assert batch.json() == [{"jsonrpc": "2.0", "id": 7, "result": {}}]
