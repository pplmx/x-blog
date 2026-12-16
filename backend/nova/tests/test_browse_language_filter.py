from datetime import datetime
from unittest.mock import patch

from app import models


async def _seed_posts(db_session):
    zh = models.Category(name="Lang Cat")
    tag = models.Tag(name="Lang Tag")
    series = models.Series(title="Lang Series", slug="lang-series", description="d")
    db_session.add_all([zh, tag, series])
    await db_session.flush()

    posts = [
        models.Post(
            title="ZH One",
            slug="zh-one",
            language="zh",
            content="body",
            published=True,
            pinned=True,
            created_at=datetime(2024, 1, 10, 12, 0, 0),
            category_id=zh.id,
            tags=[tag],
            series_id=series.id,
            series_order=1,
        ),
        models.Post(
            title="ZH Two",
            slug="zh-two",
            language="zh",
            content="body",
            published=True,
            pinned=False,
            created_at=datetime(2024, 2, 10, 12, 0, 0),
            category_id=zh.id,
            tags=[tag],
            series_id=series.id,
            series_order=3,
        ),
        models.Post(
            title="ZH Three",
            slug="zh-three",
            language="zh",
            content="body",
            published=True,
            pinned=False,
            created_at=datetime(2024, 3, 10, 12, 0, 0),
            category_id=zh.id,
            tags=[tag],
            series_id=series.id,
            series_order=2,
        ),
        models.Post(
            title="EN One",
            slug="en-one",
            language="en",
            content="body",
            published=True,
            pinned=True,
            created_at=datetime(2024, 4, 10, 12, 0, 0),
            category_id=zh.id,
            tags=[tag],
            series_id=series.id,
            series_order=2,
        ),
    ]
    db_session.add_all(posts)
    await db_session.commit()
    return zh, tag, series


async def test_posts_filter_totals_pagination_order_and_invalid(client, db_session):
    await _seed_posts(db_session)

    all_resp = await client.get("/api/posts")
    assert all_resp.status_code == 200
    all_data = all_resp.json()
    assert all_data["pagination"]["total"] == 4
    assert [p["slug"] for p in all_data["items"]] == ["en-one", "zh-one", "zh-three", "zh-two"]

    zh = await client.get("/api/posts?language=zh&limit=2&page=2")
    assert zh.status_code == 200
    zh_data = zh.json()
    assert zh_data["pagination"] == {"total": 3, "page": 2, "limit": 2, "total_pages": 2}
    assert [p["slug"] for p in zh_data["items"]] == ["zh-two"]
    assert all(p["language"] == "zh" for p in zh_data["items"])

    en = await client.get("/api/posts?language=en")
    assert en.status_code == 200
    en_data = en.json()
    assert en_data["pagination"]["total"] == 1
    assert [p["slug"] for p in en_data["items"]] == ["en-one"]

    assert (await client.get("/api/posts?language=fr")).status_code == 422


async def test_posts_cache_is_isolated_per_language_and_invalidated(client, db_session, auth_headers):
    from app.services import posts as posts_service

    await _seed_posts(db_session)
    with patch.object(posts_service, "get_posts", wraps=posts_service.get_posts) as spy:
        first_zh = await client.get("/api/posts?language=zh&limit=2&page=1")
        first_en = await client.get("/api/posts?language=en&limit=2&page=1")
        second_zh = await client.get("/api/posts?language=zh&limit=2&page=1")
        second_en = await client.get("/api/posts?language=en&limit=2&page=1")

    assert spy.call_count == 2
    assert first_zh.json() == second_zh.json()
    assert first_en.json() == second_en.json()
    assert first_zh.json()["pagination"]["total"] == 3
    assert first_en.json()["pagination"]["total"] == 1
    assert {p["language"] for p in first_zh.json()["items"]} == {"zh"}
    assert {p["language"] for p in first_en.json()["items"]} == {"en"}

    created = await client.post(
        "/api/posts",
        json={
            "title": "ZH New",
            "slug": "zh-new",
            "content": "body",
            "published": True,
            "language": "zh",
        },
        headers=auth_headers,
    )
    assert created.status_code == 201
    refreshed_zh = (await client.get("/api/posts?language=zh")).json()
    assert refreshed_zh["pagination"]["total"] == 4
    assert any(p["slug"] == "zh-new" for p in refreshed_zh["items"])
    assert all(p["language"] == "zh" for p in refreshed_zh["items"])
    refreshed_en = (await client.get("/api/posts?language=en")).json()
    assert refreshed_en["pagination"]["total"] == 1


