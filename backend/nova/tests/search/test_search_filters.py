"""Search filters + sort contract tests.

Adds category/tag/date-range narrowing and sort (relevance/newest/oldest/
views) to /api/search. Key properties:

- category/tag filter by NAME (unknown name → empty result, no error).
- date_from/date_to bound the effective publish time (publish_at ??
  created_at; naive-UTC coercion: an aware ISO datetime works and never
  hits a PG tz-mismatch) so a scheduled post is searchable in the window it
  went live, matching the feed/archive.
- sort=newest/oldest/views reorder deterministically on the dialect-agnostic
  substring path; newest/oldest key off effective publish time. sort=relevance
  on a non-tsvector (SQLite / CJK) query degrades to newest. Invalid sort is a 422.
- Filters compose with the keyword term (AND semantics).
"""

from datetime import UTC, datetime, timedelta

from app import auth, models, schemas
from app.services.posts import create_post

BASE = "/api/search"


async def _seed_search_blog(db_session):
    """Three posts across categories/tags/dates for deterministic filtering."""
    tech = models.Category(name="技术")
    life = models.Category(name="生活")
    db_session.add_all([tech, life])
    py_tag = models.Tag(name="python")
    life_tag = models.Tag(name="随笔")
    db_session.add_all([py_tag, life_tag])
    series = models.Series(title="Python 系列", slug="python-series", description="Python")
    db_session.add(series)
    await db_session.flush()
    now = datetime.now(UTC)

    p1 = await create_post(
        db_session,
        schemas.PostCreate(title="python 异步 实践", slug="py-async", content="# python asyncio 实践", published=True),
    )
    p1.category = tech
    p1.tags = [py_tag]
    p1.series = series
    p1.views = 100
    p1.likes = 30
    p1.created_at = now - timedelta(days=3)

    p2 = await create_post(
        db_session,
        schemas.PostCreate(title="python 数据 可视化", slug="py-viz", content="# python 数据可视化", published=True),
    )
    p2.category = tech
    p2.tags = [py_tag]
    p2.views = 200
    p2.likes = 5
    p2.created_at = now - timedelta(days=1)

    p3 = await create_post(
        db_session,
        schemas.PostCreate(title="今天的随笔", slug="today-life", content="# 一篇生活随笔", published=True),
    )
    p3.category = life
    p3.tags = [life_tag]
    p3.views = 50
    p3.likes = 1
    p3.created_at = now  # newest

    await db_session.flush()
    return {"p1": p1, "p2": p2, "p3": p3, "py_tag": py_tag, "series": series}


def _slugs(resp):
    assert resp.status_code == 200, resp.text
    return [p["slug"] for p in resp.json()["items"]]


class TestEffectivePublishDateBounds:
    """Search date filters + newest/oldest sort key off effective publish time.

    A post drafted a month ago but scheduled/live today must be findable in
    today's date window (it is a "today" post to readers, matching the feed and
    archive which already use publish_at ?? created_at). The old
    code bound created_at, so a scheduled post appeared in the archive month it
    went live but escaped the equivalent search window.
    """

    async def _seed_scheduled(self, db_session):
        """One post drafted 30 days ago, published (publish_at) today."""
        p = await create_post(
            db_session,
            schemas.PostCreate(title="定时发布 在六月", slug="sched-jun", content="# 定时内容", published=True),
        )
        p.created_at = datetime.now(UTC) - timedelta(days=30)
        p.publish_at = datetime.now(UTC)  # live today
        await db_session.flush()
        return p

    async def test_date_from_matches_scheduled_post_by_publish_date(self, client, db_session):
        p = await self._seed_scheduled(db_session)
        today = (p.publish_at or datetime.now(UTC)).strftime("%Y-%m-%d")
        # The draft's created_at is 30 days out of range — only effective
        # publish time puts it inside this week's window.
        resp = await client.get(BASE, params={"q": "定时", "date_from": today})
        assert resp.status_code == 200, resp.text
        assert set(_slugs(resp)) == {"sched-jun"}

    async def test_date_to_excludes_scheduled_post_before_publish(self, client, db_session):
        p = await self._seed_scheduled(db_session)
        created_day = (p.created_at.replace(tzinfo=None) - timedelta(days=1)).strftime("%Y-%m-%d")
        # date_to = the day before draft-created: even the draft is excluded, so
        # nothing matches — the post is NOT findable under its draft window.
        resp = await client.get(BASE, params={"q": "定时", "date_to": created_day})
        assert resp.status_code == 200, resp.text
        assert "sched-jun" not in _slugs(resp)

    async def test_sort_newest_uses_effective_publish_time(self, client, db_session):
        # Drafted 30 days ago, live today → effective publish is newest, so it
        # sorts above the "python" 3-day-old posts on the same match.
        sched = await self._seed_scheduled(db_session)
        for i in range(1, 3):
            q = await create_post(
                db_session,
                schemas.PostCreate(title=f"定时 对比 {i}", slug=f"sched-cmp-{i}", content="# 定时", published=True),
            )
            q.created_at = datetime.now(UTC) - timedelta(days=i)
            await db_session.flush()
        resp = await client.get(BASE, params={"q": "定时", "sort": "newest"})
        assert resp.status_code == 200, resp.text
        slugs = _slugs(resp)
        # The today-live scheduled post leads the two newer-drafted ones.
        assert slugs[0] == "sched-jun"
        assert sched.publish_at is not None


