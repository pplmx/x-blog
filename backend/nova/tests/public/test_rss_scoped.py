"""Per-category / per-series RSS feed contract tests.

Scoped feeds reuse the RSS builder: /rss/category/{name}.xml (category has no
slug — unique name is the stable segment) and /rss/series/{slug}.xml. Each
returns only the publicly-visible posts in that scope, a scoped channel title,
and 404 for unknown category/series.
"""

import json

from sqlalchemy import select


async def _category(db, name):
    from app.models import Category

    c = (await db.execute(select(Category).where(Category.name == name))).scalars().first()
    if not c:
        c = Category(name=name)
        db.add(c)
        await db.commit()
        await db.refresh(c)
    return c


_slug_counter = 0


async def _post(db, title, category=None, *, language="zh"):
    from app.schemas import PostCreate
    from app.services.posts import create_post

    global _slug_counter
    _slug_counter += 1
    return await create_post(
        db,
        PostCreate(
            title=title,
            slug=f"scoped-{_slug_counter}",
            content="# Hello\n\nWorld",
            category_id=category.id if category else None,
            language=language,
            published=True,
        ),
    )


async def _series(db, slug="tutorial-series"):
    from app.models import Series

    series = (await db.execute(select(Series).where(Series.slug == slug))).scalars().first()
    if not series:
        series = Series(title="Tutorial Series", slug=slug, description="An ordered set")
        db.add(series)
        await db.commit()
        await db.refresh(series)
    return series


class TestCategoryFeed:
    async def test_returns_only_category_posts_and_scoped_title(self, client, db_session):
        ai = await _category(db_session, "AI")
        dev = await _category(db_session, "DevOps")
        ai1 = await _post(db_session, "AI One", category=ai)
        ai2 = await _post(db_session, "AI Two", category=ai)
        await _post(db_session, "Dev Post", category=dev)

        resp = await client.get("/rss/category/AI.xml")
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("application/rss+xml")
        body = resp.text
        assert "AI —" in body  # scoped channel title
        assert f"<![CDATA[{ai1.title}]]>" in body
        assert f"<![CDATA[{ai2.title}]]>" in body
        assert "<![CDATA[Dev Post]]>" not in body

    async def test_unknown_category_404(self, client):
        assert (await client.get("/rss/category/nope.xml")).status_code == 404

    async def test_url_encoded_category_name(self, client, db_session):
        await _category(db_session, "Deep Dive")
        resp = await client.get("/rss/category/Deep%20Dive.xml")
        assert resp.status_code == 200, resp.text

    async def test_language_filter_declares_metadata_and_self_link(self, client, db_session):
        cat = await _category(db_session, "Bilingual")
        zh = await _post(db_session, "Bilingual ZH", category=cat, language="zh")
        en = await _post(db_session, "Bilingual EN", category=cat, language="en")

        mixed = await client.get("/rss/category/Bilingual.xml")
        assert mixed.status_code == 200, mixed.text
        assert "Bilingual ZH" in mixed.text and "Bilingual EN" in mixed.text
        assert "<language>" not in mixed.text
        assert "lang=" not in mixed.text

        en_resp = await client.get("/rss/category/Bilingual.xml?lang=en")
        assert en_resp.status_code == 200, en_resp.text
        assert f"<![CDATA[{en.title}]]>" in en_resp.text
        assert f"<![CDATA[{zh.title}]]>" not in en_resp.text
        assert "<language>en</language>" in en_resp.text
        assert 'href="http://localhost:3000/rss/category/Bilingual.xml?lang=en"' in en_resp.text

    async def test_invalid_language_returns_422(self, client, db_session):
        await _category(db_session, "InvalidLang")
        resp = await client.get("/rss/category/InvalidLang.xml?lang=fr")
        assert resp.status_code == 422

    async def test_json_feed_matches_scope_headers_and_conditional_get(self, client, db_session):
        ai = await _category(db_session, "JSON AI")
        dev = await _category(db_session, "JSON DevOps")
        en = await _post(db_session, "JSON AI EN", category=ai, language="en")
        zh = await _post(db_session, "JSON AI ZH", category=ai, language="zh")
        await _post(db_session, "JSON Dev", category=dev, language="en")

        resp = await client.get("/rss/category/JSON%20AI.json?lang=en&full=false")
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("application/feed+json")
        payload = json.loads(resp.text)
        assert payload["version"] == "https://jsonfeed.org/version/1.1"
        assert payload["title"].startswith("JSON AI — ")
        assert payload["feed_url"] == "http://localhost:3000/rss/category/JSON%20AI.json?lang=en&full=false"
        assert payload["language"] == "en"
        assert [item["title"] for item in payload["items"]] == [en.title]
        assert "content_text" in payload["items"][0]
        assert zh.title not in resp.text

        etag = resp.headers["etag"]
        cached = await client.get(
            "/rss/category/JSON%20AI.json?lang=en&full=false",
            headers={"If-None-Match": etag},
        )
        assert cached.status_code == 304

        assert (await client.get("/rss/category/Missing.json")).status_code == 404
        assert (await client.get("/rss/category/JSON%20AI.json?lang=fr")).status_code == 422


