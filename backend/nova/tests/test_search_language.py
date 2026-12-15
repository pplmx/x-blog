"""Language-aware search filtering tests.

Every public search surface — posts (/api/search), combined (/api/search/all),
comments (/api/search/comments), and suggestions (/api/search/suggest) — takes
an optional ``language=zh|en`` filter. Omitted returns all languages; invalid
values are a 422. Counts, pagination, per-type post results, and suggestion
vocabulary are all computed from the filtered set so another language never
leaks through.
"""

import os

import pytest

from app import models, schemas
from app.repositories import create_post

SEARCH = "/api/search"
ALL = "/api/search/all"
COMMENTS = "/api/search/comments"
SUGGEST = "/api/search/suggest"


async def _post(
    db_session,
    slug: str,
    *,
    title: str,
    content: str = "body",
    language: str = "zh",
    published: bool = True,
    category=None,
    tags=None,
):
    post = await create_post(
        db_session,
        schemas.PostCreate(
            title=title,
            slug=slug,
            content=content,
            language=language,
            published=published,
        ),
    )
    if category is not None:
        post.category = category
    if tags:
        post.tags = tags
    await db_session.flush()
    return post


def _comment(db_session, post, content: str) -> models.Comment:
    row = models.Comment(
        post_id=post.id,
        nickname="Reader",
        email="reader@example.com",
        content=content,
        is_approved=True,
    )
    db_session.add(row)
    return row


class TestPostSearchLanguage:
    async def test_language_filters_results_and_total(self, client, db_session):
        await _post(db_session, "lang-zh", title="shared-token 中文", language="zh")
        await _post(db_session, "lang-en", title="shared-token English", language="en")

        all_resp = await client.get(SEARCH, params={"q": "shared-token"})
        assert all_resp.status_code == 200, all_resp.text
        assert {item["slug"] for item in all_resp.json()["items"]} == {"lang-zh", "lang-en"}
        assert all_resp.json()["pagination"]["total"] == 2

        zh = await client.get(SEARCH, params={"q": "shared-token", "language": "zh"})
        assert zh.status_code == 200, zh.text
        assert [item["slug"] for item in zh.json()["items"]] == ["lang-zh"]
        assert zh.json()["items"][0]["language"] == "zh"
        assert zh.json()["pagination"]["total"] == 1
        assert zh.json()["pagination"]["total_pages"] == 1

        en = await client.get(SEARCH, params={"q": "shared-token", "language": "en"})
        assert en.status_code == 200, en.text
        assert [item["slug"] for item in en.json()["items"]] == ["lang-en"]
        assert en.json()["items"][0]["language"] == "en"
        assert en.json()["pagination"]["total"] == 1

    async def test_filtered_pagination_counts_only_selected_language(self, client, db_session):
        for i in range(3):
            await _post(db_session, f"page-en-{i}", title=f"paged-token en {i}", language="en")
        await _post(db_session, "page-zh", title="paged-token zh", language="zh")

        first = await client.get(SEARCH, params={"q": "paged-token", "language": "en", "limit": 1})
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["pagination"] == {"page": 1, "limit": 1, "total": 3, "total_pages": 3}
        assert body["items"][0]["language"] == "en"

        second = await client.get(SEARCH, params={"q": "paged-token", "language": "en", "limit": 1, "page": 2})
        assert second.status_code == 200, second.text
        assert second.json()["pagination"]["total"] == 3
        assert second.json()["pagination"]["page"] == 2
        assert second.json()["items"][0]["language"] == "en"

        zh = await client.get(SEARCH, params={"q": "paged-token", "language": "zh", "limit": 1})
        assert zh.json()["pagination"]["total"] == 1
        assert zh.json()["pagination"]["total_pages"] == 1

    async def test_invalid_language_is_422(self, client):
        for path in (SEARCH, ALL, COMMENTS, SUGGEST):
            resp = await client.get(path, params={"q": "anything", "language": "fr"})
            assert resp.status_code == 422, (path, resp.text)

    async def test_cjk_exact_route_total_is_language_scoped(self, db_session):
        from app.repositories import search_posts

        zh = await _post(db_session, "cjk-zh", title="中文", content="评论系统", language="zh")
        en = await _post(db_session, "cjk-en", title="English", content="评论系统", language="en")
        db_session.add(models.SearchIndexState(id=1, ready=True))
        await db_session.commit()

        found, total = await search_posts(db_session, "评论系统", language="en")
        assert total == 1
        assert {post.id for post in found} == {en.id}
        assert zh.id not in {post.id for post in found}

    async def test_cache_key_separates_languages(self, client, db_session, monkeypatch):
        from app.routers import search as search_router

        await _post(db_session, "cache-zh", title="cache-lang-token 中文", language="zh")
        await _post(db_session, "cache-en", title="cache-lang-token English", language="en")

        original = search_router.search_posts
        calls = 0

        async def counted(*args, **kwargs):
            nonlocal calls
            calls += 1
            return await original(*args, **kwargs)

        monkeypatch.setattr(search_router, "search_posts", counted)

        en = await client.get(SEARCH, params={"q": "cache-lang-token", "language": "en"})
        zh = await client.get(SEARCH, params={"q": "cache-lang-token", "language": "zh"})
        en_again = await client.get(SEARCH, params={"q": "cache-lang-token", "language": "en"})
        assert en.status_code == zh.status_code == en_again.status_code == 200
        assert [i["slug"] for i in en.json()["items"]] == ["cache-en"]
        assert [i["slug"] for i in zh.json()["items"]] == ["cache-zh"]
        assert en_again.json() == en.json()
        assert calls == 2


