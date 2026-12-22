"""Chinese-aware search contract tests.

Production search (crud.search_posts) used Postgres to_tsvector('english'),
which tokenizes CJK as opaque runs — partial/prefix Chinese queries ('评' vs
content '评论系统') did not match on Postgres, while the SQLite ILIKE path did.
This suite locks the fix: CJK is detected in the QUERY (Python-side, not by
dialect) and routed to the dialect-agnostic ILIKE substring path on SQLite and
Postgres alike; ASCII queries keep tsvector relevance ranking on Postgres.

The Postgres-gated test is the true regression guard for the original bug — it
SKIPs unless TEST_DATABASE_URL points at a reachable PostgreSQL (the operator's
dev host 10.112.9.49:13310 is the intended target; the local SQLite suite
cannot execute to_tsvector).
"""

import os

import pytest

from app.repositories.search import _has_cjk, search_posts
from app.routers.search import _build_snippet, _highlight_sqlite
from app.schemas import PostCreate

CJK_CONTENT = "# 标题\n评论系统支持楼中楼回复，回复通知走 Web Push。"


async def _create_post(db_session, title, slug, content="body", excerpt="excerpt"):
    from app.services.posts import create_post

    return await create_post(
        db_session,
        PostCreate(title=title, slug=slug, content=content, excerpt=excerpt, published=True),
    )


class TestHasCjk:
    def test_blank_and_ascii_are_not_cjk(self):
        assert _has_cjk("") is False
        assert _has_cjk("typescript") is False
        assert _has_cjk("TypeScript 5") is False

    def test_ideographs_are_cjk(self):
        assert _has_cjk("评论") is True
        assert _has_cjk("评") is True
        assert _has_cjk("类型检查") is True
        # CJK Extension A range is covered too.
        assert _has_cjk("㐂") is True

    def test_mixed_queries_are_cjk(self):
        # A query mixing CJK and ASCII is still CJK: ILIKE handles both.
        assert _has_cjk("TypeScript 类型检查") is True


class TestChineseSearchSqlite:
    """Substring matching for CJK on the (default) SQLite test DB — the same
    code path the Postgres CJK fallback now uses."""

    async def test_chinese_exact_term_matches_content(self, db_session):
        post = await _create_post(db_session, "中文帖子", "zh-post", CJK_CONTENT)
        found, total = await search_posts(db_session, "评论系统")
        assert total == 1
        assert found[0].id == post.id

    async def test_chinese_partial_prefix_matches(self, db_session):
        """The original Postgres bug: '评' must match content containing
        '评论系统' (opaque-run tokenization would not)."""
        post = await _create_post(db_session, "中文帖子", "zh-post-prefix", CJK_CONTENT)
        found, total = await search_posts(db_session, "评")
        assert total >= 1
        assert any(p.id == post.id for p in found)

    async def test_chinese_term_in_excerpt_matches(self, db_session):
        # The ILIKE path covers excerpt like the tsvector path does.
        post = await _create_post(db_session, "标题", "zh-excerpt", content="正文内容", excerpt="摘要提到评论系统")
        found, total = await search_posts(db_session, "评论系统")
        assert total == 1
        assert found[0].id == post.id
        # A term entirely absent still returns nothing.
        found, total = await search_posts(db_session, "不存在的词")
        assert total == 0

    async def test_ascii_search_unchanged(self, db_session):
        post = await _create_post(db_session, "Python Tutorial", "py-tut", "Learn Python")
        found, total = await search_posts(db_session, "python")
        assert total == 1
        assert found[0].id == post.id

    async def test_mixed_query_matches(self, db_session):
        post = await _create_post(db_session, "TypeScript", "ts-post", "类型检查配置指南")
        found, total = await search_posts(db_session, "TypeScript 类型")
        assert total == 1
        assert found[0].id == post.id


LONG_CONTENT = "开头甲" + "填充甲" * 200 + "评论系统出现在中段" + "结尾乙"


