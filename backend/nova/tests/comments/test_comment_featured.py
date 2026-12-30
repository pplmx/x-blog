"""Moderator-featured comment behavior and public ordering tests."""

import pytest

from app import models

FEATURE = "/api/admin/comments/{}/feature"


@pytest.fixture
async def post(db_session):
    row = models.Post(title="Featured Post", slug="featured-post", content="Content", published=True)
    db_session.add(row)
    await db_session.commit()
    await db_session.refresh(row)
    return {"id": row.id}


async def _create_comment(client, post_id, nickname="Commenter", content="Comment body"):
    return await client.post(
        f"/api/comments/post/{post_id}",
        json={"nickname": nickname, "email": f"{nickname.lower()}@example.com", "content": content},
    )


async def _approve(client, comment_id, auth_headers, approved=True):
    return await client.patch(
        f"/api/comments/{comment_id}/approve",
        json={"approved": approved},
        headers=auth_headers,
    )


class TestCommentFeatured:
    async def test_feature_requires_auth_and_approved_comment(self, client, post, auth_headers):
        created = await _create_comment(client, post["id"])
        assert created.status_code == 201
        comment_id = created.json()["id"]

        unauth = await client.patch(FEATURE.format(comment_id), json={"featured": True})
        assert unauth.status_code == 401

        pending = await client.patch(FEATURE.format(comment_id), json={"featured": True}, headers=auth_headers)
        assert pending.status_code == 409

        missing = await client.patch(FEATURE.format(99999), json={"featured": True}, headers=auth_headers)
        assert missing.status_code == 404

    async def test_featured_comment_leads_public_list_and_exposes_flag(self, client, post, auth_headers):
        first = await _create_comment(client, post["id"], nickname="First", content="Older")
        second = await _create_comment(client, post["id"], nickname="Second", content="Newer")
        first_id = first.json()["id"]
        second_id = second.json()["id"]
        await _approve(client, first_id, auth_headers)
        await _approve(client, second_id, auth_headers)

        before = (await client.get(f"/api/comments/post/{post['id']}")).json()["items"]
        assert [item["id"] for item in before] == [second_id, first_id]

        featured = await client.patch(FEATURE.format(first_id), json={"featured": True}, headers=auth_headers)
        assert featured.status_code == 200, featured.text
        assert featured.json()["is_featured"] is True

        newest = (await client.get(f"/api/comments/post/{post['id']}")).json()["items"]
        assert [item["id"] for item in newest] == [first_id, second_id]
        assert newest[0]["is_featured"] is True
        assert newest[1]["is_featured"] is False

        oldest = (await client.get(f"/api/comments/post/{post['id']}", params={"sort": "oldest"})).json()["items"]
        assert oldest[0]["id"] == first_id

        admin_items = (await client.get("/api/admin/comments", headers=auth_headers)).json()["items"]
        row = next(item for item in admin_items if item["id"] == first_id)
        assert row["is_featured"] is True

        unfeatured = await client.patch(FEATURE.format(first_id), json={"featured": False}, headers=auth_headers)
        assert unfeatured.json()["is_featured"] is False
        after = (await client.get(f"/api/comments/post/{post['id']}")).json()["items"]
        assert [item["id"] for item in after] == [second_id, first_id]

    async def test_batch_reject_clears_featured(self, client, post, auth_headers, db_session):
        created = await _create_comment(client, post["id"])
        comment_id = created.json()["id"]
        await _approve(client, comment_id, auth_headers)
        featured = await client.patch(FEATURE.format(comment_id), json={"featured": True}, headers=auth_headers)
        assert featured.status_code == 200 and featured.json()["is_featured"] is True

        rejected = await client.post(
            "/api/admin/comments/batch-approve",
            json={"ids": [comment_id], "approved": False},
            headers=auth_headers,
        )
        assert rejected.status_code == 200, rejected.text
        row = await db_session.get(models.Comment, comment_id)
        assert row is not None
        assert row.is_featured is False
        await _approve(client, comment_id, auth_headers, True)
        public = (await client.get(f"/api/comments/post/{post['id']}")).json()["items"]
        assert public[0]["is_featured"] is False

    async def test_rejecting_comment_clears_featured(self, client, post, auth_headers):
        created = await _create_comment(client, post["id"])
        comment_id = created.json()["id"]
        await _approve(client, comment_id, auth_headers)
        await client.patch(FEATURE.format(comment_id), json={"featured": True}, headers=auth_headers)

        rejected = await client.patch(
            f"/api/comments/{comment_id}/approve",
            json={"approved": False},
            headers=auth_headers,
        )
        assert rejected.status_code == 200
        assert rejected.json()["is_featured"] is False
        await _approve(client, comment_id, auth_headers, True)
        public = (await client.get(f"/api/comments/post/{post['id']}")).json()["items"]
        assert public[0]["is_featured"] is False
