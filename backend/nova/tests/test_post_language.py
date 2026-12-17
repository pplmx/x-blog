import pytest
from pydantic import ValidationError

from app.config import Settings, settings


async def _create_post(
    client,
    auth_headers,
    slug: str,
    *,
    language: str | None = None,
    published: bool = False,
    content: str = "body",
):
    payload: dict = {
        "title": f"Post {slug}",
        "slug": slug,
        "content": content,
        "published": published,
    }
    if language is not None:
        payload["language"] = language
    return await client.post(
        "/api/admin/posts",
        json=payload,
        headers={**auth_headers, "Content-Type": "application/json"},
    )


async def _detail(client, auth_headers, post_id: int) -> dict:
    response = await client.get(f"/api/admin/posts/{post_id}", headers=auth_headers)
    assert response.status_code == 200
    return response.json()


async def test_new_posts_default_to_zh_and_site_info_exposes_default(client, auth_headers, monkeypatch):
    info = await client.get("/api/site")
    assert info.status_code == 200
    assert info.json() == {"default_post_language": "zh"}

    created = await _create_post(client, auth_headers, "default-language", published=True)
    assert created.status_code == 201
    post_id = created.json()["id"]

    assert (await _detail(client, auth_headers, post_id))["language"] == "zh"

    public_list = await client.get("/api/posts")
    assert public_list.status_code == 200
    assert public_list.json()["items"][0]["language"] == "zh"
    public_detail = await client.get("/api/posts/default-language")
    assert public_detail.status_code == 200
    assert public_detail.json()["language"] == "zh"

    monkeypatch.setattr(settings, "default_post_language", "en")
    assert (await client.get("/api/site")).json() == {"default_post_language": "en"}


async def test_configured_default_applies_to_create_import_and_preview(client, auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "default_post_language", "en")

    created = await _create_post(client, auth_headers, "env-default")
    assert created.status_code == 201
    post_id = created.json()["id"]
    assert (await _detail(client, auth_headers, post_id))["language"] == "en"

    minted = await client.post(f"/api/admin/posts/{post_id}/preview-link", headers=auth_headers)
    assert minted.status_code == 200
    preview = await client.get(f"/api/preview/posts/{minted.json()['token']}")
    assert preview.status_code == 200
    assert preview.json()["language"] == "en"

    markdown = "---\ntitle: Imported Default\nslug: imported-default\n---\nbody\n"
    imported = await client.post(
        "/api/admin/posts/import",
        files={"file": ("import.md", markdown.encode(), "text/markdown")},
        headers=auth_headers,
    )
    assert imported.status_code == 201, imported.text
    assert (await _detail(client, auth_headers, imported.json()["id"]))["language"] == "en"


async def test_explicit_language_and_invalid_values(client, auth_headers):
    created = await _create_post(client, auth_headers, "english-post", language="en", published=True)
    assert created.status_code == 201
    assert created.json()["language"] == "en"
    post_id = created.json()["id"]
    assert (await _detail(client, auth_headers, post_id))["language"] == "en"
    assert (await client.get("/api/posts/english-post")).json()["language"] == "en"

    admin_list = await client.get("/api/admin/posts", headers=auth_headers)
    assert admin_list.status_code == 200
    assert admin_list.json()["items"][0]["language"] == "en"

    invalid_create = await _create_post(client, auth_headers, "bad-language", language="fr")
    assert invalid_create.status_code == 422
    assert "language" in invalid_create.text

    invalid_update = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"language": "de"},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert invalid_update.status_code == 422
    assert (await _detail(client, auth_headers, post_id))["language"] == "en"


async def test_update_clone_revision_snapshot_and_restore_preserve_language(client, auth_headers):
    created = await _create_post(client, auth_headers, "revision-language", language="en", content="v1")
    post_id = created.json()["id"]

    updated = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"language": "zh", "content": "v2"},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert updated.status_code == 200
    assert updated.json()["language"] == "zh"
    assert (await _detail(client, auth_headers, post_id))["language"] == "zh"

    revisions = (await client.get(f"/api/admin/posts/{post_id}/revisions", headers=auth_headers)).json()
    assert len(revisions) == 2
    assert revisions[0]["language"] == "zh"
    assert revisions[1]["language"] == "en"
    detail = (
        await client.get(
            f"/api/admin/posts/{post_id}/revisions/{revisions[1]['id']}",
            headers=auth_headers,
        )
    ).json()
    assert detail["language"] == "en"

    restored = await client.post(
        f"/api/admin/posts/{post_id}/revisions/{revisions[1]['id']}/restore",
        headers=auth_headers,
    )
    assert restored.status_code == 200
    assert restored.json()["language"] == "en"
    assert restored.json()["content"] == "v1"

    clone = await client.post(f"/api/admin/posts/{post_id}/clone", headers=auth_headers)
    assert clone.status_code == 200
    assert (await _detail(client, auth_headers, clone.json()["id"]))["language"] == "en"


