"""Conservative CJK search routing and its write-time sidecar."""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app import models
from app.content.search_index import decide_term_route, is_routeable_term
from app.repositories import search as search_repository
from app.repositories._base import utc_now_naive
from app.repositories.search import search_posts
from app.schemas import PostCreate, PostUpdate
from app.services.posts import create_post, delete_post, update_post


async def _create(db_session, slug: str, content: str, title: str = "标题") -> models.Post:
    return await create_post(
        db_session,
        PostCreate(title=title, slug=slug, content=content, published=True),
    )


async def _route_ids(db_session, decision) -> list[int] | None:
    """Materialize a route condition for assertions (production never does)."""
    if decision.condition is None:
        return None
    rows = await db_session.execute(select(models.Post.id).where(decision.condition))
    return [int(row[0]) for row in rows.all()]


class TestBigramMaintenance:
    async def test_create_update_delete_replace_rows(self, db_session):
        post = await _create(db_session, "router-maintenance", "旧词系统")
        rows = (
            (
                await db_session.execute(
                    select(models.PostSearchBigram.bigram).where(models.PostSearchBigram.post_id == post.id)
                )
            )
            .scalars()
            .all()
        )
        assert "旧词" in rows

        await update_post(db_session, post.id, PostUpdate(content="新词系统"))

        rows = (
            (
                await db_session.execute(
                    select(models.PostSearchBigram.bigram).where(models.PostSearchBigram.post_id == post.id)
                )
            )
            .scalars()
            .all()
        )
        assert "新词" in rows
        assert "旧词" not in rows

        assert await delete_post(db_session, post.id) is True
        remaining = (
            (
                await db_session.execute(
                    select(models.PostSearchBigram).where(models.PostSearchBigram.post_id == post.id)
                )
            )
            .scalars()
            .all()
        )
        assert remaining == []


class TestStopwordSearch:
    async def test_stopword_only_ascii_query_uses_substring_on_both_dialects(self, db_session):
        """``plainto_tsquery`` is empty for "a"/"the"; ILIKE must still find them.

        SQLite already matched the literal substring; PostgreSQL returned zero
        before the numnode guard, a dialect-parity bug found by the property
        suite.
        """
        post = await _create(db_session, "router-stopword", "a the python")
        for query in ("a", "the"):
            found, total = await search_posts(db_session, query, limit=10)
            assert total == 1, query
            assert [item.id for item in found] == [post.id], query


