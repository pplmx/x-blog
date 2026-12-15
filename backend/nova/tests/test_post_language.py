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
        "version": 1,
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
        "version": 1,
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


def test_default_post_language_setting_validates_and_normalizes():
    assert Settings(default_post_language="EN").default_post_language == "en"
    assert Settings().default_post_language == "zh"
    with pytest.raises(ValidationError):
        Settings(default_post_language="fr")
