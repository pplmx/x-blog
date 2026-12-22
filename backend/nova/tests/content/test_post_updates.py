"""Public post update summaries and updated-date feed contracts."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest

from app.core.config import settings


@pytest.fixture
def post_updates_enabled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "post_updates_enabled", True)


def _slug(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


async def _create_post(
    client,
    auth_headers,
    *,
    slug: str | None = None,
    title: str = "Initial title",
    content: str = "line 1\nline 2\n",
    **extra,
):
    payload = {
        "title": title,
        "slug": slug or _slug("updates"),
        "content": content,
        "excerpt": "Initial excerpt",
        "published": True,
        "publish_at": "2026-01-02T03:04:05Z",
        **extra,
    }
    response = await client.post("/api/posts", json=payload, headers=auth_headers)
    assert response.status_code == 201, response.text
    return response.json()


async def _update_post(client, auth_headers, post_id: int, **fields):
    response = await client.put(f"/api/admin/posts/{post_id}", json=fields, headers=auth_headers)
    assert response.status_code == 200, response.text
    return response.json()


async def test_updates_endpoint_is_disabled_by_default(client, auth_headers):
    slug = _slug("updates-disabled")
    await _create_post(client, auth_headers, slug=slug)

    response = await client.get(f"/api/posts/{slug}/updates")
    assert response.status_code == 404
    assert response.json()["error"]["message"] == "Post updates are disabled"

    # Existing public post detail output is unchanged while the flag is off.
    detail = await client.get(f"/api/posts/{slug}")
    assert detail.status_code == 200
    assert "entries" not in detail.json()


@pytest.mark.usefixtures("post_updates_enabled")
async def test_updates_empty_for_initial_publication_and_404_for_hidden(client, auth_headers):
    slug = _slug("updates-initial")
    await _create_post(client, auth_headers, slug=slug)

    response = await client.get(f"/api/posts/{slug}/updates")
    assert response.status_code == 200
    data = response.json()
    assert data["slug"] == slug
    assert data["updated_at"]
    assert data["entries"] == []

    draft_slug = _slug("updates-draft-only")
    draft = await client.post(
        "/api/posts",
        json={
            "title": "Draft only",
            "slug": draft_slug,
            "content": "not public",
            "published": False,
        },
        headers=auth_headers,
    )
    assert draft.status_code == 201, draft.text
    assert (await client.get(f"/api/posts/{draft_slug}/updates")).status_code == 404
    assert (await client.get("/api/posts/unpublished-updates/updates")).status_code == 404


@pytest.mark.usefixtures("post_updates_enabled")
async def test_update_summary_lists_changed_fields_and_content_delta_without_content(client, auth_headers):
    category = await client.post(
        "/api/categories",
        json={"name": "Update Category", "slug": _slug("updates-category")},
        headers=auth_headers,
    )
    assert category.status_code == 201, category.text
    series = await client.post(
        "/api/series",
        json={"title": "Update Series", "slug": _slug("updates-series")},
        headers=auth_headers,
    )
    assert series.status_code == 201, series.text

    slug = _slug("updates-summary")
    post = await _create_post(client, auth_headers, slug=slug, content="line 1\nline 2\nkeep\n")
    await _update_post(
        client,
        auth_headers,
        post["id"],
        title="Secret new title",
        content="line 1\nchanged\nkeep\nextra\n",
        excerpt="New excerpt",
        cover_image="https://example.com/cover.png",
        category_id=category.json()["id"],
        series_id=series.json()["id"],
        series_order=2,
        pinned=True,
    )

    response = await client.get(f"/api/posts/{slug}/updates")
    assert response.status_code == 200
    data = response.json()
    assert data["slug"] == slug
    assert len(data["entries"]) == 1
    entry = data["entries"][0]
    assert set(entry) == {
        "updated_at",
        "changed_fields",
        "content_added_lines",
        "content_removed_lines",
    }
    assert entry["changed_fields"] == [
        "title",
        "content",
        "excerpt",
        "cover_image",
        "category",
        "series",
        "pinned",
    ]
    assert entry["content_added_lines"] == 2
    assert entry["content_removed_lines"] == 1
    # Only the diff signals are public, never old/new content or metadata.
    assert "Secret new title" not in response.text
    assert "New excerpt" not in response.text
    assert "extra" not in response.text


@pytest.mark.usefixtures("post_updates_enabled")
async def test_draft_revisions_are_never_exposed_or_used_as_baseline(client, auth_headers):
    slug = _slug("updates-draft-skip")
    post = await _create_post(client, auth_headers, slug=slug, title="Public v1", content="public v1\n")
    await _update_post(client, auth_headers, post["id"], content="public v2\n")
    await _update_post(client, auth_headers, post["id"], published=False)
    await _update_post(
        client,
        auth_headers,
        post["id"],
        title="Secret draft title",
        content="secret 1\nsecret 2\nsecret 3\n",
    )
    await _update_post(
        client,
        auth_headers,
        post["id"],
        published=True,
        title="Public v3",
        content="public v2\nmore\n",
    )

    response = await client.get(f"/api/posts/{slug}/updates")
    assert response.status_code == 200
    data = response.json()
    assert len(data["entries"]) == 2
    newest = data["entries"][0]
    # Compared against the last published snapshot, not the draft in between.
    assert newest["changed_fields"] == ["title", "content"]
    assert newest["content_added_lines"] == 1
    assert newest["content_removed_lines"] == 0
    assert "Secret draft" not in response.text
    assert "secret 1" not in response.text


@pytest.mark.usefixtures("post_updates_enabled")
async def test_scheduled_prepublication_revisions_are_excluded(client, auth_headers):
    slug = _slug("updates-scheduled")
    post = await _create_post(
        client,
        auth_headers,
        slug=slug,
        publish_at="2999-01-01T00:00:00Z",
    )
    await _update_post(client, auth_headers, post["id"], content="scheduled edit\n")
    assert (await client.get(f"/api/posts/{slug}/updates")).status_code == 404

    await _update_post(client, auth_headers, post["id"], publish_at="2020-01-01T00:00:00Z")
    response = await client.get(f"/api/posts/{slug}/updates")
    assert response.status_code == 200
    assert response.json()["entries"] == []


@pytest.mark.usefixtures("post_updates_enabled")
async def test_old_slug_points_to_new_version_and_slug_change_is_summarized(client, auth_headers):
    old_slug = _slug("updates-old")
    new_slug = _slug("updates-new")
    post = await _create_post(client, auth_headers, slug=old_slug, title="Old title")
    await _update_post(client, auth_headers, post["id"], slug=new_slug, title="New title")

    old_response = await client.get(f"/api/posts/{old_slug}/updates")
    assert old_response.status_code == 404
    assert old_response.headers["x-redirect-to"] == f"/posts/{new_slug}"

    response = await client.get(f"/api/posts/{new_slug}/updates")
    assert response.status_code == 200
    assert response.json()["slug"] == new_slug
    assert response.json()["entries"][0]["changed_fields"] == ["title", "slug"]


@pytest.mark.usefixtures("post_updates_enabled")
async def test_restore_difference_is_summarized_from_live_post(client, auth_headers):
    slug = _slug("updates-restore")
    post = await _create_post(client, auth_headers, slug=slug, content="v1\n")
    await _update_post(client, auth_headers, post["id"], content="v2\n")
    revisions = await client.get(f"/api/admin/posts/{post['id']}/revisions", headers=auth_headers)
    assert revisions.status_code == 200, revisions.text
    original_id = revisions.json()[-1]["id"]

    restored = await client.post(
        f"/api/admin/posts/{post['id']}/revisions/{original_id}/restore",
        headers=auth_headers,
    )
    assert restored.status_code == 200, restored.text

    response = await client.get(f"/api/posts/{slug}/updates")
    assert response.status_code == 200
    entry = response.json()["entries"][0]
    assert entry["changed_fields"] == ["content"]
    assert entry["content_added_lines"] == 1
    assert entry["content_removed_lines"] == 1


@pytest.mark.usefixtures("post_updates_enabled")
async def test_update_summary_is_bounded_to_five_entries(client, auth_headers):
    slug = _slug("updates-limit")
    post = await _create_post(client, auth_headers, slug=slug, content="line 0\n")
    for index in range(1, 8):
        await _update_post(client, auth_headers, post["id"], content=f"line {index}\n")

    response = await client.get(f"/api/posts/{slug}/updates")
    assert response.status_code == 200
    entries = response.json()["entries"]
    assert len(entries) == 5
    assert all(entry["changed_fields"] == ["content"] for entry in entries)
    assert entries[0]["content_added_lines"] == 1
    assert entries[0]["content_removed_lines"] == 1


async def test_feed_updated_dates_track_public_post_updates(client, auth_headers):
    slug = _slug("updates-feed")
    post = await _create_post(client, auth_headers, slug=slug, title="Feed before", content="before\n")
    for path in ("/rss/feed.xml", "/rss/atom.xml", "/rss/feed.json"):
        assert (await client.get(path)).status_code == 200

    await _update_post(client, auth_headers, post["id"], title="Feed after", content="after\n")
    detail = (await client.get(f"/api/posts/{slug}")).json()
    parsed = datetime.fromisoformat(detail["updated_at"].replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    expected_updated = parsed.strftime("%Y-%m-%dT%H:%M:%SZ")

    json_feed = json.loads((await client.get("/rss/feed.json")).text)
    item = next(entry for entry in json_feed["items"] if entry["id"].endswith(f"/posts/{slug}"))
    assert item["title"] == "Feed after"
    assert item["date_published"] == "2026-01-02T03:04:05Z"
    assert item["date_modified"] == expected_updated

    atom = (await client.get("/rss/atom.xml")).text
    assert f"<updated>{expected_updated}</updated>" in atom
    assert "Feed after" in atom

    rss = (await client.get("/rss/feed.xml")).text
    assert "Feed after" in rss
    # RSS pubDate remains the original publish date rather than the edit date.
    assert "<pubDate>Fri, 02 Jan 2026 03:04:05 GMT</pubDate>" in rss