async def test_archive_filter_counts_and_invalid(client, db_session):
    await _seed_posts(db_session)

    all_buckets = (await client.get("/api/posts/archive")).json()
    assert all_buckets == [
        {"year": 2024, "month": 4, "count": 1},
        {"year": 2024, "month": 3, "count": 1},
        {"year": 2024, "month": 2, "count": 1},
        {"year": 2024, "month": 1, "count": 1},
    ]

    zh_buckets = (await client.get("/api/posts/archive?language=zh")).json()
    assert zh_buckets == [
        {"year": 2024, "month": 3, "count": 1},
        {"year": 2024, "month": 2, "count": 1},
        {"year": 2024, "month": 1, "count": 1},
    ]

    en_buckets = (await client.get("/api/posts/archive?language=en")).json()
    assert en_buckets == [{"year": 2024, "month": 4, "count": 1}]

    assert (await client.get("/api/posts/archive?language=de")).status_code == 422


async def test_category_detail_count_filtered_by_language(client, db_session):
    category, _, _ = await _seed_posts(db_session)

    assert (await client.get(f"/api/categories/{category.id}")).json()["post_count"] == 4
    assert (await client.get(f"/api/categories/{category.id}?language=zh")).json()["post_count"] == 3
    assert (await client.get(f"/api/categories/{category.id}?language=en")).json()["post_count"] == 1
    assert (await client.get(f"/api/categories/{category.id}?language=fr")).status_code == 422


async def test_tag_detail_count_filtered_by_language(client, db_session):
    _, tag, _ = await _seed_posts(db_session)

    assert (await client.get(f"/api/tags/{tag.id}")).json()["post_count"] == 4
    assert (await client.get(f"/api/tags/{tag.id}?language=zh")).json()["post_count"] == 3
    assert (await client.get(f"/api/tags/{tag.id}?language=en")).json()["post_count"] == 1
    assert (await client.get(f"/api/tags/{tag.id}?language=fr")).status_code == 422


async def test_category_and_tag_list_counts_filtered_by_language(client, db_session):
    category, tag, _ = await _seed_posts(db_session)

    for language, expected in ((None, 4), ("zh", 3), ("en", 1)):
        suffix = "" if language is None else f"?language={language}"
        categories = (await client.get(f"/api/categories{suffix}")).json()
        tags = (await client.get(f"/api/tags{suffix}")).json()
        assert next(c for c in categories if c["id"] == category.id)["post_count"] == expected
        assert next(t for t in tags if t["id"] == tag.id)["post_count"] == expected

    assert (await client.get("/api/categories?language=fr")).status_code == 422
    assert (await client.get("/api/tags?language=fr")).status_code == 422


async def test_series_cache_invalidated_per_language_on_post_write(client, db_session, auth_headers):
    _, _, series = await _seed_posts(db_session)

    before = (await client.get(f"/api/series/{series.slug}?language=zh")).json()
    assert before["post_count"] == 3

    created = await client.post(
        "/api/posts",
        json={
            "title": "ZH Series New",
            "slug": "zh-series-new",
            "content": "body",
            "published": True,
            "language": "zh",
            "series_id": series.id,
            "series_order": 4,
        },
        headers=auth_headers,
    )
    assert created.status_code == 201

    after_zh = (await client.get(f"/api/series/{series.slug}?language=zh")).json()
    after_en = (await client.get(f"/api/series/{series.slug}?language=en")).json()
    assert after_zh["post_count"] == 4
    assert [p["slug"] for p in after_zh["posts"]] == ["zh-one", "zh-three", "zh-two", "zh-series-new"]
    assert after_en["post_count"] == 1
    assert [p["slug"] for p in after_en["posts"]] == ["en-one"]


async def test_series_detail_filter_order_cache_and_invalid(client, db_session):
    from app.services import series as series_service

    _, _, series = await _seed_posts(db_session)

    with patch.object(series_service, "get_series_visible_posts", wraps=series_service.get_series_visible_posts) as spy:
        all_detail = (await client.get(f"/api/series/{series.slug}")).json()
        zh_detail = (await client.get(f"/api/series/{series.slug}?language=zh")).json()
        en_detail = (await client.get(f"/api/series/{series.slug}?language=en")).json()
        zh_again = (await client.get(f"/api/series/{series.slug}?language=zh")).json()

    assert spy.call_count == 3
    assert all_detail["post_count"] == 4
    assert zh_detail["post_count"] == 3
    assert en_detail["post_count"] == 1
    assert zh_detail == zh_again
    # Series order is preserved within the filtered language.
    assert [p["slug"] for p in zh_detail["posts"]] == ["zh-one", "zh-three", "zh-two"]
    assert [p["slug"] for p in en_detail["posts"]] == ["en-one"]
    assert (await client.get(f"/api/series/{series.slug}?language=fr")).status_code == 422