class TestSearchFilters:
    async def test_filter_by_category_name(self, client, db_session):
        await _seed_search_blog(db_session)
        assert set(_slugs(await client.get(BASE, params={"q": "python", "category": "技术"}))) == {
            "py-async",
            "py-viz",
        }

    async def test_unknown_category_yields_empty(self, client, db_session):
        await _seed_search_blog(db_session)
        assert _slugs(await client.get(BASE, params={"q": "python", "category": "不存在"})) == []

    async def test_filter_by_tag_name(self, client, db_session):
        await _seed_search_blog(db_session)
        # "python" appears only in the two tech posts, none of which carries
        # the 随笔 tag → tag + keyword compose with AND → empty.
        assert _slugs(await client.get(BASE, params={"q": "python", "tag": "随笔"})) == []

    async def test_tag_matches_life_post(self, client, db_session):
        await _seed_search_blog(db_session)
        assert _slugs(await client.get(BASE, params={"q": "随笔", "tag": "随笔"})) == ["today-life"]

    async def test_filter_by_date_range_with_aware_input(self, client, db_session):
        now = datetime.now(UTC)
        await _seed_search_blog(db_session)
        # Created within the last 2 days; the from/to are tz-aware ISO strings —
        # the route must coerce to naive-UTC for the column comparison.
        resp = await client.get(
            BASE,
            params={
                "q": "python",
                "date_from": (now - timedelta(days=2)).isoformat(),
                "date_to": now.isoformat(),
            },
        )
        assert _slugs(resp) == ["py-viz"]

    async def test_category_plus_keyword_composes(self, client, db_session):
        await _seed_search_blog(db_session)
        assert _slugs(await client.get(BASE, params={"q": "随笔", "category": "生活"})) == ["today-life"]

    async def test_filter_by_series_slug_and_composes(self, client, db_session):
        await _seed_search_blog(db_session)
        assert _slugs(await client.get(BASE, params={"q": "python", "series": "python-series"})) == ["py-async"]
        assert _slugs(await client.get(BASE, params={"q": "python", "series": "missing"})) == []
        assert _slugs(
            await client.get(
                BASE,
                params={"q": "python", "series": "python-series", "category": "技术"},
            )
        ) == ["py-async"]
        assert (
            _slugs(
                await client.get(
                    BASE,
                    params={"q": "python", "series": "python-series", "tag": "随笔"},
                )
            )
            == []
        )
        # A different series value must not reuse the previous cached payload.
        assert _slugs(await client.get(BASE, params={"q": "python"})) == ["py-viz", "py-async"]

    async def test_series_with_nul_is_422_not_500(self, client):
        response = await client.get("/api/search", params={"q": "python", "series": "bad\x00slug"})
        assert response.status_code == 422

    async def test_filter_by_author_id_and_cache_isolation(self, client, db_session):
        data = await _seed_search_blog(db_session)
        writer = auth.User(
            username="search-writer",
            password=auth.get_password_hash("writerpass123"),
            role=auth.ROLE_EDITOR,
            display_name="Writer One",
        )
        other = auth.User(
            username="search-other",
            password=auth.get_password_hash("otherpass123"),
            role=auth.ROLE_EDITOR,
            display_name="Writer Two",
        )
        db_session.add_all([writer, other])
        await db_session.flush()
        data["p1"].author_id = writer.id
        data["p2"].author_id = other.id
        data["p3"].author_id = writer.id
        await db_session.flush()

        assert _slugs(await client.get(BASE, params={"q": "python", "author_id": writer.id})) == ["py-async"]
        assert _slugs(await client.get(BASE, params={"q": "python", "author_id": other.id})) == ["py-viz"]
        assert _slugs(await client.get(BASE, params={"q": "python", "author_id": 999999})) == []
        assert _slugs(
            await client.get(
                BASE,
                params={"q": "python", "author_id": writer.id, "series": "python-series"},
            )
        ) == ["py-async"]
        assert (await client.get(BASE, params={"q": "python", "author_id": 0})).status_code == 422
        assert (await client.get(BASE, params={"q": "python", "author_id": "abc"})).status_code == 422


