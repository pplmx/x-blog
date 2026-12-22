"""Reader participated-discussions endpoint tests."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from app import models

DISCUSSIONS = "/api/reader/me/discussions"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


async def _register(client, email, display_name="Reader"):
    resp = await client.post(
        "/api/reader/register",
        json={"email": email, "password": "readerpass123", "display_name": display_name},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _create_post(client, auth_headers, title, slug, published=True):
    resp = await client.post(
        "/api/posts",
        json={"title": title, "slug": slug, "content": "body", "published": published},
        headers=auth_headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _comment(client, post_id, token, content):
    resp = await client.post(
        f"/api/comments/post/{post_id}",
        json={"nickname": "x", "email": "", "content": content},
        headers=_auth(token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _approve(client, auth_headers, comment_id):
    resp = await client.patch(
        f"/api/comments/{comment_id}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text


async def test_discussions_require_auth(client):
    assert (await client.get(DISCUSSIONS)).status_code == 401


async def test_lists_only_public_threads_the_reader_participated_in(client, auth_headers, db_session):
    a = await _register(client, "disc-a@example.com", "Alice")
    b = await _register(client, "disc-b@example.com", "Bob")
    p1 = await _create_post(client, auth_headers, "Thread one", "disc-thread-one")
    p2 = await _create_post(client, auth_headers, "Thread two", "disc-thread-two")
    p3 = await _create_post(client, auth_headers, "Thread three", "disc-thread-three")

    mine = await _comment(client, p1["id"], a["access_token"], "my take")
    other = await _comment(client, p1["id"], b["access_token"], "other approved")
    await _approve(client, auth_headers, other["id"])
    await _approve(client, auth_headers, mine["id"])
    await _comment(client, p2["id"], b["access_token"], "bob only")
    p3_comment = await _comment(client, p3["id"], a["access_token"], "hidden later")

    # Subscribe to p1 so the management entry knows it is followed.
    subscribed = await client.put(f"/api/posts/{p1['id']}/subscription", headers=_auth(a["access_token"]))
    assert subscribed.status_code == 201, subscribed.text

    body = (await client.get(DISCUSSIONS, headers=_auth(a["access_token"]))).json()
    assert body["total"] == 2
    assert {item["post"]["slug"] for item in body["items"]} == {p1["slug"], p3["slug"]}
    one = next(item for item in body["items"] if item["post"]["id"] == p1["id"])
    assert one["my_comment_count"] == 1
    assert one["approved_comment_count"] == 2
    assert one["last_activity_at"] is not None
    assert one["subscribed"] is True
    two = next(item for item in body["items"] if item["post"]["id"] == p3["id"])
    assert two["subscribed"] is False

    # Unsubscribing flips the management signal off.
    await client.delete(f"/api/posts/{p1['id']}/subscription", headers=_auth(a["access_token"]))
    body = (await client.get(DISCUSSIONS, headers=_auth(a["access_token"]))).json()
    one = next(item for item in body["items"] if item["post"]["id"] == p1["id"])
    assert one["subscribed"] is False

    # Deleting the own comment removes the thread; unpublished posts disappear.
    await client.delete(f"/api/reader/me/comments/{p3_comment['id']}", headers=_auth(a["access_token"]))
    post3 = await db_session.get(models.Post, p3["id"])
    post3.published = False
    await db_session.commit()
    body = (await client.get(DISCUSSIONS, headers=_auth(a["access_token"]))).json()
    assert [item["post"]["id"] for item in body["items"]] == [p1["id"]]


async def test_pagination_orders_by_latest_participation(client, auth_headers, db_session):
    a = await _register(client, "disc-page@example.com")
    p1 = await _create_post(client, auth_headers, "Page one", "disc-page-one")
    p2 = await _create_post(client, auth_headers, "Page two", "disc-page-two")
    older = await _comment(client, p1["id"], a["access_token"], "older")
    newer = await _comment(client, p2["id"], a["access_token"], "newer")
    now = datetime.now(UTC).replace(tzinfo=None)
    await db_session.execute(
        update(models.Comment).where(models.Comment.id == older["id"]).values(created_at=now - timedelta(hours=2))
    )
    await db_session.execute(
        update(models.Comment).where(models.Comment.id == newer["id"]).values(created_at=now - timedelta(hours=1))
    )
    await db_session.commit()

    page1 = (await client.get(f"{DISCUSSIONS}?limit=1&page=1", headers=_auth(a["access_token"]))).json()
    page2 = (await client.get(f"{DISCUSSIONS}?limit=1&page=2", headers=_auth(a["access_token"]))).json()
    assert page1["total"] == 2
    assert page1["total_pages"] == 2
    assert [item["post"]["id"] for item in page1["items"]] == [p2["id"]]
    assert [item["post"]["id"] for item in page2["items"]] == [p1["id"]]