async def test_backup_round_trips_language_and_rejects_invalid(client, auth_headers):
    await _create_post(client, auth_headers, "backup-en", language="en", published=True)
    snapshot = (await client.get("/api/admin/backup", headers=auth_headers)).json()
    post = next(p for p in snapshot["posts"] if p["slug"] == "backup-en")
    assert post["language"] == "en"

    restore_payload = {
        "format": "x-blog-backup",
        "version": 2,
        "posts": [
            {
                "slug": "restored-en",
                "title": "Restored EN",
                "content": "body",
                "language": "en",
                "published": True,
            }
        ],
    }
    restored = await client.post("/api/admin/backup/restore", json=restore_payload, headers=auth_headers)
    assert restored.status_code == 200, restored.text
    public_detail = await client.get("/api/posts/restored-en")
    assert public_detail.status_code == 200
    assert public_detail.json()["language"] == "en"

    bad_payload = {
        "format": "x-blog-backup",
        "version": 2,
        "posts": [
            {
                "slug": "restored-bad",
                "title": "Restored Bad",
                "content": "body",
                "language": "fr",
            }
        ],
    }
    bad = await client.post("/api/admin/backup/restore", json=bad_payload, headers=auth_headers)
    assert bad.status_code == 422


async def test_backup_round_trips_translation_groups_and_rejects_conflicts(client, auth_headers):
    zh = await _create_post(client, auth_headers, "backup-pair-zh", language="zh", published=True)
    en = await _create_post(client, auth_headers, "backup-pair-en", language="en", published=True)
    assert zh.status_code == en.status_code == 201
    zh_id = zh.json()["id"]
    en_id = en.json()["id"]
    linked = await client.post(
        f"/api/admin/posts/{zh_id}/translations",
        json={"target_post_id": en_id},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200, linked.json()
    group_key = linked.json()["translation_group_key"]

    snapshot = (await client.get("/api/admin/backup", headers=auth_headers)).json()
    by_slug = {post["slug"]: post for post in snapshot["posts"]}
    assert by_slug["backup-pair-zh"]["translation_group_key"] == group_key
    assert by_slug["backup-pair-en"]["translation_group_key"] == group_key
    assert by_slug["backup-pair-zh"]["language"] == "zh"
    assert by_slug["backup-pair-en"]["language"] == "en"

    # A pre-translation-group snapshot omits the key: updating an existing
    # post must preserve its pairing instead of silently ungrouping it.
    legacy_payload = {
        "format": "x-blog-backup",
        "version": 2,
        "posts": [
            {
                "slug": "backup-pair-en",
                "title": "Updated EN",
                "content": "updated",
                "language": "en",
                "published": True,
            }
        ],
    }
    legacy = await client.post("/api/admin/backup/restore", json=legacy_payload, headers=auth_headers)
    assert legacy.status_code == 200, legacy.text
    en_after_legacy = await _detail(client, auth_headers, en_id)
    assert en_after_legacy["title"] == "Updated EN"
    assert en_after_legacy["translation_group_key"] == group_key
    assert en_after_legacy["translations"][0]["slug"] == "backup-pair-zh"

    # Restore the full snapshot into a fresh content state: both posts and
    # their translation pairing must round-trip.
    assert (await client.delete(f"/api/admin/posts/{zh_id}", headers=auth_headers)).status_code == 204
    assert (await client.delete(f"/api/admin/posts/{en_id}", headers=auth_headers)).status_code == 204
    restored = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
    assert restored.status_code == 200, restored.text

    zh_public = await client.get("/api/posts/backup-pair-zh")
    en_public = await client.get("/api/posts/backup-pair-en")
    assert zh_public.status_code == en_public.status_code == 200
    zh_body = zh_public.json()
    en_body = en_public.json()
    assert zh_body["language"] == "zh"
    assert en_body["language"] == "en"
    assert zh_body["translations"][0]["slug"] == "backup-pair-en"
    assert en_body["translations"][0]["slug"] == "backup-pair-zh"
    zh_detail = await _detail(client, auth_headers, zh_body["id"])
    en_detail = await _detail(client, auth_headers, en_body["id"])
    assert zh_detail["translation_group_key"] == en_detail["translation_group_key"] == group_key
    assert zh_detail["title"] == "Post backup-pair-zh"
    assert en_detail["title"] == "Post backup-pair-en"


async def test_backup_rejects_invalid_translation_group_key(client, auth_headers):
    bad_group = {
        "format": "x-blog-backup",
        "version": 2,
        "posts": [
            {
                "slug": "restored-bad-group",
                "title": "Bad Group",
                "content": "body",
                "language": "en",
                "translation_group_key": "not-valid",
                "published": False,
            }
        ],
    }
    bad_response = await client.post("/api/admin/backup/restore", json=bad_group, headers=auth_headers)
    assert bad_response.status_code == 422, bad_response.text
    assert (await client.get("/api/posts/restored-bad-group")).status_code == 404


async def test_backup_translation_language_conflict_returns_422(client, auth_headers):
    zh = await _create_post(client, auth_headers, "conflict-pair-zh", language="zh", published=True)
    en = await _create_post(client, auth_headers, "conflict-pair-en", language="en", published=True)
    linked = await client.post(
        f"/api/admin/posts/{zh.json()['id']}/translations",
        json={"target_post_id": en.json()["id"]},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200, linked.json()
    group_key = linked.json()["translation_group_key"]

    conflict_payload = {
        "format": "x-blog-backup",
        "version": 2,
        "posts": [
            {
                "slug": "conflict-pair-en",
                "title": "Changed",
                "content": "body",
                "language": "zh",
                "translation_group_key": group_key,
                "published": True,
            }
        ],
    }
    conflict = await client.post("/api/admin/backup/restore", json=conflict_payload, headers=auth_headers)
    assert conflict.status_code == 422, conflict.text
    assert "translation group" in conflict.json()["error"]["message"].lower()


async def test_backup_restore_conflict_is_atomic_across_snapshot(client, auth_headers):
    zh = await _create_post(client, auth_headers, "restore-atomic-zh", language="zh", published=True)
    en = await _create_post(client, auth_headers, "restore-atomic-en", language="en", published=True)
    assert zh.status_code == en.status_code == 201
    linked = await client.post(
        f"/api/admin/posts/{zh.json()['id']}/translations",
        json={"target_post_id": en.json()["id"]},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200, linked.text
    group_key = linked.json()["translation_group_key"]
    before_en = await _detail(client, auth_headers, en.json()["id"])
    before_zh = await _detail(client, auth_headers, zh.json()["id"])
    assert before_zh["translations"][0]["id"] == en.json()["id"]

    payload = {
        "format": "x-blog-backup",
        "version": 2,
        "categories": [{"name": "Should Not Exist"}],
        "posts": [
            {
                "slug": "restore-neutral-new",
                "title": "New",
                "content": "body",
                "language": "en",
                "translation_group_key": group_key,
                "published": True,
            },
            {
                "slug": "restore-atomic-en",
                "title": "Changed",
                "content": "changed",
                "language": "zh",
                "published": True,
            },
        ],
    }
    rejected = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
    assert rejected.status_code == 422, rejected.text
    assert "translation group" in rejected.json()["error"]["message"].lower()

    assert (await client.get("/api/posts/restore-neutral-new")).status_code == 404
    after_en = await _detail(client, auth_headers, en.json()["id"])
    assert after_en["title"] == before_en["title"]
    assert after_en["language"] == "en"
    assert after_en["translation_group_key"] == group_key
    after_zh = await _detail(client, auth_headers, zh.json()["id"])
    assert after_zh["translation_group_key"] == group_key
    assert after_zh["translations"][0]["id"] == en.json()["id"]
    categories = (await client.get("/api/admin/categories", headers=auth_headers)).json()
    assert all(category["name"] != "Should Not Exist" for category in categories)


async def test_backup_restore_clears_orphaned_group_when_member_leaves(client, auth_headers):
    zh = await _create_post(client, auth_headers, "restore-orphan-zh", language="zh", published=True)
    en = await _create_post(client, auth_headers, "restore-orphan-en", language="en", published=True)
    assert zh.status_code == en.status_code == 201
    linked = await client.post(
        f"/api/admin/posts/{zh.json()['id']}/translations",
        json={"target_post_id": en.json()["id"]},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200, linked.text
    assert 'hreflang="zh"' in (await client.get("/sitemap.xml")).text

    restore = await client.post(
        "/api/admin/backup/restore",
        json={
            "format": "x-blog-backup",
            "version": 2,
            "posts": [
                {
                    "slug": "restore-orphan-zh",
                    "title": "Post restore-orphan-zh",
                    "content": "body",
                    "language": "zh",
                    "translation_group_key": None,
                    "published": True,
                }
            ],
        },
        headers=auth_headers,
    )
    assert restore.status_code == 200, restore.text

    zh_after = await _detail(client, auth_headers, zh.json()["id"])
    en_after = await _detail(client, auth_headers, en.json()["id"])
    assert zh_after["translation_group_key"] is None
    assert zh_after["translations"] == []
    assert en_after["translation_group_key"] is None
    assert en_after["translations"] == []
    assert (await client.get("/api/posts/restore-orphan-zh")).json()["translations"] == []
    assert (await client.get("/api/posts/restore-orphan-en")).json()["translations"] == []
    sitemap = (await client.get("/sitemap.xml")).text
    assert 'hreflang="zh"' not in sitemap
    assert 'hreflang="en"' not in sitemap


def test_default_post_language_setting_validates_and_normalizes():
    assert Settings(default_post_language="EN").default_post_language == "en"
    assert Settings().default_post_language == "zh"
    with pytest.raises(ValidationError):
        Settings(default_post_language="fr")