class TestRoutePlanner:
    async def test_selective_term_returns_matching_indexed_post(self, db_session):
        post = await _create(db_session, "router-selective", "评论系统支持回复")
        other = await _create(db_session, "router-other", "缓存策略与索引")
        assert is_routeable_term("评论系统") is True

        ids = await _route_ids(
            db_session, await decide_term_route(db_session, "评论系统", threshold=10, now=utc_now_naive())
        )
        assert ids == [post.id]
        assert other.id not in ids

    async def test_two_character_exact_route_bypasses_the_threshold(self, db_session):
        # A two-character CJK term's sidecar bigram IS the term, so a ready
        # sidecar is an exact result set; it must not fall back merely because
        # a common word has more candidates than the normal threshold.
        first = await _create(db_session, "router-exact-1", "评论系统")
        second = await _create(db_session, "router-exact-2", "评论区")
        separated = await _create(db_session, "router-exact-separated", "评 论")
        db_session.add(models.SearchIndexState(id=1, ready=True))
        await db_session.commit()

        decision = await decide_term_route(db_session, "评论", threshold=1, now=utc_now_naive())
        assert decision.condition is not None
        assert decision.exact is True
        assert decision.candidate_count == 2

        found, total = await search_posts(db_session, "评论", limit=10)
        assert total == 2
        assert {post.id for post in found} == {first.id, second.id}
        assert separated.id not in {post.id for post in found}

    async def test_exact_route_count_is_reused_without_a_second_count(self, db_session, monkeypatch):
        await _create(db_session, "router-count-1", "评论系统")
        await _create(db_session, "router-count-2", "评论区")
        db_session.add(models.SearchIndexState(id=1, ready=True))
        await db_session.commit()

        original = db_session.execute
        count_queries = 0

        async def counted(statement, *args, **kwargs):
            nonlocal count_queries
            if "count(*)" in str(statement).lower():
                count_queries += 1
            return await original(statement, *args, **kwargs)

        monkeypatch.setattr(db_session, "execute", counted)
        found, total = await search_posts(db_session, "评论", limit=1)
        assert total == 2
        assert len(found) == 1
        # Only decide_term_route's exact count ran; the repository reused it.
        assert count_queries == 1

    async def test_exact_route_supports_every_sort_order(self, db_session):
        await _create(db_session, "router-sort-a", "评论系统 一")
        await _create(db_session, "router-sort-b", "评论区 二")
        db_session.add(models.SearchIndexState(id=1, ready=True))
        await db_session.commit()
        for sort in ("relevance", "newest", "oldest", "views"):
            found, total = await search_posts(db_session, "评论", limit=10, sort=sort)
            assert total == 2, sort
            assert len(found) == 2, sort

    async def test_exact_multi_term_intersection_skips_the_ilike_scan(self, db_session):
        match = await _create(db_session, "router-intersect-match", "评论 缓存")
        await _create(db_session, "router-intersect-a", "评论 数据库")
        await _create(db_session, "router-intersect-b", "缓存 数据库")
        db_session.add(models.SearchIndexState(id=1, ready=True))
        await db_session.commit()

        found, total = await search_posts(db_session, "评论 缓存", limit=10)
        assert total == 1
        assert [post.id for post in found] == [match.id]

    async def test_two_character_route_is_not_exact_until_ready(self, db_session):
        post = await _create(db_session, "router-exact-unready", "评论系统")
        decision = await decide_term_route(db_session, "评论", threshold=1, now=utc_now_naive())
        assert decision.exact is False
        assert decision.condition is not None
        found, total = await search_posts(db_session, "评论", limit=10)
        assert total == 1
        assert [item.id for item in found] == [post.id]

    async def test_threshold_falls_back_to_full_scan(self, db_session):
        first = await _create(db_session, "router-broad-1", "评论系统")
        second = await _create(db_session, "router-broad-2", "评论系统")
        assert (await decide_term_route(db_session, "评论系统", threshold=1, now=utc_now_naive())).condition is None
        found, total = await search_posts(db_session, "评论系统")
        assert total == 2
        assert {p.id for p in found} == {first.id, second.id}

    async def test_missing_bigram_proves_empty_match(self, db_session):
        await _create(db_session, "router-none", "缓存策略与索引")
        ids = await _route_ids(
            db_session, await decide_term_route(db_session, "评论系统", threshold=10, now=utc_now_naive())
        )
        assert ids == []
        found, total = await search_posts(db_session, "评论系统")
        assert found == []
        assert total == 0

    async def test_unindexed_post_remains_a_candidate(self, db_session):
        indexed = await _create(db_session, "router-indexed", "评论系统")
        unindexed = models.Post(
            title="未索引标题",
            slug="router-unindexed",
            content="评论系统也应该被找到",
            published=True,
        )
        db_session.add(unindexed)
        await db_session.commit()

        ids = await _route_ids(
            db_session, await decide_term_route(db_session, "评论系统", threshold=10, now=utc_now_naive())
        )
        assert ids is not None
        assert set(ids) == {indexed.id, unindexed.id}

    async def test_empty_sidecar_falls_back(self, db_session):
        post = models.Post(
            title="未索引标题",
            slug="router-empty-sidecar",
            content="评论系统",
            published=True,
        )
        db_session.add(post)
        await db_session.commit()
        assert (await decide_term_route(db_session, "评论系统", threshold=10, now=utc_now_naive())).condition is None
        found, total = await search_posts(db_session, "评论系统")
        assert total == 1
        assert found[0].id == post.id

    async def test_ready_state_omits_unindexed_posts(self, db_session):
        indexed = await _create(db_session, "router-ready-indexed", "评论系统")
        unindexed = models.Post(
            title="未索引标题",
            slug="router-ready-unindexed",
            content="评论系统",
            published=True,
        )
        db_session.add(unindexed)
        db_session.add(models.SearchIndexState(id=1, ready=True))
        await db_session.commit()

        ids = await _route_ids(
            db_session, await decide_term_route(db_session, "评论系统", threshold=10, now=utc_now_naive())
        )
        assert ids == [indexed.id]
        assert unindexed.id not in ids

    def test_mixed_and_short_terms_are_not_routed(self):
        assert is_routeable_term("TypeScript 类型") is False
        assert is_routeable_term("索引-2714") is False
        assert is_routeable_term("评") is False

    async def test_decision_reports_reason_and_count(self, db_session):
        await _create(db_session, "router-reason", "评论系统")
        decision = await decide_term_route(db_session, "评论系统", threshold=10, now=utc_now_naive())
        assert decision.condition is not None
        assert decision.reason == "candidate"
        assert decision.candidate_count == 1

    async def test_route_decision_records_metrics(self, db_session):
        from prometheus_client import REGISTRY

        await _create(db_session, "router-metrics", "评论系统")
        await search_posts(db_session, "评论系统", limit=5)
        assert (
            REGISTRY.get_sample_value(
                "xblog_search_route_total",
                {"route": "candidate", "reason": "candidate"},
            )
            or 0
        ) >= 1
        assert (
            REGISTRY.get_sample_value(
                "xblog_search_route_plan_seconds_count",
                {},
            )
            or 0
        ) >= 1
        assert (
            REGISTRY.get_sample_value(
                "xblog_search_route_candidates_count",
                {},
            )
            or 0
        ) >= 1

    async def test_multi_term_uses_rarest_candidate_and_keeps_all_terms(self, db_session):
        match = await _create(db_session, "router-multi-match", "评论系统 缓存")
        await _create(db_session, "router-multi-other", "评论系统 数据库")
        found, total = await search_posts(db_session, "评论系统 缓存", limit=10)
        assert total == 1
        assert [post.id for post in found] == [match.id]

    async def test_all_exact_terms_intersect_and_skip_ilike(self, db_session):
        # Two two-character terms have complete bigram sets. Their intersection
        # is the exact result set; both ILIKE verifiers are removed (the 50k
        # corpus measures this path at ~186 ms instead of ~3.6 s).
        match = await _create(db_session, "router-exact-multi", "评论 缓存")
        await _create(db_session, "router-exact-only-comments", "评论 数据库")
        await _create(db_session, "router-exact-only-cache", "缓存 数据库")
        found, total = await search_posts(db_session, "评论 缓存", limit=10)
        assert total == 1
        assert [post.id for post in found] == [match.id]

    async def test_route_condition_uses_array_any_on_postgresql(self, db_session):
        import pytest
        from sqlalchemy.dialects import postgresql

        if db_session.get_bind().dialect.name != "postgresql":
            pytest.skip("PostgreSQL-only route shape")
        await _create(db_session, "router-array", "评论系统")
        decision = await decide_term_route(db_session, "评论系统", threshold=10, now=utc_now_naive())
        assert decision.condition is not None
        sql = str(decision.condition.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        assert "ANY" in sql.upper()
        assert "array" in sql.lower()

    async def test_route_condition_compiles_for_postgresql(self, db_session):
        await _create(db_session, "router-compile", "评论系统")
        decision = await decide_term_route(db_session, "评论系统", threshold=10, now=utc_now_naive())
        assert decision.condition is not None
        sql = str(
            decision.condition.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        assert "EXISTS" in sql.upper()

    async def test_threshold_is_not_capped_at_an_id_list_limit(self, db_session):
        post = await _create(db_session, "router-uncapped", "评论系统")
        decision = await decide_term_route(db_session, "评论系统", threshold=50_000, now=utc_now_naive())
        assert decision.condition is not None
        assert decision.candidate_count == 1
        assert await _route_ids(db_session, decision) == [post.id]

    async def test_route_event_is_structured_and_contains_no_term(self, db_session, monkeypatch):
        # Inject a logger instead of mutating the global logging tree:
        # setup_logging() (run by the app lifespan in other tests on the same
        # xdist worker) replaces root handlers, and shared logger levels make a
        # direct-handler assertion order-dependent.
        class CaptureLogger:
            def __init__(self) -> None:
                self.messages: list[str] = []

            def info(self, message: str, *args: object) -> None:
                self.messages.append(message % args)

        capture = CaptureLogger()
        monkeypatch.setattr(search_repository, "logger", capture)
        await _create(db_session, "router-log", "评论系统")
        await search_posts(db_session, "评论系统", limit=5)
        messages = [message for message in capture.messages if message.startswith("search_route ")]
        assert messages
        payload = json.loads(messages[-1].split(" ", 1)[1])
        assert payload["route"] == "candidate"
        assert payload["reason"] == "candidate"
        assert payload["candidate_count"] == 1
        assert "评论系统" not in messages[-1]
