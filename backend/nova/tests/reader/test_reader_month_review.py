"""Private reader month-in-review aggregation tests."""

from datetime import UTC, datetime

from sqlalchemy import select

from app import models

MONTH_REVIEW = "/api/reader/me/month-review"


async def _register(client, email="month-review@example.com"):
    return await client.post(
        "/api/reader/register",
        json={"email": email, "password": "readerpass123"},
    )


async def _auth(client, email="month-review@example.com"):
    resp = await _register(client, email=email)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["access_token"], body["reader"]["id"]


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


async def _create_category(db_session, name):
    from app.repositories.categories import create_category
    from app.schemas import CategoryCreate

    return await create_category(db_session, CategoryCreate(name=name))


_slug_counter = 0


async def _create_post(
    db_session,
    *,
    title="Post",
    category_id=None,
    tags=(),
    language="zh",
    content="# Hello\n\nWorld",
    published=True,
):
    from app.schemas import PostCreate
    from app.services.posts import create_post

    global _slug_counter
    _slug_counter += 1
    return await create_post(
        db_session,
        PostCreate(
            title=title,
            slug=f"month-review-{_slug_counter}",
            content=content,
            published=published,
            category_id=category_id,
            tags=list(tags),
            language=language,
        ),
    )


async def _record_and_set_time(db_session, client, token, post_id, viewed_at, minutes=1):
    resp = await client.post(f"/api/reader/me/history/{post_id}", headers=_headers(token))
    assert resp.status_code == 200, resp.text
    row = (
        await db_session.execute(select(models.ReadingHistory).where(models.ReadingHistory.post_id == post_id))
    ).scalar_one()
    row.viewed_at = viewed_at.replace(tzinfo=None)
    row.reading_minutes = minutes
    await db_session.commit()


class TestMonthReviewAuth:
    async def test_requires_reader_token(self, client):
        assert (await client.get(MONTH_REVIEW)).status_code == 401

    async def test_rejects_invalid_year_month_and_timezone(self, client):
        token, _ = await _auth(client)
        headers = _headers(token)
        assert (await client.get(MONTH_REVIEW, params={"year": 1999}, headers=headers)).status_code == 422
        assert (await client.get(MONTH_REVIEW, params={"month": 13}, headers=headers)).status_code == 422
        assert (await client.get(MONTH_REVIEW, params={"tz": "Not/AZone"}, headers=headers)).status_code == 422