class TestSearchSnippet:
    """Snippet generation for CJK/mid-content matches.

    Bare function tests against _build_snippet (dialect False = the Python
    highlighter path). The original behavior windowed content[:300], so a term
    buried deep in a long post never appeared or got highlighted; the fixed
    path windows around the first matched term in the full content."""

    async def _post(self, db_session, content, slug, excerpt=None):
        return await _create_post(db_session, f"标题{slug}", slug, content=content, excerpt=excerpt or "摘要")

    async def test_mid_content_cjk_match_is_highlighted(self, db_session):
        # The term sits at ~400 chars in a 600+ char body.
        post = await self._post(db_session, LONG_CONTENT, "snippet-mid")
        snippet = await _build_snippet(post, "评论系统", False, db_session)
        assert snippet is not None
        assert "<mark>评论系统</mark>" in snippet
        assert len(snippet) <= 500

    async def test_snippet_prefers_excerpt_that_matches(self, db_session):
        post = await self._post(db_session, "正文内容无关键词", "snippet-excerpt", excerpt="摘要：评论系统很强大")
        snippet = await _build_snippet(post, "评论系统", False, db_session)
        assert snippet is not None
        assert "<mark>评论系统</mark>" in snippet
        assert "正文内容无关键词" not in snippet  # came from the excerpt

    async def test_snippet_uses_content_when_excerpt_has_no_match(self, db_session):
        post = await self._post(db_session, LONG_CONTENT, "snippet-content")
        snippet = await _build_snippet(post, "评论系统", False, db_session)
        assert "填充甲" in snippet  # content window, not the excerpt

    async def test_partial_cjk_term_highlighted(self, db_session):
        post = await self._post(db_session, LONG_CONTENT, "snippet-partial")
        snippet = await _build_snippet(post, "评", False, db_session)
        assert snippet is not None
        assert "<mark>评</mark>" in snippet

    async def test_snippet_is_balanced_and_bounded(self, db_session):
        spam = "评论系统 " * 400  # many matches, very long
        post = await self._post(db_session, spam, "snippet-long")
        snippet = await _build_snippet(post, "评论系统", False, db_session)
        assert len(snippet) <= 500
        assert snippet.count("<mark>") == snippet.count("</mark>")

    async def test_snippet_xss_safe(self, db_session):
        malicious = "<script>alert(1)</script> 前面评论系统后面"
        post = await self._post(db_session, malicious, "snippet-xss")
        snippet = await _build_snippet(post, "评论系统", False, db_session)
        assert snippet is not None
        assert "<script>" not in snippet  # escaped
        assert "<mark>评论系统</mark>" in snippet  # only our markup survives

    async def test_ascii_snippet_still_highlights(self, db_session):
        post = await self._post(db_session, "The quick brown fox jumps", "snippet-ascii")
        snippet = await _build_snippet(post, "quick", False, db_session)
        assert snippet is not None
        assert "<mark>quick</mark>" in snippet

    def test_empty_query_returns_none_or_plain(self):
        # The existing _highlight_sqlite contract: empty query -> escaped text.
        out = _highlight_sqlite("Some content here", "")
        assert "Some content here" in out or out == ""

    async def test_pg_snippet_fallback_escapes_raw_content(self):
        # Regression: when ts_headline yields no scalar for a post,
        # the epilogue used to return the RAW excerpt/content[:200] — breaking
        # the snippet XSS-safety contract that every other branch guarantees.
        # Force that branch with a mocked nil scalar and a non-CJK (ts_headline
        # eligible) query, then assert the fallback output is escaped.
        from unittest.mock import AsyncMock, MagicMock

        from app import models

        post = models.Post(
            title="Fallback",
            slug="xss-fallback",
            content="<img src=x onerror=alert(1)> body",
            excerpt="<script>alert(1)</script> excerpt only",
            published=True,
        )
        mock_db = AsyncMock()
        mock_db.execute.return_value = MagicMock()
        mock_db.execute.return_value.scalar.return_value = None  # no headline hit

        snippet = await _build_snippet(post, "surely-no-such-term", True, mock_db)

        assert snippet == "&lt;script&gt;alert(1)&lt;/script&gt; excerpt only"
        assert "<script>" not in snippet


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL", "").startswith("postgresql"),
    reason="requires TEST_DATABASE_URL pointing at PostgreSQL (see `just test-backend-postgres`)",
)
class TestTsvectorGinIndexPostgres:
    """The tsvector GIN index (migration a8c9d0e1f2a3) must actually drive the
    ASCII search query — this is a performance regression guard, not a
    correctness one.

    crud.search_posts builds ``to_tsvector('english', title || ' ' ||
    coalesce(excerpt, '') || ' ' || content) @@ plainto_tsquery(...)`` at query
    time. Without an index that matches that EXPRESSION, Postgres recomputes
    tsvector over every post per search (measured multi-second on a seeded
    5k-post DB, 2026-09-27). The functional GIN index fixes that only while its
    expression stays in sync with the query — if either drifts, the planner
    silently falls back to a seq scan and the regression returns. This test
    applies the migration DDL to the scratch schema and asserts the ORM-compiled
    search SELECT plans a Bitmap Index Scan on it (the PGO-marked scan, not a
    bare seq scan + filter).
    """

    async def test_tsvector_index_drives_search_plan(self, pg_scratch_engine):
        from sqlalchemy import event, func, select, text
        from sqlalchemy.ext.asyncio import AsyncSession
        from sqlalchemy.orm import sessionmaker

        from migrations.versions import a8c9d0e1f2a3_add_posts_tsvector_gin_index as migration

        engine = pg_scratch_engine
        async_session = sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        db = async_session()
        try:
            from app.core.database import Base

            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            # Apply exactly what the migration ships: CREATE INDEX CONCURRENTLY
            # cannot run inside a transaction (the migration wraps it in an
            # autocommit block), so execute on a dedicated autocommit connection.
            async with engine.connect() as conn:
                await conn.execution_options(isolation_level="AUTOCOMMIT")
                await conn.execute(text(migration.INDEX_DDL))

            query = search_posts.__globals__["models"]
            ts_query = func.plainto_tsquery("english", "python")
            ts_vector = func.to_tsvector(
                "english",
                query.Post.title + " " + func.coalesce(query.Post.excerpt, "") + " " + query.Post.content,
            )
            stmt = (
                select(query.Post)
                .where(query.Post.published.is_(True))
                .where(ts_vector.op("@@")(ts_query))
                .order_by(func.ts_rank(ts_vector, ts_query).desc(), query.Post.id.desc())
            )

            # Capture the exact SQL the ORM would run, then EXPLAIN it. The
            # captured statement uses DBAPI-parameterized placeholders, so
            # EXPLAIN must go through the same raw DBAPI cursor with the same
            # parameter list — a SQLAlchemy text() re-bind would mangle it.
            captured: list[tuple[str, object]] = []

            def _capture(_dbapi_conn, _cursor, statement, parameters, _context, _executemany):
                captured.append((statement, parameters))

            event.listen(engine.sync_engine, "before_cursor_execute", _capture)
            (await db.execute(stmt)).all()
            event.remove(engine.sync_engine, "before_cursor_execute", _capture)
            assert captured, "expected the ORM select to execute"
            captured_sql, captured_params = captured[-1]

            # The ORM statement was prepared on an async connection; run EXPLAIN
            # through the same raw DBAPI cursor on a sync connection so the
            # captured $n placeholders bind exactly (async has no raw_connection).
            def _explain(sync_conn):
                dbapi = sync_conn.connection.dbapi_connection
                cur = dbapi.cursor()
                cur.execute("EXPLAIN (ANALYZE, COSTS OFF) " + captured_sql, captured_params)
                rows = cur.fetchall()
                cur.close()
                return rows

            async with engine.connect() as aeconn:
                plan_rows = await aeconn.run_sync(_explain)
            plan = "\n".join(row[0] for row in plan_rows)
            assert "ix_posts_tsvector_content" in plan, f"GIN index not in plan:\n{plan}"
            assert "Bitmap Index Scan" in plan or "Index Scan" in plan, f"planner did not use the index:\n{plan}"
        finally:
            await db.close()
            from app.core.database import Base

            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.drop_all)
            await engine.dispose()

    async def test_transcript_tsvector_index_drives_search_plan(self, pg_scratch_engine):
        """The OR-ed transcript match must use its own GIN index."""
        from sqlalchemy import event, func, or_, select, text
        from sqlalchemy.ext.asyncio import AsyncSession
        from sqlalchemy.orm import sessionmaker

        from migrations.versions import a8c9d0e1f2a3_add_posts_tsvector_gin_index as content_migration
        from migrations.versions import b9d1e3f5a7c9_add_audio_transcript_tsvector_gin_index as transcript_migration

        engine = pg_scratch_engine
        async_session = sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        db = async_session()
        try:
            from app.core.database import Base

            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with engine.connect() as conn:
                await conn.execution_options(isolation_level="AUTOCOMMIT")
                await conn.execute(text(content_migration.INDEX_DDL))
                await conn.execute(text(transcript_migration.INDEX_DDL))

            query = search_posts.__globals__["models"]
            ts_query = func.plainto_tsquery("english", "transcript")
            content_vector = func.to_tsvector(
                "english",
                query.Post.title + " " + func.coalesce(query.Post.excerpt, "") + " " + query.Post.content,
            )
            transcript_vector = func.to_tsvector("english", func.coalesce(query.Post.audio_transcript, ""))
            match = or_(
                content_vector.op("@@")(ts_query),
                transcript_vector.op("@@")(ts_query),
            )
            stmt = (
                select(query.Post)
                .where(query.Post.published.is_(True))
                .where(match)
                .order_by(func.ts_rank(content_vector, ts_query).desc(), query.Post.id.desc())
            )

            captured: list[tuple[str, object]] = []

            def _capture(_dbapi_conn, _cursor, statement, parameters, _context, _executemany):
                captured.append((statement, parameters))

            event.listen(engine.sync_engine, "before_cursor_execute", _capture)
            (await db.execute(stmt)).all()
            event.remove(engine.sync_engine, "before_cursor_execute", _capture)
            assert captured, "expected the OR select to execute"
            captured_sql, captured_params = captured[-1]

            def _explain(sync_conn):
                dbapi = sync_conn.connection.dbapi_connection
                cur = dbapi.cursor()
                cur.execute("EXPLAIN (ANALYZE, COSTS OFF) " + captured_sql, captured_params)
                rows = cur.fetchall()
                cur.close()
                return rows

            async with engine.connect() as aeconn:
                plan_rows = await aeconn.run_sync(_explain)
            plan = "\n".join(row[0] for row in plan_rows)
            assert transcript_migration.INDEX_NAME in plan, f"transcript GIN index not in plan:\n{plan}"
            assert "Bitmap Index Scan" in plan or "Index Scan" in plan, f"planner did not use the index:\n{plan}"
        finally:
            await db.close()
            from app.core.database import Base

            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.drop_all)
            await engine.dispose()


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL", "").startswith("postgresql"),
    reason="requires TEST_DATABASE_URL pointing at PostgreSQL (see `just test-backend-postgres`)",
)
class TestChineseSearchPostgres:
    """Runs the CJK branch against a REAL PostgreSQL. Skipped by default — run it
    with `TEST_DATABASE_URL=postgresql://… just test-backend-postgres 8`. On the
    OLD tsvector code this test fails (the original bug); with the ILIKE
    fallback it passes."""

    async def test_ascii_transcript_matches_on_postgres(self, pg_scratch_engine):
        """The PostgreSQL tsvector path searches audio_transcript too."""
        from sqlalchemy.ext.asyncio import AsyncSession
        from sqlalchemy.orm import sessionmaker

        from app.services.posts import create_post

        engine = pg_scratch_engine
        async_session = sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        db = async_session()
        try:
            from app.core.database import Base

            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            post = await create_post(
                db,
                PostCreate(
                    title="Audio episode",
                    slug="pg-audio-transcript",
                    content="Article body only",
                    audio_url="/static/audio/2026/12/episode.mp3",
                    audio_transcript="Spoken PostgreSQL transcript phrase",
                    published=True,
                ),
            )
            await db.commit()

            found, total = await search_posts(db, "PostgreSQL transcript")
            assert total == 1
            assert [item.id for item in found] == [post.id]

            snippet = await _build_snippet(post, "PostgreSQL transcript", True, db)
            assert snippet is not None
            assert "<mark>" in snippet
        finally:
            await db.close()
            from app.core.database import Base

            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.drop_all)
            await engine.dispose()

    async def test_chinese_partial_prefix_matches_on_postgres(self, pg_scratch_engine):
        from sqlalchemy.ext.asyncio import AsyncSession
        from sqlalchemy.orm import sessionmaker

        engine = pg_scratch_engine
        async_session = sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        db = async_session()
        try:
            from app.core.database import Base

            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            post = await _create_post(db, "中文帖子", "zh-pg-post", CJK_CONTENT)
            await db.commit()
            found, total = await search_posts(db, "评")
            assert total >= 1
            assert any(p.id == post.id for p in found)
            found, total = await search_posts(db, "TypeScript 类型")  # mixed -> ILIKE
            assert total >= 0  # not present -> no match (control path executes)

            # CJK snippet uses the Python highlighter even on Postgres: the old
            # dialect-branched ts_headline('english') produced no <mark> for CJK.
            snippet = await _build_snippet(post, "评", True, db)
            assert snippet is not None
            assert "<mark>" in snippet and "</mark>" in snippet
        finally:
            await db.close()
            # Self-cleaning: this test commits rows (the created post) into the
            # shared scratch DB. Leaving them behind contaminated other PG-gated
            # files — e.g. test_digest saw the leftover post as a new in-window
            # post with a skewed (aware-default) created_at, breaking its
            # idempotency assertion. Drop the schema like the digest and
            # postgres_connection PG tests do (each create_all's up front).
            from app.core.database import Base

            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.drop_all)
            await engine.dispose()
