import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app import models
from app.services import post_lifecycle
from tests.support import create_admin_post as _create_post


async def _bulk(client, auth_headers, ids: list[int], status: str):
    return await client.post(
        "/api/admin/posts/bulk/status",
        json={"ids": ids, "status": status},
        headers={**auth_headers, "Content-Type": "application/json"},
    )


async def _detail(client, auth_headers, post_id: int) -> dict:
    response = await client.get(f"/api/admin/posts/{post_id}", headers=auth_headers)
    assert response.status_code == 200, response.json()
    return response.json()


async def _noop_notify(*_args, **_kwargs):
    return None


async def test_bulk_publish_is_immediate_and_preserves_content_taxonomy(client, auth_headers, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(post_lifecycle, "clear_posts_list_cache", lambda: calls.append("posts"))
    monkeypatch.setattr(post_lifecycle, "clear_categories_cache", lambda: calls.append("categories"))
    monkeypatch.setattr(post_lifecycle, "clear_tags_cache", lambda: calls.append("tags"))
    monkeypatch.setattr(post_lifecycle, "announce_published_posts", _noop_notify)

    category = await client.post("/api/categories", json={"name": "AI"}, headers=auth_headers)
    draft_id = await _create_post(
        client,
        auth_headers,
        slug="bulk-draft",
        content="keep this body",
        category_id=category.json()["id"],
        tags=["Python"],
    )
    published_id = await _create_post(client, auth_headers, slug="bulk-published", published=True)
    future = (datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1)).isoformat()
    scheduled_id = await _create_post(
        client,
        auth_headers,
        slug="bulk-scheduled",
        published=True,
        publish_at=future,
    )
    calls.clear()

    response = await _bulk(client, auth_headers, [draft_id, published_id, scheduled_id], "published")
    assert response.status_code == 200, response.json()
    assert response.json() == {"updated": 3, "published": 3, "drafted": 0}
    assert calls == ["posts", "categories", "tags"]

    draft = await _detail(client, auth_headers, draft_id)
    assert draft["published"] is True
    assert draft["publish_at"] is not None
    assert datetime.fromisoformat(draft["publish_at"]).timestamp() <= datetime.now(UTC).timestamp()
    assert draft["content"] == "keep this body"
    assert draft["category_id"] == category.json()["id"]
    assert len(draft["tag_ids"]) == 1

    scheduled = await _detail(client, auth_headers, scheduled_id)
    assert scheduled["published"] is True
    assert scheduled["publish_at"] != future
    assert datetime.fromisoformat(scheduled["publish_at"]).timestamp() <= datetime.now(UTC).timestamp()


async def test_bulk_publish_captures_revisions(client, auth_headers):
    draft_id = await _create_post(client, auth_headers, slug="bulk-rev-draft", published=False)
    before = (await client.get(f"/api/admin/posts/{draft_id}/revisions", headers=auth_headers)).json()
    response = await _bulk(client, auth_headers, [draft_id], "published")
    assert response.status_code == 200, response.text
    after = (await client.get(f"/api/admin/posts/{draft_id}/revisions", headers=auth_headers)).json()
    assert len(after) == len(before) + 1
    assert after[0]["published"] is True


async def test_bulk_publish_delivers_inbox_notification_to_tag_follower(client, auth_headers, db_session):
    registration = await client.post(
        "/api/reader/register",
        json={
            "email": f"bulk-fanout-{uuid.uuid4().hex}@example.com",
            "password": "readerpass123",
            "display_name": "BulkFollower",
        },
    )
    assert registration.status_code == 201, registration.text
    reader_id = registration.json()["reader"]["id"]
    reader_headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}

    tag = await client.post("/api/tags", json={"name": "Preload"}, headers=auth_headers)
    follow = await client.put(
        f"/api/reader/me/tags/{tag.json()['id']}/follow",
        headers=reader_headers,
    )
    assert follow.status_code in (200, 201), follow.text
    db_session.add(models.ReaderNotificationPref(reader_id=reader_id))
    await db_session.commit()

    post_id = await _create_post(client, auth_headers, slug="bulk-notify-real", tags=["Preload"])
    response = await _bulk(client, auth_headers, [post_id], "published")
    assert response.status_code == 200, response.json()

    rows = (
        (
            await db_session.execute(
                select(models.ReaderNotification).where(models.ReaderNotification.reader_id == reader_id)
            )
        )
        .scalars()
        .all()
    )
    assert [(row.kind, row.url) for row in rows] == [("new_post", "/posts/bulk-notify-real")]


async def test_bulk_draft_preserves_content_and_taxonomy(client, auth_headers, monkeypatch):
    monkeypatch.setattr(post_lifecycle, "clear_posts_list_cache", lambda: None)
    category = await client.post("/api/categories", json={"name": "Design"}, headers=auth_headers)
    post_id = await _create_post(
        client,
        auth_headers,
        slug="bulk-to-draft",
        published=True,
        content="body stays",
        category_id=category.json()["id"],
        tags=["CSS"],
    )

    response = await _bulk(client, auth_headers, [post_id], "draft")
    assert response.status_code == 200
    assert response.json() == {"updated": 1, "published": 0, "drafted": 1}

    post = await _detail(client, auth_headers, post_id)
    assert post["published"] is False
    assert post["content"] == "body stays"
    assert post["category_id"] == category.json()["id"]
    assert len(post["tag_ids"]) == 1


async def test_bulk_status_missing_ids_abort_without_partial_changes(client, auth_headers, monkeypatch):
    cache_calls: list[bool] = []
    monkeypatch.setattr(post_lifecycle, "clear_posts_list_cache", lambda: cache_calls.append(True))
    post_id = await _create_post(client, auth_headers, slug="bulk-missing")
    cache_calls.clear()

    response = await _bulk(client, auth_headers, [post_id, 999999], "published")
    assert response.status_code == 422
    assert "999999" in response.json()["error"]["message"]
    assert cache_calls == []

    unchanged = await _detail(client, auth_headers, post_id)
    assert unchanged["published"] is False


async def test_bulk_status_rejects_empty_over_limit_and_requires_auth(client, auth_headers):
    assert (await _bulk(client, auth_headers, [], "published")).status_code == 422
    assert (await _bulk(client, auth_headers, list(range(1, 102)), "published")).status_code == 422
    assert (await _bulk(client, auth_headers, [1], "scheduled")).status_code == 422
    assert (await _bulk(client, auth_headers, [10**30], "published")).status_code == 422
    assert (
        await client.post(
            "/api/admin/posts/bulk/status",
            json={"ids": [1], "status": "published"},
        )
    ).status_code == 401
