"""Admin editorial-calendar endpoint tests.

The calendar buckets posts into a month grid by their live/scheduled/draft
date so the operator can see the publishing plan at a glance. This suite
covers auth, month validation, type classification (published / scheduled /
draft), an undated draft surfacing under ``unscheduled``, and posts outside
the month being excluded. Follows the other admin-analytics test conventions.
"""

from datetime import timedelta

from app import models
from app.repositories._base import utc_now_naive

CAL = "/api/admin/calendar"


def _month_of(dt) -> str:
    return dt.strftime("%Y-%m")


class TestAuthAndValidation:
    async def test_requires_admin(self, client):
        assert (await client.get(CAL, params={"month": "2026-08"})).status_code == 401

    async def test_editor_allowed(self, client, editor_headers):
        assert (await client.get(CAL, params={"month": "2026-08"}, headers=editor_headers)).status_code == 200

    async def test_rejects_bad_month_format(self, client, auth_headers):
        assert (await client.get(CAL, params={"month": "hello"}, headers=auth_headers)).status_code == 422

    async def test_rejects_invalid_month_value(self, client, auth_headers):
        assert (await client.get(CAL, params={"month": "2026-13"}, headers=auth_headers)).status_code == 400


class TestBucketing:
    async def test_calendar_query_bounds_to_month_end(self, db_session, test_engine):
        """Old months must not scan every future published post."""
        from sqlalchemy import event as _event

        from app.services.admin import calendar_posts

        now = utc_now_naive()
        db_session.add(
            models.Post(
                title="Far future",
                slug="cal-far-future",
                content="x",
                published=True,
                publish_at=now + timedelta(days=400),
                created_at=now + timedelta(days=400),
            )
        )
        await db_session.commit()
        statements: list[str] = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(str(statement))

        _event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
        try:
            await calendar_posts(db_session, "2024-01")
        finally:
            _event.remove(test_engine.sync_engine, "before_cursor_execute", capture)

        calendar_selects = [s for s in statements if "FROM posts" in s]
        assert calendar_selects
        assert any("posts.publish_at <" in s for s in calendar_selects), calendar_selects
        assert any("posts.created_at <" in s for s in calendar_selects), calendar_selects

    async def test_published_post_in_current_month(self, client, auth_headers):
        now = utc_now_naive()
        resp = await client.post(
            "/api/posts",
            json={"title": "Live now", "slug": "cal-live-now", "content": "x", "published": True},
            headers=auth_headers,
        )
        assert resp.status_code == 201, resp.text
        data = (await client.get(CAL, params={"month": _month_of(now)}, headers=auth_headers)).json()
        items = [i for i in data["items"] if i["slug"] == "cal-live-now"]
        assert len(items) == 1
        assert items[0]["type"] == "published"
        assert items[0]["date"].startswith(now.strftime("%Y-%m-%d"))

    async def test_scheduled_post_lands_on_its_future_date(self, client, auth_headers):
        future = utc_now_naive() + timedelta(days=3)
        resp = await client.post(
            "/api/posts",
            json={
                "title": "Future live",
                "slug": "cal-sched",
                "content": "x",
                "published": True,
                "publish_at": future.isoformat(),
            },
            headers=auth_headers,
        )
        assert resp.status_code == 201, resp.text
        data = (await client.get(CAL, params={"month": _month_of(future)}, headers=auth_headers)).json()
        item = next(i for i in data["items"] if i["slug"] == "cal-sched")
        assert item["type"] == "scheduled"
        assert item["date"].startswith(future.strftime("%Y-%m-%d"))

    async def test_draft_with_intended_date_is_draft_on_grid(self, client, auth_headers, db_session):
        future = utc_now_naive() + timedelta(days=5)
        db_session.add(
            models.Post(title="Planned draft", slug="cal-draft", content="x", published=False, publish_at=future)
        )
        await db_session.commit()
        data = (await client.get(CAL, params={"month": _month_of(future)}, headers=auth_headers)).json()
        item = next(i for i in data["items"] if i["slug"] == "cal-draft")
        assert item["type"] == "draft"

    async def test_undated_draft_is_unscheduled_not_on_grid(self, client, auth_headers, db_session):
        db_session.add(
            models.Post(
                title="No date yet",
                slug="cal-nd",
                content="x",
                published=False,
                publish_at=None,
                created_at=utc_now_naive(),
            )
        )
        await db_session.commit()
        data = (await client.get(CAL, params={"month": _month_of(utc_now_naive())}, headers=auth_headers)).json()
        assert "cal-nd" in [i["slug"] for i in data["unscheduled"]]
        assert not any(i["slug"] == "cal-nd" for i in data["items"])

    async def test_future_dated_draft_is_unscheduled_not_hidden(self, client, auth_headers, db_session):
        """A draft planned for a month OTHER than the viewed one (the primary
        editorial case: "writing for next month") has a non-None publish_at that
        misses the grid range; it must surface in ``unscheduled`` — landing on
        neither list made the plan vanish."""
        other_month = utc_now_naive() + timedelta(days=40)
        db_session.add(
            models.Post(
                title="Writing for later",
                slug="cal-next",
                content="x",
                published=False,
                publish_at=other_month,
                created_at=utc_now_naive(),
            )
        )
        await db_session.commit()
        data = (await client.get(CAL, params={"month": _month_of(utc_now_naive())}, headers=auth_headers)).json()
        assert "cal-next" in [i["slug"] for i in data["unscheduled"]]
        assert not any(i["slug"] == "cal-next" for i in data["items"])

    async def test_null_published_post_does_not_break_calendar(self, client, auth_headers, db_session):
        """Legacy raw-import published=None must serialize as false, not 500."""
        post = models.Post(
            title="Null published",
            slug="cal-null-published",
            content="x",
            published=False,
            created_at=utc_now_naive(),
        )
        db_session.add(post)
        await db_session.commit()
        await db_session.execute(
            models.Post.__table__.update()
            .where(models.Post.__table__.c.slug == "cal-null-published")
            .values(published=None)
        )
        await db_session.commit()

        listed = await client.get("/api/admin/posts", headers=auth_headers)
        assert listed.status_code == 200, listed.text
        row = next(item for item in listed.json()["items"] if item["slug"] == "cal-null-published")
        assert row["published"] is False

        calendar = await client.get(CAL, params={"month": _month_of(utc_now_naive())}, headers=auth_headers)
        assert calendar.status_code == 200, calendar.text
        entries = calendar.json()["items"] + calendar.json()["unscheduled"]
        entry = next(item for item in entries if item["slug"] == "cal-null-published")
        assert entry["published"] is False

    async def test_old_post_excluded_from_current_month(self, client, auth_headers, db_session):
        long_ago = utc_now_naive() - timedelta(days=90)
        db_session.add(
            models.Post(
                title="Old post",
                slug="cal-old",
                content="x",
                published=True,
                publish_at=long_ago,
                created_at=long_ago,
            )
        )
        await db_session.commit()
        data = (await client.get(CAL, params={"month": _month_of(utc_now_naive())}, headers=auth_headers)).json()
        assert not any(i["slug"] == "cal-old" for i in data["items"])