class TestSeriesFeed:
    async def test_returns_only_series_posts_and_scoped_title(self, client, db_session):
        series = await _series(db_session)
        s1 = await _post(db_session, "Part One")
        s2 = await _post(db_session, "Part Two")
        outside = await _post(db_session, "Outside")
        await _add_to_series(db_session, s1, series, 0)
        await _add_to_series(db_session, s2, series, 1)

        resp = await client.get("/rss/series/tutorial-series.xml")
        assert resp.status_code == 200, resp.text
        body = resp.text
        assert "Tutorial Series —" in body
        assert f"<![CDATA[{s1.title}]]>" in body
        assert f"<![CDATA[{s2.title}]]>" in body
        assert f"<![CDATA[{outside.title}]]>" not in body

    async def test_unknown_series_404(self, client):
        assert (await client.get("/rss/series/nope.xml")).status_code == 404

    async def test_language_filter_preserves_series_order_and_self_link(self, client, db_session):
        series = await _series(db_session, "lang-series")
        s_en1 = await _post(db_session, "EN One", language="en")
        s_zh = await _post(db_session, "ZH Two", language="zh")
        s_en3 = await _post(db_session, "EN Three", language="en")
        await _add_to_series(db_session, s_en1, series, 0)
        await _add_to_series(db_session, s_zh, series, 1)
        await _add_to_series(db_session, s_en3, series, 2)

        mixed = await client.get("/rss/series/lang-series.xml")
        assert mixed.status_code == 200, mixed.text
        assert s_en1.title in mixed.text and s_zh.title in mixed.text and s_en3.title in mixed.text
        assert "<language>" not in mixed.text

        en = await client.get("/rss/series/lang-series.xml?lang=en")
        assert en.status_code == 200, en.text
        assert s_en1.title in en.text and s_en3.title in en.text
        assert s_zh.title not in en.text
        # Series order (not recency) is preserved within the language subset.
        assert en.text.index(s_en1.title) < en.text.index(s_en3.title)
        assert "<language>en</language>" in en.text
        assert 'href="http://localhost:3000/rss/series/lang-series.xml?lang=en"' in en.text

    async def test_invalid_language_returns_422(self, client, db_session):
        await _series(db_session, "invalid-lang-series")
        resp = await client.get("/rss/series/invalid-lang-series.xml?lang=fr")
        assert resp.status_code == 422

    async def test_json_feed_preserves_series_order_and_language(self, client, db_session):
        series = await _series(db_session, "json-series")
        first = await _post(db_session, "JSON Part One", language="en")
        skipped = await _post(db_session, "JSON Part ZH", language="zh")
        second = await _post(db_session, "JSON Part Two", language="en")
        await _add_to_series(db_session, first, series, 0)
        await _add_to_series(db_session, skipped, series, 1)
        await _add_to_series(db_session, second, series, 2)

        resp = await client.get("/rss/series/json-series.json?lang=en")
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("application/feed+json")
        payload = json.loads(resp.text)
        assert payload["feed_url"] == "http://localhost:3000/rss/series/json-series.json?lang=en"
        assert [item["title"] for item in payload["items"]] == [first.title, second.title]
        assert skipped.title not in resp.text
        assert (await client.get("/rss/series/missing-series.json")).status_code == 404


