"""Content-decay report tests (declining readership + stale posts)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import update

from app import models
from app.repositories._base import utc_now_naive
from app.schemas import PostCreate
from app.services.posts import create_post

DECAY = "/api/admin/stats/views/decay"


async def _post(db_session, slug, *, published=True, publish_at=None, title=None):
    return await create_post(
        db_session,
        PostCreate(
            title=title or slug,
            slug=slug,
            content="Body",
            published=published,
            publish_at=publish_at,
        ),
    )


class TestContentDecay:
    async def test_requires_admin_auth(self, client):
        assert (await client.get(DECAY)).status_code == 401

    async def test_declining_compares_windows_filters_visibility_and_threshold(self, client, auth_headers, db_session):
        now = utc_now_naive()
        today = now.date()
        recent_day = today
        previous_day = today - timedelta(days=7)
        p1 = await _post(db_session, "decay-steep")
        p2 = await _post(db_session, "decay-mild")
        p3 = await _post(db_session, "decay-growing")
        draft = await _post(db_session, "decay-draft", published=False)
        db_session.add_all(
            [
                models.PostViewsDaily(post_id=p1.id, day=previous_day, views=100),
                models.PostViewsDaily(post_id=p1.id, day=recent_day, views=40),
                models.PostViewsDaily(post_id=p2.id, day=previous_day, views=20),
                models.PostViewsDaily(post_id=p2.id, day=recent_day, views=19),
                models.PostViewsDaily(post_id=p3.id, day=previous_day, views=50),
                models.PostViewsDaily(post_id=p3.id, day=recent_day, views=80),
                models.PostViewsDaily(post_id=draft.id, day=previous_day, views=500),
                models.PostViewsDaily(post_id=draft.id, day=recent_day, views=1),
            ]
        )
        await db_session.commit()

        default = (await client.get(DECAY, headers=auth_headers)).json()
        assert default["days"] == 30
        assert default["stale_days"] == 180
        assert default["declining"] == []
        assert default["stale"] == []

        response = await client.get(
            DECAY,
            params={"days": 7, "min_previous_views": 50},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["declining"] == [
            {
                "id": p1.id,
                "title": "decay-steep",
                "slug": "decay-steep",
                "recent_views": 40,
                "previous_views": 100,
                "change_pct": -60.0,
            }
        ]
        assert p2.id not in [item["id"] for item in data["declining"]]
        assert p3.id not in [item["id"] for item in data["declining"]]

        low_threshold = await client.get(
            DECAY,
            params={"days": 7, "min_previous_views": 10},
            headers=auth_headers,
        )
        assert [item["slug"] for item in low_threshold.json()["declining"]] == [
            "decay-steep",
            "decay-mild",
        ]

    async def test_stale_lists_public_posts_by_views_and_reports_age(self, client, auth_headers, db_session):
        now = utc_now_naive()
        old = await _post(db_session, "stale-old", title="Old Post")
        fresh = await _post(db_session, "stale-fresh", title="Fresh Post")
        draft = await _post(db_session, "stale-draft", published=False)
        old_time = now - timedelta(days=220)
        draft_time = now - timedelta(days=300)
        await db_session.execute(
            update(models.Post)
            .where(models.Post.id == old.id)
            .values(updated_at=old_time, created_at=old_time, views=42)
        )
        await db_session.execute(
            update(models.Post)
            .where(models.Post.id == draft.id)
            .values(updated_at=draft_time, created_at=draft_time, views=999)
        )
        await db_session.commit()

        response = await client.get(
            DECAY,
            params={"days": 7, "stale_days": 30, "min_previous_views": 0},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert [item["id"] for item in data["stale"]] == [old.id]
        assert data["stale"][0]["views"] == 42
        assert data["stale"][0]["days_since_update"] >= 200
        assert fresh.id not in [item["id"] for item in data["stale"]]
        assert draft.id not in [item["id"] for item in data["stale"]]
