"""Post lifecycle contract tests.

Covers the single shared transition contract across the admin editor (single
create/update), bulk status, Markdown import, backup restore, revision restore,
translation changes, preview links, and delete: publish_at normalization,
visibility on every public read surface, drafting preservation, preview
revocation, cache invalidation (local + cross-worker message), and exactly-once
publish fan-out.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app import models
from app.infra import cache as cache_module
from app.infra import shared_cache

MD = "text/markdown"


def _admin_headers(auth_headers: dict) -> dict:
    return {**auth_headers, "Content-Type": "application/json"}


async def _fixtures(client, auth_headers) -> dict:
    category = await client.post(
        "/api/admin/categories",
        json={"name": "Lifecycle Cat"},
        headers=_admin_headers(auth_headers),
    )
    assert category.status_code in (200, 201), category.text
    tag = await client.post(
        "/api/tags",
        json={"name": "LifecycleTag"},
        headers=_admin_headers(auth_headers),
    )
    assert tag.status_code in (200, 201), tag.text
    series = await client.post(
        "/api/series",
        json={"title": "Lifecycle Series", "slug": "lifecycle-series", "description": "d"},
        headers=_admin_headers(auth_headers),
    )
    assert series.status_code == 201, series.text
    return {
        "category_id": category.json()["id"],
        "category_name": "Lifecycle Cat",
        "tag_id": tag.json()["id"],
        "tag_name": "LifecycleTag",
        "series_id": series.json()["id"],
        "series_slug": "lifecycle-series",
    }


async def _create_post(client, auth_headers, slug: str, **overrides) -> dict:
    payload = {
        "title": f"Title {slug}",
        "slug": slug,
        "content": f"# {slug}\n\nbody unique-{slug}",
        "published": False,
        **overrides,
    }
    response = await client.post(
        "/api/admin/posts",
        json=payload,
        headers=_admin_headers(auth_headers),
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _admin_detail(client, auth_headers, post_id: int) -> dict:
    response = await client.get(f"/api/admin/posts/{post_id}", headers=auth_headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _mint_preview(client, auth_headers, post_id: int) -> dict:
    response = await client.post(f"/api/admin/posts/{post_id}/preview-link", headers=auth_headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _warm_public_caches(client, *, query: str = "unique") -> None:
    for path in (
        "/api/posts?limit=100",
        f"/api/search?q={query}&limit=50",
        "/rss/feed.xml",
        "/sitemap.xml",
        "/api/categories",
        "/api/tags",
        "/api/series/lifecycle-series",
    ):
        response = await client.get(path)
        assert response.status_code == 200, (path, response.text)


def _public_slugs(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["slug"] for item in response.json()["items"]]


async def _list_slugs(client) -> list[str]:
    return _public_slugs(await client.get("/api/posts", params={"limit": 100}))


async def _search_slugs(client, query: str) -> list[str]:
    return _public_slugs(await client.get("/api/search", params={"q": query, "limit": 50}))


async def _assert_public_surfaces(client, slug: str, *, present: bool, query: str | None = None) -> None:
    search_query = query or f"unique-{slug}"
    list_slugs = await _list_slugs(client)
    assert (slug in list_slugs) is present
    assert list_slugs.count(slug) <= 1
    search_slugs = await _search_slugs(client, search_query)
    assert (slug in search_slugs) is present
    assert search_slugs.count(slug) <= 1
    rss = (await client.get("/rss/feed.xml")).text
    assert (f"/posts/{slug}</guid>" in rss) is present
    assert rss.count(f"/posts/{slug}</guid>") <= 1
    sitemap = (await client.get("/sitemap.xml")).text
    assert (f"/posts/{slug}</loc>" in sitemap) is present
    assert sitemap.count(f"/posts/{slug}</loc>") <= 1
    detail = await client.get(f"/api/posts/{slug}")
    assert detail.status_code == (200 if present else 404)


async def test_single_edit_publish_stamps_publish_at_revokes_preview_and_updates_public_reads(client, auth_headers):
    fx = await _fixtures(client, auth_headers)
    future = (datetime.now(UTC).replace(tzinfo=None) + timedelta(days=3)).isoformat()
    created = await _create_post(
        client,
        auth_headers,
        "single-publish",
        publish_at=future,
        content="keep single body unique-single-publish",
        category_id=fx["category_id"],
        series_id=fx["series_id"],
        tags=[fx["tag_name"]],
    )
    post_id = created["id"]
    preview = await _mint_preview(client, auth_headers, post_id)
    assert (await client.get(f"/api/preview/posts/{preview['token']}")).status_code == 200

    await _warm_public_caches(client, query="unique-single-publish")
    updated = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"published": True},
        headers=_admin_headers(auth_headers),
    )
    assert updated.status_code == 200, updated.text

    detail = await _admin_detail(client, auth_headers, post_id)
    assert detail["published"] is True
    assert detail["publish_at"] is not None
    stamped = datetime.fromisoformat(detail["publish_at"].replace("Z", "+00:00")).replace(tzinfo=None)
    assert stamped <= datetime.now(UTC).replace(tzinfo=None)
    assert stamped != datetime.fromisoformat(future)
    assert detail["content"] == "keep single body unique-single-publish"
    assert detail["category_id"] == fx["category_id"]
    assert detail["series_id"] == fx["series_id"]
    assert detail["tag_ids"] == [fx["tag_id"]]

    # Preview died with the status transition and is no longer listed.
    assert (await client.get(f"/api/preview/posts/{preview['token']}")).status_code == 404
    assert (await client.get(f"/api/admin/posts/{post_id}/preview-links", headers=auth_headers)).json()["items"] == []

    await _assert_public_surfaces(client, "single-publish", present=True)
    series_detail = (await client.get(f"/api/series/{fx['series_slug']}")).json()
    assert [p["slug"] for p in series_detail["posts"]] == ["single-publish"]
    cats = (await client.get("/api/categories")).json()
    lifetime_cat = next(c for c in cats if c["id"] == fx["category_id"])
    assert lifetime_cat["post_count"] == 1


async def test_bulk_publish_and_draft_have_same_timestamp_and_preserve_post(client, auth_headers):
    fx = await _fixtures(client, auth_headers)
    future = (datetime.now(UTC).replace(tzinfo=None) + timedelta(days=2)).isoformat()
    draft_id = (
        await _create_post(
            client,
            auth_headers,
            "bulk-draft-life",
            content="draft preserves unique-bulk-draft-life",
            category_id=fx["category_id"],
            tags=[fx["tag_name"]],
        )
    )["id"]
    scheduled_id = (
        await _create_post(
            client,
            auth_headers,
            "bulk-sched-life",
            published=True,
            publish_at=future,
            content="scheduled keeps unique-bulk-sched-life",
            series_id=fx["series_id"],
        )
    )["id"]
    draft_preview = await _mint_preview(client, auth_headers, draft_id)

    await _warm_public_caches(client, query="unique-bulk")
    response = await client.post(
        "/api/admin/posts/bulk/status",
        json={"ids": [draft_id, scheduled_id], "status": "published"},
        headers=_admin_headers(auth_headers),
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 2, "published": 2, "drafted": 0}

    now = datetime.now(UTC).replace(tzinfo=None)
    for post_id in (draft_id, scheduled_id):
        detail = await _admin_detail(client, auth_headers, post_id)
        assert detail["published"] is True
        assert detail["publish_at"] is not None
        stamp = datetime.fromisoformat(detail["publish_at"].replace("Z", "+00:00")).replace(tzinfo=None)
        assert stamp <= now
        await _assert_public_surfaces(client, detail["slug"], present=True)
    assert (await client.get(f"/api/preview/posts/{draft_preview['token']}")).status_code == 404

    stamped_scheduled = (await _admin_detail(client, auth_headers, scheduled_id))["publish_at"]
    # Drafting preserves content, taxonomy/series and stored publish date.
    drafted = await client.post(
        "/api/admin/posts/bulk/status",
        json={"ids": [draft_id, scheduled_id], "status": "draft"},
        headers=_admin_headers(auth_headers),
    )
    assert drafted.status_code == 200, drafted.text
    assert drafted.json() == {"updated": 2, "published": 0, "drafted": 2}
    draft_detail = await _admin_detail(client, auth_headers, draft_id)
    assert draft_detail["published"] is False
    assert draft_detail["content"] == "draft preserves unique-bulk-draft-life"
    assert draft_detail["category_id"] == fx["category_id"]
    assert draft_detail["tag_ids"] == [fx["tag_id"]]
    sched_detail = await _admin_detail(client, auth_headers, scheduled_id)
    assert sched_detail["published"] is False
    assert sched_detail["publish_at"] == stamped_scheduled
    assert sched_detail["series_id"] == fx["series_id"]
    await _assert_public_surfaces(client, "bulk-draft-life", present=False)
    await _assert_public_surfaces(client, "bulk-sched-life", present=False)


async def test_markdown_import_creates_draft_and_later_publish_updates_public_reads(client, auth_headers):
    fx = await _fixtures(client, auth_headers)
    await _warm_public_caches(client, query="unique-import-life")
    text = "\n".join(
        [
            "---",
            'title: "Imported Lifecycle"',
            'slug: "import-life"',
            "status: published",
            'published_at: "2026-01-02T03:04:05+00:00"',
            f'category: "{fx["category_name"]}"',
            f'tags: ["{fx["tag_name"]}"]',
            f'series: "{fx["series_slug"]}"',
            "---",
            "# Imported unique-import-life",
            "",
        ]
    )
    imported = await client.post(
        "/api/admin/posts/import",
        files={"file": ("import.md", text.encode(), MD)},
        headers=auth_headers,
    )
    assert imported.status_code == 201, imported.text
    post_id = imported.json()["id"]
    detail = await _admin_detail(client, auth_headers, post_id)
    assert detail["published"] is False
    assert detail["publish_at"] is None
    assert detail["content"] == "# Imported unique-import-life\n"
    assert detail["category_id"] == fx["category_id"]
    assert detail["series_id"] == fx["series_id"]
    assert detail["tag_ids"] == [fx["tag_id"]]
    await _assert_public_surfaces(client, "import-life", present=False)
    assert (await client.get("/api/series/lifecycle-series")).json()["posts"] == []

    preview = await _mint_preview(client, auth_headers, post_id)
    publish = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"published": True},
        headers=_admin_headers(auth_headers),
    )
    assert publish.status_code == 200, publish.text
    await _assert_public_surfaces(client, "import-life", present=True)
    assert (await client.get(f"/api/preview/posts/{preview['token']}")).status_code == 404


async def test_backup_restore_publish_stamps_and_drafting_hides_and_preserves_fields(client, auth_headers):
    fx = await _fixtures(client, auth_headers)
    future = (datetime.now(UTC).replace(tzinfo=None) + timedelta(days=2)).isoformat()
    post_id = (
        await _create_post(
            client,
            auth_headers,
            "restore-life",
            published=False,
            publish_at=future,
            content="before restore unique-restore-life",
            category_id=fx["category_id"],
            tags=[fx["tag_name"]],
        )
    )["id"]
    preview = await _mint_preview(client, auth_headers, post_id)
    await _warm_public_caches(client, query="unique-restore-life")

    publish_payload = {
        "format": "x-blog-backup",
        "version": 2,
        "categories": [{"name": fx["category_name"]}],
        "tags": [{"name": fx["tag_name"]}],
        "series": [{"title": "Lifecycle Series", "slug": fx["series_slug"], "description": "d"}],
        "posts": [
            {
                "slug": "restore-life",
                "title": "Restored Published",
                "language": "zh",
                "content": "restored content unique-restore-life",
                "published": True,
                "category": fx["category_name"],
                "tags": [fx["tag_name"]],
                "series": fx["series_slug"],
                "series_order": 1,
            }
        ],
    }
    restored = await client.post(
        "/api/admin/backup/restore",
        json=publish_payload,
        headers=_admin_headers(auth_headers),
    )
    assert restored.status_code == 200, restored.text
    detail = await _admin_detail(client, auth_headers, post_id)
    assert detail["published"] is True
    assert detail["publish_at"] is not None
    stamp = datetime.fromisoformat(detail["publish_at"].replace("Z", "+00:00")).replace(tzinfo=None)
    assert stamp <= datetime.now(UTC).replace(tzinfo=None)
    assert stamp != datetime.fromisoformat(future)
    assert detail["content"] == "restored content unique-restore-life"
    assert detail["category_id"] == fx["category_id"]
    assert detail["series_id"] == fx["series_id"]
    assert detail["tag_ids"] == [fx["tag_id"]]
    assert (await client.get(f"/api/preview/posts/{preview['token']}")).status_code == 404
    await _assert_public_surfaces(client, "restore-life", present=True, query="unique-restore-life")

    # Restoring the same post as a draft hides it and preserves fields/dates.
    stored_publish_at = detail["publish_at"]
    stored_created_at = detail["created_at"]
    draft_payload = {
        **publish_payload,
        "posts": [{**publish_payload["posts"][0], "published": False, "publish_at": stored_publish_at}],
    }
    drafted = await client.post(
        "/api/admin/backup/restore",
        json=draft_payload,
        headers=_admin_headers(auth_headers),
    )
    assert drafted.status_code == 200, drafted.text
    after = await _admin_detail(client, auth_headers, post_id)
    assert after["published"] is False
    assert after["publish_at"] == stored_publish_at
    assert after["created_at"] == stored_created_at
    assert after["content"] == "restored content unique-restore-life"
    assert after["category_id"] == fx["category_id"]
    assert after["series_id"] == fx["series_id"]
    assert after["tag_ids"] == [fx["tag_id"]]
    await _assert_public_surfaces(client, "restore-life", present=False, query="unique-restore-life")


async def test_drafting_hides_from_all_public_surfaces_and_preserves_translations(client, auth_headers):
    fx = await _fixtures(client, auth_headers)
    past = "2026-01-02T03:04:05+00:00"
    zh = await _create_post(
        client,
        auth_headers,
        "draft-preserve-zh",
        language="zh",
        published=True,
        publish_at=past,
        content="zh keep unique-draft-preserve-zh",
        category_id=fx["category_id"],
        series_id=fx["series_id"],
        tags=[fx["tag_name"]],
    )
    en = await _create_post(
        client,
        auth_headers,
        "draft-preserve-en",
        language="en",
        published=True,
        publish_at=past,
        content="en keep unique-draft-preserve-en",
    )
    linked = await client.post(
        f"/api/admin/posts/{zh['id']}/translations",
        json={"target_post_id": en["id"]},
        headers=_admin_headers(auth_headers),
    )
    assert linked.status_code == 200, linked.text
    before = await _admin_detail(client, auth_headers, zh["id"])

    await _warm_public_caches(client, query="unique-draft-preserve-zh")
    drafted = await client.put(
        f"/api/admin/posts/{zh['id']}",
        json={"published": False},
        headers=_admin_headers(auth_headers),
    )
    assert drafted.status_code == 200, drafted.text

    after = await _admin_detail(client, auth_headers, zh["id"])
    assert after["published"] is False
    for field in (
        "title",
        "slug",
        "language",
        "content",
        "excerpt",
        "category_id",
        "series_id",
        "series_order",
        "tag_ids",
        "translation_group_key",
        "publish_at",
        "created_at",
    ):
        assert after[field] == before[field], field

    await _assert_public_surfaces(client, "draft-preserve-zh", present=False, query="unique-draft-preserve-zh")
    # The still-published English peer must stop advertising the hidden zh post.
    en_public = await client.get("/api/posts/draft-preserve-en")
    assert en_public.status_code == 200
    assert en_public.json()["translations"] == []
    # The English peer itself stays visible.
    await _assert_public_surfaces(client, "draft-preserve-en", present=True, query="unique-draft-preserve-en")


async def test_delete_hides_public_surfaces_and_kills_preview_links(client, auth_headers):
    fx = await _fixtures(client, auth_headers)
    published = await _create_post(
        client,
        auth_headers,
        "delete-life",
        published=True,
        content="delete unique-delete-life",
        category_id=fx["category_id"],
        series_id=fx["series_id"],
        tags=[fx["tag_name"]],
    )
    draft = await _create_post(client, auth_headers, "delete-draft-life")
    preview = await _mint_preview(client, auth_headers, draft["id"])
    assert (await client.get(f"/api/preview/posts/{preview['token']}")).status_code == 200
    await _assert_public_surfaces(client, "delete-life", present=True, query="unique-delete-life")
    await _warm_public_caches(client, query="unique-delete-life")

    deleted = await client.delete(f"/api/admin/posts/{published['id']}", headers=auth_headers)
    assert deleted.status_code == 204, deleted.text
    await _assert_public_surfaces(client, "delete-life", present=False, query="unique-delete-life")
    old_url = await client.get("/api/posts/delete-life")
    assert old_url.status_code == 404
    assert "x-redirect-to" not in old_url.headers
    cats = (await client.get("/api/categories")).json()
    assert next(c for c in cats if c["id"] == fx["category_id"])["post_count"] == 0
    assert (await client.get("/api/series/lifecycle-series")).json()["posts"] == []

    deleted_draft = await client.delete(f"/api/admin/posts/{draft['id']}", headers=auth_headers)
    assert deleted_draft.status_code == 204
    assert (await client.get(f"/api/preview/posts/{preview['token']}")).status_code == 404
    assert (await client.get(f"/api/admin/posts/{draft['id']}/preview-links", headers=auth_headers)).status_code == 404


async def test_preview_links_die_on_slug_language_status_and_restore_transitions(client, auth_headers):
    await _fixtures(client, auth_headers)
    post = await _create_post(client, auth_headers, "preview-life", language="zh")
    post_id = post["id"]

    # Slug change.
    token1 = (await _mint_preview(client, auth_headers, post_id))["token"]
    assert (await client.get(f"/api/preview/posts/{token1}")).status_code == 200
    renamed = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"slug": "preview-life-renamed"},
        headers=_admin_headers(auth_headers),
    )
    assert renamed.status_code == 200, renamed.text
    assert (await client.get(f"/api/preview/posts/{token1}")).status_code == 404
    links = (await client.get(f"/api/admin/posts/{post_id}/preview-links", headers=auth_headers)).json()
    assert links["items"] == []

    # Language change.
    token2 = (await _mint_preview(client, auth_headers, post_id))["token"]
    assert (await client.get(f"/api/preview/posts/{token2}")).status_code == 200
    relanged = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"language": "en"},
        headers=_admin_headers(auth_headers),
    )
    assert relanged.status_code == 200, relanged.text
    assert (await client.get(f"/api/preview/posts/{token2}")).status_code == 404
    links = (await client.get(f"/api/admin/posts/{post_id}/preview-links", headers=auth_headers)).json()
    assert links["items"] == []

    # Status change through backup restore (draft -> published).
    token3 = (await _mint_preview(client, auth_headers, post_id))["token"]
    assert (await client.get(f"/api/preview/posts/{token3}")).status_code == 200
    restore_publish = await client.post(
        "/api/admin/backup/restore",
        json={
            "format": "x-blog-backup",
            "version": 2,
            "posts": [
                {
                    "slug": "preview-life-renamed",
                    "title": "Restored",
                    "language": "en",
                    "content": "body",
                    "published": True,
                }
            ],
        },
        headers=_admin_headers(auth_headers),
    )
    assert restore_publish.status_code == 200, restore_publish.text
    assert (await client.get(f"/api/preview/posts/{token3}")).status_code == 404

    # Back to a draft and mint a fresh link; a restore that changes language
    # (en -> zh) kills it even though it stays a draft.
    back_to_draft = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"published": False},
        headers=_admin_headers(auth_headers),
    )
    assert back_to_draft.status_code == 200, back_to_draft.text
    token4 = (await _mint_preview(client, auth_headers, post_id))["token"]
    assert (await client.get(f"/api/preview/posts/{token4}")).status_code == 200
    restore_language = await client.post(
        "/api/admin/backup/restore",
        json={
            "format": "x-blog-backup",
            "version": 2,
            "posts": [
                {
                    "slug": "preview-life-renamed",
                    "title": "Restored",
                    "language": "zh",
                    "content": "body",
                    "published": False,
                }
            ],
        },
        headers=_admin_headers(auth_headers),
    )
    assert restore_language.status_code == 200, restore_language.text
    assert (await client.get(f"/api/preview/posts/{token4}")).status_code == 404
    links = (await client.get(f"/api/admin/posts/{post_id}/preview-links", headers=auth_headers)).json()
    assert links["items"] == []

    # Revision restore changing slug + language revokes too.
    rev_post = await _create_post(client, auth_headers, "revision-orig", language="zh", content="v1")
    rev_id = rev_post["id"]
    edit = await client.put(
        f"/api/admin/posts/{rev_id}",
        json={"slug": "revision-new", "language": "en", "content": "v2"},
        headers=_admin_headers(auth_headers),
    )
    assert edit.status_code == 200, edit.text
    revision_list = (await client.get(f"/api/admin/posts/{rev_id}/revisions", headers=auth_headers)).json()
    original_revision = revision_list[-1]["id"]
    token5 = (await _mint_preview(client, auth_headers, rev_id))["token"]
    assert (await client.get(f"/api/preview/posts/{token5}")).status_code == 200
    restored_revision = await client.post(
        f"/api/admin/posts/{rev_id}/revisions/{original_revision}/restore",
        headers=auth_headers,
    )
    assert restored_revision.status_code == 200, restored_revision.text
    assert (await client.get(f"/api/preview/posts/{token5}")).status_code == 404
    links = (await client.get(f"/api/admin/posts/{rev_id}/preview-links", headers=auth_headers)).json()
    assert links["items"] == []
    restored_detail = (await client.get(f"/api/admin/posts/{rev_id}", headers=auth_headers)).json()
    assert restored_detail["slug"] == "revision-orig"


async def test_translation_changes_invalidate_caches_and_refresh_sitemap_alternates(client, auth_headers):
    await _fixtures(client, auth_headers)
    zh = await _create_post(client, auth_headers, "trans-zh-life", language="zh", published=True)
    en = await _create_post(client, auth_headers, "trans-en-life", language="en", published=True)
    await _warm_public_caches(client, query="unique-trans")
    upload_refs_cache = cache_module.upload_refs_cache
    upload_refs_cache["all"] = {}
    before_sitemap = (await client.get("/sitemap.xml")).text
    assert 'hreflang="zh"' not in before_sitemap and 'hreflang="en"' not in before_sitemap

    linked = await client.post(
        f"/api/admin/posts/{zh['id']}/translations",
        json={"target_post_id": en["id"]},
        headers=_admin_headers(auth_headers),
    )
    assert linked.status_code == 200, linked.text
    assert len(cache_module.posts_list_cache) == 0
    assert len(cache_module.feed_cache) == 0
    assert len(cache_module.series_cache) == 0
    assert len(cache_module.search_cache) == 0
    assert len(cache_module.categories_cache) == 0
    assert len(cache_module.tags_cache) == 0
    assert len(upload_refs_cache) == 0

    after_link = (await client.get("/sitemap.xml")).text
    assert '/posts/trans-zh-life"' in after_link
    assert 'hreflang="zh"' in after_link
    assert 'hreflang="en"' in after_link
    zh_public = (await client.get("/api/posts/trans-zh-life")).json()
    assert zh_public["translations"] == [
        {
            "language": "en",
            "slug": "trans-en-life",
            "title": "Title trans-en-life",
            "ai_assisted": False,
        }
    ]

    # Warm again, then unlink: caches clear and the sitemap drops alternates.
    await _warm_public_caches(client, query="unique-trans")
    upload_refs_cache["all"] = {}
    unlinked = await client.delete(f"/api/admin/posts/{zh['id']}/translations", headers=auth_headers)
    assert unlinked.status_code == 204
    assert len(cache_module.posts_list_cache) == 0
    assert len(cache_module.feed_cache) == 0
    assert len(cache_module.series_cache) == 0
    assert len(cache_module.search_cache) == 0
    assert len(cache_module.categories_cache) == 0
    assert len(cache_module.tags_cache) == 0
    assert len(upload_refs_cache) == 0
    after_unlink = (await client.get("/sitemap.xml")).text
    assert 'hreflang="zh"' not in after_unlink and 'hreflang="en"' not in after_unlink
    assert (await client.get("/api/posts/trans-zh-life")).json()["translations"] == []


async def test_lifecycle_invalidation_publishes_versions_and_clears_peer_caches(client, auth_headers, monkeypatch):
    messages: list[str] = []
    monkeypatch.setattr(cache_module, "publish_invalidation", lambda message: messages.append(message))
    original_versions = dict(shared_cache._VERSIONS)
    shared_cache._VERSIONS.update(
        {
            "posts": "old-posts",
            "feeds": "old-feeds",
            "series": "old-series",
            "search": "old-search",
            "categories": "old-categories",
            "tags": "old-tags",
        }
    )
    post = await _create_post(client, auth_headers, "peer-life")
    messages.clear()
    published = await client.put(
        f"/api/admin/posts/{post['id']}",
        json={"published": True},
        headers=_admin_headers(auth_headers),
    )
    assert published.status_code == 200, published.text
    assert messages

    payloads = [json.loads(message) for message in messages]
    scopes = {payload["scope"] for payload in payloads}
    assert {"posts", "categories", "tags"} <= scopes
    posts_payload = next(payload for payload in payloads if payload["scope"] == "posts")
    assert {"posts", "feeds", "series", "search"} <= set(posts_payload["versions"])
    assert posts_payload["versions"]["posts"] != "old-posts"
    assert posts_payload["versions"]["feeds"] != "old-feeds"
    assert posts_payload["versions"]["series"] != "old-series"
    assert posts_payload["versions"]["search"] != "old-search"

    # Second-worker simulation: fill every local cache with stale data, then
    # feed it the invalidation stream the writer published.
    cache_module.posts_list_cache[("stale",)] = {"items": []}
    cache_module.feed_cache[("stale",)] = "<rss/>"
    cache_module.series_cache["stale"] = {"posts": []}
    cache_module.search_cache[("stale",)] = {"items": []}
    cache_module.upload_refs_cache["all"] = {}
    cache_module.categories_cache["stale"] = []
    cache_module.tags_cache["stale"] = []
    for message in messages:
        cache_module.invalidate_from_peer(message)
    assert len(cache_module.posts_list_cache) == 0
    assert len(cache_module.feed_cache) == 0
    assert len(cache_module.series_cache) == 0
    assert len(cache_module.search_cache) == 0
    assert len(cache_module.upload_refs_cache) == 0
    assert len(cache_module.categories_cache) == 0
    assert len(cache_module.tags_cache) == 0
    for namespace in ("posts", "feeds", "series", "search", "categories", "tags"):
        assert shared_cache._VERSIONS[namespace] != f"old-{namespace}"
    shared_cache._VERSIONS.clear()
    shared_cache._VERSIONS.update(original_versions)


async def test_publish_fanout_runs_once_per_visibility_transition(client, auth_headers, db_session):
    fx = await _fixtures(client, auth_headers)
    registration = await client.post(
        "/api/reader/register",
        json={
            "email": f"lifecycle-{uuid.uuid4().hex}@example.com",
            "password": "readerpass123",
            "display_name": "LifecycleFollower",
        },
    )
    assert registration.status_code == 201, registration.text
    reader_id = registration.json()["reader"]["id"]
    reader_headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    follow = await client.put(f"/api/reader/me/categories/{fx['category_id']}/follow", headers=reader_headers)
    assert follow.status_code in (200, 201), follow.text
    db_session.add(models.ReaderNotificationPref(reader_id=reader_id))
    await db_session.commit()

    single_id = (await _create_post(client, auth_headers, "fan-single", category_id=fx["category_id"]))["id"]
    bulk_id = (await _create_post(client, auth_headers, "fan-bulk", category_id=fx["category_id"]))["id"]
    await _create_post(client, auth_headers, "fan-restore", category_id=fx["category_id"])
    revision_id = (await _create_post(client, auth_headers, "fan-revision", category_id=fx["category_id"]))["id"]

    # Single edit publish.
    assert (
        await client.put(
            f"/api/admin/posts/{single_id}",
            json={"published": True},
            headers=_admin_headers(auth_headers),
        )
    ).status_code == 200
    # Bulk publish.
    assert (
        await client.post(
            "/api/admin/posts/bulk/status",
            json={"ids": [bulk_id], "status": "published"},
            headers=_admin_headers(auth_headers),
        )
    ).status_code == 200
    # Backup restore draft -> published.
    restored = await client.post(
        "/api/admin/backup/restore",
        json={
            "format": "x-blog-backup",
            "version": 2,
            "posts": [
                {
                    "slug": "fan-restore",
                    "title": "Title fan-restore",
                    "language": "zh",
                    "content": "body",
                    "published": True,
                    "category": fx["category_name"],
                }
            ],
        },
        headers=_admin_headers(auth_headers),
    )
    assert restored.status_code == 200, restored.text
    # Revision restore draft -> published (seed a published revision snapshot).
    db_session.add(
        models.PostRevision(
            post_id=revision_id,
            title="Title fan-revision",
            slug="fan-revision",
            language="zh",
            content="body",
            category_id=fx["category_id"],
            published=True,
            publish_at=None,
            pinned=False,
            series_order=0,
        )
    )
    await db_session.commit()
    seeded_revision = (
        (
            await db_session.execute(
                select(models.PostRevision)
                .where(models.PostRevision.post_id == revision_id)
                .order_by(models.PostRevision.id.desc())
            )
        )
        .scalars()
        .first()
    )
    assert seeded_revision is not None
    restored_rev = await client.post(
        f"/api/admin/posts/{revision_id}/revisions/{seeded_revision.id}/restore",
        headers=auth_headers,
    )
    assert restored_rev.status_code == 200, restored_rev.text

    # Draft + republish is a new visibility transition, so it fans out once
    # more (matching every existing publish path's republish contract).
    assert (
        await client.put(
            f"/api/admin/posts/{single_id}",
            json={"published": False},
            headers=_admin_headers(auth_headers),
        )
    ).status_code == 200
    assert (
        await client.put(
            f"/api/admin/posts/{single_id}",
            json={"published": True},
            headers=_admin_headers(auth_headers),
        )
    ).status_code == 200
    assert (
        await client.post(
            "/api/admin/posts/bulk/status",
            json={"ids": [bulk_id], "status": "draft"},
            headers=_admin_headers(auth_headers),
        )
    ).status_code == 200
    assert (
        await client.post(
            "/api/admin/posts/bulk/status",
            json={"ids": [bulk_id], "status": "published"},
            headers=_admin_headers(auth_headers),
        )
    ).status_code == 200

    rows = (
        (
            await db_session.execute(
                select(models.ReaderNotification).where(models.ReaderNotification.reader_id == reader_id)
            )
        )
        .scalars()
        .all()
    )
    urls = [row.url for row in rows]
    expected = {"fan-single": 2, "fan-bulk": 2, "fan-restore": 1, "fan-revision": 1}
    for slug, count in expected.items():
        assert urls.count(f"/posts/{slug}") == count, (slug, urls)


async def test_announce_published_posts_does_not_claim_post_drafted_concurrently(client, db_session, auth_headers):
    from sqlalchemy import update
    from sqlalchemy.orm.attributes import set_committed_value

    from app.services import post_lifecycle

    created = await client.post(
        "/api/admin/posts",
        json={"title": "Concurrent draft", "slug": "concurrent-draft", "content": "x", "published": True},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert created.status_code == 201, created.text
    post = await db_session.get(models.Post, created.json()["id"])
    assert post is not None
    # Simulate another admin drafting the post after this in-memory object was
    # loaded: the DB row is hidden while the stale ORM object still says visible.
    set_committed_value(post, "new_post_notified_at", None)
    await db_session.execute(
        update(models.Post)
        .where(models.Post.id == post.id)
        .values(published=False, new_post_notified_at=None)
        .execution_options(synchronize_session=False)
    )
    await db_session.commit()
    assert post.published is True

    await post_lifecycle.announce_published_posts(db_session, [post])

    stamp = (
        await db_session.execute(select(models.Post.new_post_notified_at).where(models.Post.id == post.id))
    ).scalar_one()
    assert stamp is None


async def test_announce_published_posts_skips_post_already_claimed(client, db_session, auth_headers):
    from app.repositories._base import utc_now_naive
    from app.services import post_lifecycle

    registration = await client.post(
        "/api/reader/register",
        json={"email": f"claim-{uuid.uuid4().hex}@example.com", "password": "readerpass123"},
    )
    assert registration.status_code == 201, registration.text
    reader_id = registration.json()["reader"]["id"]
    reader_headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    cat = await client.post(
        "/api/admin/categories", json={"name": f"ClaimCat-{uuid.uuid4().hex[:8]}"}, headers=_admin_headers(auth_headers)
    )
    assert cat.status_code in (200, 201), cat.text
    follow = await client.put(f"/api/reader/me/categories/{cat.json()['id']}/follow", headers=reader_headers)
    assert follow.status_code in (200, 201), follow.text
    created = await _create_post(
        client, auth_headers, f"claim-{uuid.uuid4().hex[:8]}", published=False, category_id=cat.json()["id"]
    )
    post = await db_session.get(models.Post, created["id"])
    assert post is not None
    stamp = utc_now_naive() - timedelta(minutes=5)
    post.published = True
    post.publish_at = stamp
    post.new_post_notified_at = stamp
    await db_session.commit()

    await post_lifecycle.announce_published_posts(db_session, [post])
    assert (
        await db_session.execute(select(models.Post.new_post_notified_at).where(models.Post.id == post.id))
    ).scalar_one() == stamp
    assert (
        await db_session.execute(
            select(models.ReaderNotification).where(models.ReaderNotification.reader_id == reader_id)
        )
    ).scalars().all() == []


async def test_revision_restore_rejects_deleted_series(client, db_session, auth_headers):
    fx = await _fixtures(client, auth_headers)
    post_id = (await _create_post(client, auth_headers, "dangling-series-rev"))["id"]
    db_session.add(
        models.PostRevision(
            post_id=post_id,
            title="Title dangling-series-rev",
            slug="dangling-series-rev",
            language="zh",
            content="body",
            category_id=fx["category_id"],
            series_id=fx["series_id"],
            published=False,
            publish_at=None,
            pinned=False,
            series_order=0,
        )
    )
    await db_session.commit()
    revision_id = (
        (
            await db_session.execute(
                select(models.PostRevision.id)
                .where(models.PostRevision.post_id == post_id)
                .order_by(models.PostRevision.id.desc())
            )
        )
        .scalars()
        .first()
    )
    assert revision_id is not None
    post = await db_session.get(models.Post, post_id)
    assert post is not None
    post.series_id = None
    await db_session.commit()
    deleted = await client.delete(f"/api/series/{fx['series_id']}", headers=auth_headers)
    assert deleted.status_code == 204, deleted.text
    db_session.expire_all()
    revision_row = await db_session.get(models.PostRevision, revision_id)
    assert revision_row is not None
    assert revision_row.series_id is None

    restored = await client.post(
        f"/api/admin/posts/{post_id}/revisions/{revision_id}/restore",
        headers=auth_headers,
    )
    assert restored.status_code == 200, restored.text
    assert (
        await db_session.execute(select(models.Post.series_id).where(models.Post.id == post_id))
    ).scalar_one() is None

    # A legacy stale revision that still mentions the deleted series is still
    # rejected safely rather than restoring a dangling reference.
    revision_row.series_id = fx["series_id"]
    await db_session.commit()
    stale = await client.post(
        f"/api/admin/posts/{post_id}/revisions/{revision_id}/restore",
        headers=auth_headers,
    )
    assert stale.status_code == 400, stale.text
    assert "Series" in stale.json()["error"]["message"]


async def test_title_only_edit_of_scheduled_post_preserves_schedule_and_preview(client, auth_headers):
    future = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=2)
    created = await _create_post(
        client,
        auth_headers,
        "scheduled-title-edit",
        published=True,
        publish_at=future.isoformat(),
    )
    post_id = created["id"]
    before = await _admin_detail(client, auth_headers, post_id)
    link = await _mint_preview(client, auth_headers, post_id)

    update = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"title": "Changed scheduled title"},
        headers=_admin_headers(auth_headers),
    )
    assert update.status_code == 200, update.text

    after = await _admin_detail(client, auth_headers, post_id)
    assert after["title"] == "Changed scheduled title"
    assert after["publish_at"] == before["publish_at"]
    assert after["published"] is True
    assert (await client.get("/api/posts/scheduled-title-edit")).status_code == 404
    preview = await client.get(f"/api/preview/posts/{link['token']}")
    assert preview.status_code == 200