class TestAuthorFeed:
    async def test_language_filter_declares_metadata_and_self_link(self, client, db_session):
        from app import auth, models

        author = auth.User(username="lang-feed-author", password="x", role="editor")
        author.display_name = "Lang Feed Author"
        db_session.add(author)
        await db_session.flush()
        db_session.add_all(
            [
                models.Post(
                    title="Author ZH",
                    slug="author-feed-zh",
                    content="body",
                    excerpt="zh",
                    published=True,
                    language="zh",
                    author_id=author.id,
                ),
                models.Post(
                    title="Author EN",
                    slug="author-feed-en",
                    content="body",
                    excerpt="en",
                    published=True,
                    language="en",
                    author_id=author.id,
                ),
            ]
        )
        await db_session.commit()

        mixed = await client.get(f"/rss/authors/{author.id}.xml")
        assert mixed.status_code == 200, mixed.text
        assert "Author ZH" in mixed.text and "Author EN" in mixed.text
        assert "<language>" not in mixed.text

        zh = await client.get(f"/rss/authors/{author.id}.xml?lang=zh")
        assert zh.status_code == 200, zh.text
        assert "Author ZH" in zh.text and "Author EN" not in zh.text
        assert "<language>zh</language>" in zh.text
        assert f'href="http://localhost:3000/rss/authors/{author.id}.xml?lang=zh"' in zh.text

    async def test_invalid_language_returns_422(self, client):
        resp = await client.get("/rss/authors/1.xml?lang=fr")
        assert resp.status_code == 422

    async def test_json_feed_returns_only_public_author_posts(self, client, db_session):
        from app import auth, models

        author = auth.User(username="json-feed-author", password="x", role="editor")
        author.display_name = "JSON Feed Author"
        db_session.add(author)
        await db_session.flush()
        db_session.add_all(
            [
                models.Post(
                    title="JSON Author EN",
                    slug="json-author-en",
                    content="body",
                    excerpt="en",
                    published=True,
                    language="en",
                    author_id=author.id,
                ),
                models.Post(
                    title="JSON Author ZH",
                    slug="json-author-zh",
                    content="body",
                    excerpt="zh",
                    published=True,
                    language="zh",
                    author_id=author.id,
                ),
            ]
        )
        await db_session.commit()

        resp = await client.get(f"/rss/authors/{author.id}.json?lang=en")
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("application/feed+json")
        payload = json.loads(resp.text)
        assert payload["feed_url"] == f"http://localhost:3000/rss/authors/{author.id}.json?lang=en"
        assert [item["title"] for item in payload["items"]] == ["JSON Author EN"]
        assert "JSON Author ZH" not in resp.text
        assert (await client.get("/rss/authors/999999.json")).status_code == 404


async def test_category_feed_cache_isolated_and_invalidated_on_language_change(client, auth_headers):
    cat = await client.post(
        "/api/categories", json={"name": "Cache Category", "slug": "cache-category"}, headers=auth_headers
    )
    assert cat.status_code == 201
    cat_id = cat.json()["id"]
    zh_post = await client.post(
        "/api/posts",
        json={
            "title": "Scoped Cache ZH",
            "slug": "scoped-cache-zh",
            "content": "body",
            "published": True,
            "category_id": cat_id,
            "language": "zh",
        },
        headers=auth_headers,
    )
    assert zh_post.status_code == 201, zh_post.text
    zh_post_id = zh_post.json()["id"]
    en_post = await client.post(
        "/api/posts",
        json={
            "title": "Scoped Cache EN",
            "slug": "scoped-cache-en",
            "content": "body",
            "published": True,
            "category_id": cat_id,
            "language": "en",
        },
        headers=auth_headers,
    )
    assert en_post.status_code == 201, en_post.text

    url = "/rss/category/Cache%20Category.xml"
    zh_first = await client.get(f"{url}?lang=zh")
    en_first = await client.get(f"{url}?lang=en")
    assert zh_first.status_code == 200 and en_first.status_code == 200
    assert "Scoped Cache ZH" in zh_first.text and "Scoped Cache EN" not in zh_first.text
    assert "Scoped Cache EN" in en_first.text and "Scoped Cache ZH" not in en_first.text
    assert 'href="http://localhost:3000/rss/category/Cache%20Category.xml?lang=zh"' in zh_first.text
    assert 'href="http://localhost:3000/rss/category/Cache%20Category.xml?lang=en"' in en_first.text

    zh_etag = zh_first.headers["etag"]
    en_etag = en_first.headers["etag"]
    assert zh_etag != en_etag
    cross = await client.get(f"{url}?lang=en", headers={"If-None-Match": zh_etag})
    assert cross.status_code == 200
    same = await client.get(f"{url}?lang=en", headers={"If-None-Match": en_etag})
    assert same.status_code == 304

    updated = await client.put(
        f"/api/admin/posts/{zh_post_id}",
        json={"language": "en"},
        headers=auth_headers,
    )
    assert updated.status_code == 200, updated.text
    zh_after = await client.get(f"{url}?lang=zh")
    en_after = await client.get(f"{url}?lang=en")
    assert "Scoped Cache ZH" not in zh_after.text
    assert "Scoped Cache ZH" in en_after.text


async def _add_to_series(db, post, series, order):
    post.series_id = series.id
    post.series_order = order
    await db.commit()
    await db.refresh(post)