class TestMonthReviewAggregation:
    async def test_review_combines_history_and_footprint_queries(self, client, db_session, test_engine):
        """One history scan + taxonomy + one scalar-subquery footprint SELECT."""
        from sqlalchemy import event as _event

        from app.repositories import reading_history as history_repo

        token, reader_id = await _auth(client, email="month-queries@example.com")
        post = await _create_post(db_session, title="Query Post", category_id=None, tags=())
        await _record_and_set_time(db_session, client, token, post.id, datetime(2025, 2, 1, 10, tzinfo=UTC))
        statements: list[str] = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            if str(statement).lstrip().upper().startswith("SELECT"):
                statements.append(str(statement))

        _event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
        try:
            await history_repo.reader_month_review(db_session, reader_id, year=2025, month=2)
        finally:
            _event.remove(test_engine.sync_engine, "before_cursor_execute", capture)

        assert len(statements) == 4, statements
        assert any("reader_highlights" in s and "reader_bookmarks" in s and "FROM comments" in s for s in statements), (
            statements
        )
        history_selects = [s for s in statements if "reading_history.reading_minutes" in s]
        assert len(history_selects) == 1, history_selects

    async def test_empty_review_defaults_to_current_month(self, client):
        token, _ = await _auth(client)
        resp = await client.get(MONTH_REVIEW, headers=_headers(token))
        assert resp.status_code == 200, resp.text
        data = resp.json()
        now = datetime.now(UTC)
        assert data["year"] == now.year
        assert data["month"] == now.month
        assert f"{now.year:04d}-{now.month:02d}" in data["available_months"]
        assert data["total_posts"] == 0
        assert data["total_reading_minutes"] == 0
        assert data["active_days"] == 0
        assert data["previous_total_posts"] == 0

    async def test_month_aggregation_respects_timezone_and_previous_month(self, client, db_session):
        token, _ = await _auth(client)
        rust = await _create_category(db_session, "Rust")
        baking = await _create_category(db_session, "Baking")
        boundary = await _create_post(db_session, title="Boundary", category_id=rust.id, tags=["rust"], language="en")
        feb_one = await _create_post(
            db_session, title="Feb one", category_id=rust.id, tags=["rust", "async"], language="en"
        )
        feb_two = await _create_post(db_session, title="Feb two", category_id=rust.id, tags=["rust"], language="zh")
        feb_three = await _create_post(
            db_session, title="Feb three", category_id=baking.id, tags=["baking"], language="zh"
        )
        january = await _create_post(db_session, title="January", category_id=rust.id, tags=["rust"], language="en")
        # 2025-01-31 20:00 UTC is 2025-02-01 in Asia/Shanghai.
        await _record_and_set_time(db_session, client, token, boundary.id, datetime(2025, 1, 31, 20, tzinfo=UTC), 2)
        await _record_and_set_time(db_session, client, token, feb_one.id, datetime(2025, 2, 1, 10, tzinfo=UTC), 5)
        await _record_and_set_time(db_session, client, token, feb_two.id, datetime(2025, 2, 2, 10, tzinfo=UTC), 7)
        await _record_and_set_time(db_session, client, token, feb_three.id, datetime(2025, 2, 4, 10, tzinfo=UTC), 3)
        await _record_and_set_time(db_session, client, token, january.id, datetime(2025, 1, 15, 10, tzinfo=UTC), 4)

        resp = await client.get(
            MONTH_REVIEW,
            params={"year": 2025, "month": 2, "tz": "Asia/Shanghai"},
            headers=_headers(token),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["year"] == 2025
        assert data["month"] == 2
        assert data["total_posts"] == 4
        assert data["total_reading_minutes"] == 17
        assert data["active_days"] == 3
        assert data["longest_streak"] == 2
        assert data["top_categories"] == [
            {"name": "Rust", "count": 3},
            {"name": "Baking", "count": 1},
        ]
        assert {item["name"]: item["count"] for item in data["top_tags"]} == {
            "rust": 3,
            "async": 1,
            "baking": 1,
        }
        assert data["top_languages"] == [
            {"language": "en", "count": 2},
            {"language": "zh", "count": 2},
        ]
        assert data["previous_total_posts"] == 1
        assert data["previous_total_reading_minutes"] == 4
        assert "2025-02" in data["available_months"]
        assert "2025-01" in data["available_months"]

        utc_feb = await client.get(
            MONTH_REVIEW,
            params={"year": 2025, "month": 2, "tz": "UTC"},
            headers=_headers(token),
        )
        assert utc_feb.json()["total_posts"] == 3

    async def test_hidden_posts_and_footprint_counts(self, client, db_session):
        from app.schemas import PostUpdate
        from app.services.posts import update_post

        token, reader_id = await _auth(client, email="month-footprint@example.com")
        live = await _create_post(db_session, title="Live")
        hidden = await _create_post(db_session, title="Hidden")
        await _record_and_set_time(db_session, client, token, live.id, datetime(2025, 2, 1, 10, tzinfo=UTC))
        await _record_and_set_time(db_session, client, token, hidden.id, datetime(2025, 2, 2, 10, tzinfo=UTC))
        await update_post(db_session, hidden.id, PostUpdate(published=False))

        db_session.add(
            models.ReaderHighlight(
                reader_id=reader_id,
                post_id=live.id,
                text="Interesting",
                created_at=datetime(2025, 2, 3, 10),
            )
        )
        db_session.add(
            models.ReaderBookmark(
                reader_id=reader_id,
                post_id=live.id,
                created_at=datetime(2025, 2, 4, 10),
            )
        )
        db_session.add(
            models.Comment(
                post_id=live.id,
                reader_id=reader_id,
                nickname="Reviewer",
                content="Good read",
                created_at=datetime(2025, 2, 5, 10),
            )
        )
        db_session.add(
            models.Comment(
                post_id=live.id,
                reader_id=reader_id,
                nickname="Reviewer",
                content="Last month",
                created_at=datetime(2025, 1, 5, 10),
            )
        )
        await db_session.commit()

        data = (
            await client.get(
                MONTH_REVIEW,
                params={"year": 2025, "month": 2, "tz": "UTC"},
                headers=_headers(token),
            )
        ).json()
        assert data["total_posts"] == 1
        assert data["total_reading_minutes"] >= 1
        assert data["highlights_count"] == 1
        assert data["bookmarks_count"] == 1
        assert data["comments_count"] == 1

    async def test_top_limit_bounds_lists(self, client, db_session):
        token, _ = await _auth(client, email="month-limit@example.com")
        for index in range(7):
            cat = await _create_category(db_session, f"Month Cat {index}")
            post = await _create_post(
                db_session,
                title=f"MP{index}",
                category_id=cat.id,
                tags=[f"month-tag-{index}"],
                language="zh",
            )
            await _record_and_set_time(db_session, client, token, post.id, datetime(2025, 4, index + 1, 10, tzinfo=UTC))
        data = (
            await client.get(
                MONTH_REVIEW,
                params={"year": 2025, "month": 4, "tz": "UTC"},
                headers=_headers(token),
            )
        ).json()
        assert len(data["top_categories"]) == 5
        assert len(data["top_tags"]) == 5
        assert len(data["top_languages"]) == 1
