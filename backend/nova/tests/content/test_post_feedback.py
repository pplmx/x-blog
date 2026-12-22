"""Anonymous post helpfulness feedback endpoints and admin stats."""

from sqlalchemy import select

FEEDBACK_STATS = "/api/admin/stats/feedback"


async def _create_post(client, auth_headers, *, slug, published=True, publish_at=None):
    payload = {
        "title": f"Post {slug}",
        "slug": slug,
        "content": "Post body",
        "published": published,
    }
    if publish_at is not None:
        payload["publish_at"] = publish_at
    resp = await client.post("/api/posts", json=payload, headers=auth_headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _vote(client, slug, helpful):
    return await client.post(f"/api/posts/{slug}/feedback", json={"helpful": helpful})


class TestPostFeedback:
    async def test_votes_accumulate_atomically_and_appear_on_detail(self, client, auth_headers):
        post = await _create_post(client, auth_headers, slug="feedback-post")

        initial = await client.get(f"/api/posts/{post['slug']}")
        assert initial.status_code == 200
        assert initial.json()["helpful_count"] == 0
        assert initial.json()["unhelpful_count"] == 0

        first = await _vote(client, post["slug"], True)
        assert first.status_code == 200, first.text
        assert first.json() == {"helpful_count": 1, "unhelpful_count": 0}
        second = await _vote(client, post["slug"], True)
        assert second.json() == {"helpful_count": 2, "unhelpful_count": 0}
        down = await _vote(client, post["slug"], False)
        assert down.json() == {"helpful_count": 2, "unhelpful_count": 1}

        detail = await client.get(f"/api/posts/{post['slug']}")
        assert detail.json()["helpful_count"] == 2
        assert detail.json()["unhelpful_count"] == 1

    async def test_draft_and_scheduled_posts_are_not_votable(self, client, auth_headers):
        draft = await _create_post(client, auth_headers, slug="feedback-draft", published=False)
        scheduled = await _create_post(
            client,
            auth_headers,
            slug="feedback-scheduled",
            published=True,
            publish_at="2099-01-01T00:00:00Z",
        )
        assert (await _vote(client, draft["slug"], True)).status_code == 404
        assert (await _vote(client, scheduled["slug"], False)).status_code == 404
        assert (await _vote(client, "does-not-exist", True)).status_code == 404

    async def test_rejects_malformed_vote_body(self, client, auth_headers):
        post = await _create_post(client, auth_headers, slug="feedback-validation")
        missing = await client.post(f"/api/posts/{post['slug']}/feedback", json={})
        assert missing.status_code == 422
        wrong_type = await client.post(f"/api/posts/{post['slug']}/feedback", json={"helpful": "yes"})
        assert wrong_type.status_code == 422

    async def test_deleting_a_post_purges_its_feedback_row(self, client, auth_headers, db_session):
        from app import models

        post = await _create_post(client, auth_headers, slug="feedback-delete")
        assert (await _vote(client, post["slug"], True)).status_code == 200
        deleted = await client.delete(f"/api/admin/posts/{post['id']}", headers=auth_headers)
        assert deleted.status_code == 204, deleted.text

        row = (
            await db_session.execute(select(models.PostFeedback).where(models.PostFeedback.post_id == post["id"]))
        ).scalar_one_or_none()
        assert row is None

    async def test_admin_feedback_stats_aggregate_and_rank_low_rated(self, client, auth_headers, editor_headers):
        good = await _create_post(client, auth_headers, slug="feedback-good")
        bad = await _create_post(client, auth_headers, slug="feedback-bad")
        for _ in range(3):
            await _vote(client, good["slug"], True)
        await _vote(client, bad["slug"], False)
        await _vote(client, bad["slug"], False)
        await _vote(client, bad["slug"], True)

        assert (await client.get(FEEDBACK_STATS)).status_code == 401
        resp = await client.get(FEEDBACK_STATS, headers=editor_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["helpful_count"] == 4
        assert data["unhelpful_count"] == 2
        assert data["total_votes"] == 6
        assert [item["slug"] for item in data["low_rated"]] == ["feedback-bad", "feedback-good"]
        assert data["low_rated"][0] == {
            "id": bad["id"],
            "title": bad["title"],
            "slug": "feedback-bad",
            "helpful_count": 1,
            "unhelpful_count": 2,
        }

        limited = await client.get(FEEDBACK_STATS, params={"limit": 1}, headers=auth_headers)
        assert limited.status_code == 200
        assert len(limited.json()["low_rated"]) == 1
