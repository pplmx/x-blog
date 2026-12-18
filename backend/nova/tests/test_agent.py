"""Public agent surfaces: llms.txt, markdown posts, and read-only MCP."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from app import models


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
) -> models.Post:
    post = models.Post(
        title=title,
        slug=slug,
        language=language,
        content=content,
        excerpt=excerpt,
        published=published,
        publish_at=publish_at,
    )
    db_session.add(post)
    await db_session.flush()
    return post


async def test_llms_txt_lists_only_public_posts_with_markdown_and_mcp(client, db_session, monkeypatch):
    from app.config import settings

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
    assert "https://blog.example/mcp" in body
    assert "https://blog.example/posts/{slug}.md" in body
    assert "https://blog.example/api/posts/{slug}/markdown" in body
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


async def _mcp(client, payload):
    return await client.post("/mcp", json=payload)


async def test_mcp_initialize_list_and_read_tools(client, db_session, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "site_url", "https://blog.example")
    await _add_post(
        db_session,
        slug="agent-post",
        title="Agent Post",
        content="# Agent Post\n\nHello MCP searchable content",
        language="en",
        excerpt="MCP excerpt",
    )
    await _add_post(db_session, slug="draft-post", title="Draft Post", content="hidden", published=False)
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
    names = {tool["name"] for tool in tools.json()["result"]["tools"]}
    assert names == {"search_posts", "get_post", "list_series"}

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