class TestCombinedSearchLanguage:
    async def test_posts_are_filtered_and_total_matches_filtered_set(self, client, db_session):
        await _post(db_session, "all-zh", title="combined-token 中文", language="zh")
        await _post(db_session, "all-en", title="combined-token English", language="en")
        page = models.Page(
            slug="combined-page",
            title="Combined Page",
            content="combined-token page body",
            published=True,
        )
        db_session.add(page)
        await db_session.flush()

        resp = await client.get(ALL, params={"q": "combined-token", "language": "en"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        post_hits = [item for item in body["items"] if item["type"] == "post"]
        page_hits = [item for item in body["items"] if item["type"] == "page"]
        assert [item["slug"] for item in post_hits] == ["all-en"]
        assert len(page_hits) == 1
        # 1 en post + 1 language-neutral page; the zh post is absent from both
        # items and the pagination total.
        assert body["pagination"]["total"] == 2


class TestCommentSearchLanguage:
    async def test_comments_filtered_by_parent_post_language(self, client, db_session):
        zh_post = await _post(db_session, "comment-zh", title="zh post", language="zh")
        en_post = await _post(db_session, "comment-en", title="en post", language="en")
        _comment(db_session, zh_post, "comment-lang-token 中文评论")
        _comment(db_session, en_post, "comment-lang-token English comment")
        await db_session.flush()

        resp = await client.get(COMMENTS, params={"q": "comment-lang-token", "language": "en"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["pagination"]["total"] == 1
        assert len(body["items"]) == 1
        assert body["items"][0]["post"]["slug"] == "comment-en"

        zh = await client.get(COMMENTS, params={"q": "comment-lang-token", "language": "zh"})
        assert zh.json()["pagination"]["total"] == 1
        assert zh.json()["items"][0]["post"]["slug"] == "comment-zh"


class TestSuggestLanguage:
    async def test_titles_never_leak_from_another_language(self, client, db_session):
        await _post(
            db_session,
            "suggest-zh",
            title="Vuex Store Guide",
            content="Vuex Store Guide body",
            language="zh",
        )
        await _post(
            db_session,
            "suggest-en",
            title="React Store Guide",
            content="React Store Guide body",
            language="en",
        )

        en = await client.get(SUGGEST, params={"q": "Vuex Store Guid", "language": "en"})
        assert en.status_code == 200, en.text
        assert all(s["text"] != "Vuex Store Guide" for s in en.json()["suggestions"])

        zh = await client.get(SUGGEST, params={"q": "Vuex Store Guid", "language": "zh"})
        assert zh.status_code == 200, zh.text
        assert any(s["text"] == "Vuex Store Guide" for s in zh.json()["suggestions"])

    async def test_taxonomy_hit_counts_are_language_scoped(self, client, db_session):
        tag = models.Tag(name="LangPython")
        category = models.Category(name="LangTech")
        db_session.add_all([tag, category])
        await db_session.flush()
        await _post(
            db_session,
            "tax-zh",
            title="中文文章",
            content="body",
            language="zh",
            category=category,
            tags=[tag],
        )
        await _post(
            db_session,
            "tax-en",
            title="English article",
            content="body",
            language="en",
            category=category,
            tags=[tag],
        )

        unfiltered = await client.get(SUGGEST, params={"q": "LangPythn"})
        assert unfiltered.status_code == 200, unfiltered.text
        tag_hit = next(s for s in unfiltered.json()["suggestions"] if s["text"] == "LangPython")
        assert tag_hit["hits"] == 2

        en = await client.get(SUGGEST, params={"q": "LangPythn", "language": "en"})
        assert en.status_code == 200, en.text
        tag_hit_en = next(s for s in en.json()["suggestions"] if s["text"] == "LangPython")
        assert tag_hit_en["hits"] == 1

        zh = await client.get(SUGGEST, params={"q": "LangPythn", "language": "zh"})
        assert zh.status_code == 200, zh.text
        tag_hit_zh = next(s for s in zh.json()["suggestions"] if s["text"] == "LangPython")
        assert tag_hit_zh["hits"] == 1


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL", "").startswith("postgresql"),
    reason="requires TEST_DATABASE_URL pointing at PostgreSQL (see `just test-backend-postgres`)",
)
class TestSearchLanguagePostgres:
    """Explicit PostgreSQL check of the tsvector search path + suggestions.

    The default test client also runs against PostgreSQL when TEST_DATABASE_URL
    is set; this scratch-engine test exercises the ASCII tsvector branch
    directly on real PostgreSQL and cleans up after itself.
    """

    async def test_filtered_tsvector_search_and_suggestions_on_postgres(self, pg_scratch_engine):
        from sqlalchemy.ext.asyncio import AsyncSession
        from sqlalchemy.orm import sessionmaker

        from app.database import Base
        from app.suggest import suggest_terms

        engine = pg_scratch_engine
        async_session = sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        db = async_session()
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            zh = await _post(
                db,
                "pg-lang-zh",
                title="postgreslangtoken 中文",
                content="postgreslangtoken body",
                language="zh",
            )
            en = await _post(
                db,
                "pg-lang-en",
                title="postgreslangtoken English",
                content="postgreslangtoken body",
                language="en",
            )
            await _post(
                db,
                "pg-suggest-zh",
                title="Python Guidebook",
                content="Python Guidebook body",
                language="zh",
            )
            await _post(
                db,
                "pg-suggest-en",
                title="Rust Guidebook",
                content="Rust Guidebook body",
                language="en",
            )
            await db.commit()

            from app.repositories import search_posts

            found, total = await search_posts(db, "postgreslangtoken", language="en")
            assert total == 1
            assert [p.id for p in found] == [en.id]
            assert zh.id not in {p.id for p in found}

            found_all, total_all = await search_posts(db, "postgreslangtoken")
            assert total_all == 2
            assert {p.id for p in found_all} == {zh.id, en.id}

            en_suggestions = await suggest_terms(db, "Python Guideboo", language="en")
            assert all(s["text"] != "Python Guidebook" for s in en_suggestions)
            zh_suggestions = await suggest_terms(db, "Python Guideboo", language="zh")
            assert any(s["text"] == "Python Guidebook" for s in zh_suggestions)
        finally:
            await db.close()
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.drop_all)
            await engine.dispose()