class TestSearchSort:
    async def test_sort_views(self, client, db_session):
        await _seed_search_blog(db_session)
        assert _slugs(await client.get(BASE, params={"q": "python", "sort": "views"})) == ["py-viz", "py-async"]

    async def test_sort_oldest(self, client, db_session):
        await _seed_search_blog(db_session)
        assert _slugs(await client.get(BASE, params={"q": "python", "sort": "oldest"})) == ["py-async", "py-viz"]

    async def test_sort_newest(self, client, db_session):
        await _seed_search_blog(db_session)
        assert _slugs(await client.get(BASE, params={"q": "python", "sort": "newest"})) == ["py-viz", "py-async"]

    async def test_relevance_degrades_to_newest_without_tsvector(self, client, db_session):
        # SQLite has no tsvector, so "relevance" falls back to newest order.
        # PostgreSQL DOES rank with ts_rank over the seeded content — but the
        # two "python" posts tie (each has exactly two "python" tokens: one in
        # the title, one in the content), so the deterministic Post.id.desc()
        # tiebreak resolves the tie to py-viz (newer,
        # higher id) — the same newest-first order as the fallback. The result
        # is dialect-consistent. (PG-harness finding: the old per-dialect
        # expectation ["py-async", "py-viz"] encoded pre-tiebreak query-plan
        # ordering that a real PG 18 server never produced.)
        await _seed_search_blog(db_session)
        assert _slugs(await client.get(BASE, params={"q": "python", "sort": "relevance"})) == ["py-viz", "py-async"]

    async def test_invalid_sort_rejected(self, client, db_session):
        resp = await client.get(BASE, params={"q": "python", "sort": "bogus"})
        assert resp.status_code == 422


class TestDateOnlyInclusiveBounds:
    """Date-only (YYYY-MM-DD) bounds must be inclusive of the chosen day.

    <input type="date"> always submits date-only strings. The old behavior
    parsed date_to=2026-09-01 as midnight and filtered created_at <= that
    midnight, silently dropping every post published later the same day the
    reader picked. A date-only bound must mean "the whole day"."""

    async def test_date_to_dateonly_includes_same_day_posts(self, client, db_session):
        now = (await _seed_search_blog(db_session))["p3"].created_at.replace(tzinfo=None)
        day = now.strftime("%Y-%m-%d")
        # p3 (today-life) is created at `now` (today's real time, not midnight).
        resp = await client.get(BASE, params={"q": "随笔", "date_to": day})
        assert resp.status_code == 200, resp.text
        assert "today-life" in _slugs(resp)

    async def test_date_from_dateonly_excludes_previous_day(self, client, db_session):
        # p2 (py-viz) is 1 day old; p1 (py-async) is 3 days old.
        now = datetime.now(UTC)
        await _seed_search_blog(db_session)
        start_day = (now - timedelta(days=2)).strftime("%Y-%m-%d")
        # From 2 days ago (00:00) with an open end: p1 (3 days ago) excluded,
        # p2 (1 day ago) and p3 (today) included.
        resp = await client.get(BASE, params={"q": "python", "date_from": start_day})
        assert set(_slugs(resp)) == {"py-viz"}

    async def test_date_to_full_iso_bound_unchanged(self, client, db_session):
        now = datetime.now(UTC)
        await _seed_search_blog(db_session)
        # A full ISO date_to with a time part keeps exact-bound semantics.
        resp = await client.get(
            BASE,
            params={
                "q": "python",
                "date_to": (now - timedelta(days=2) - timedelta(seconds=1)).isoformat(),
            },
        )
        assert resp.status_code == 200
        assert "py-viz" not in _slugs(resp)

    async def test_malformed_date_bound_rejected(self, client, db_session):
        await _seed_search_blog(db_session)
        resp = await client.get(BASE, params={"q": "python", "date_to": "not-a-date"})
        assert resp.status_code == 422

    async def test_aware_datetime_from_still_works(self, client, db_session):
        now = datetime.now(UTC)
        await _seed_search_blog(db_session)
        # Full tz-aware ISO datetime must keep working through the raw-string
        # boundary (naive-UTC coercion).
        resp = await client.get(
            BASE,
            params={
                "q": "python",
                "date_from": (now - timedelta(days=2)).isoformat(),
                "date_to": now.isoformat(),
            },
        )
        assert set(_slugs(resp)) == {"py-viz"}
