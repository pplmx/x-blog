"""Static-page preview links: mint/open, isolation, lifecycle, revocation, creds."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from app import auth, models


async def _create_page(
    client,
    headers,
    *,
    slug: str,
    title: str = "Preview Page",
    content: str = "# Preview\n\nbody",
    published: bool = False,
    language: str = "zh",
) -> int:
    response = await client.post(
        "/api/admin/pages",
        json={
            "title": title,
            "slug": slug,
            "content": content,
            "published": published,
            "language": language,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


async def _mint(client, headers, page_id: int) -> dict:
    response = await client.post(f"/api/admin/pages/{page_id}/preview-link", headers=headers)
    assert response.status_code == 200, response.json()
    return response.json()


async def _list(client, headers, page_id: int):
    return await client.get(f"/api/admin/pages/{page_id}/preview-links", headers=headers)


async def _revoke(client, headers, page_id: int, link_id: int):
    return await client.delete(
        f"/api/admin/pages/{page_id}/preview-links/{link_id}",
        headers=headers,
    )


async def _revoke_all(client, headers, page_id: int):
    return await client.delete(f"/api/admin/pages/{page_id}/preview-links", headers=headers)


async def test_draft_page_preview_link_renders_read_only_without_auth(client, auth_headers):
    page_id = await _create_page(client, auth_headers, slug="draft-page-preview")
    minted = await _mint(client, auth_headers, page_id)

    assert minted["path"] == f"/preview/pages/{minted['token']}"
    assert isinstance(minted["id"], int)
    token = minted["token"]
    claims = auth.decode_page_preview_token(token)
    assert claims is not None
    assert claims.page_id == page_id
    assert claims.jti
    expires = datetime.fromisoformat(minted["expires_at"].replace("Z", "+00:00"))
    assert timedelta(days=6) < expires - datetime.now(UTC) <= timedelta(days=7, minutes=1)

    preview = await client.get(f"/api/preview/pages/{token}")
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["title"] == "Preview Page"
    assert body["slug"] == "draft-page-preview"
    assert body["content"].startswith("# Preview")
    assert preview.headers["cache-control"] == "no-store"
    assert "noindex" in preview.headers["x-robots-tag"]
    assert preview.headers["referrer-policy"] == "no-referrer"

    listed = (await client.get("/api/admin/pages", headers=auth_headers)).json()
    detail = next(item for item in listed if item["id"] == page_id)
    assert detail["published"] is False
    assert (await client.get("/api/pages/draft-page-preview")).status_code == 404
    assert "draft-page-preview" not in [item["slug"] for item in (await client.get("/api/pages")).json()]
    sitemap = await client.get("/sitemap.xml")
    assert "draft-page-preview" not in sitemap.text
    llms = await client.get("/llms.txt")
    assert "draft-page-preview" not in llms.text


async def test_page_preview_token_is_audience_isolated(client, auth_headers):
    page_id = await _create_page(client, auth_headers, slug="page-preview-isolation")
    token = (await _mint(client, auth_headers, page_id))["token"]

    response = await client.get("/api/admin/pages", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    admin_token = auth_headers["Authorization"].split(" ", 1)[1]
    assert (await client.get(f"/api/preview/pages/{admin_token}")).status_code == 404
    assert (await client.get(f"/api/preview/posts/{token}")).status_code == 404


async def test_published_page_cannot_mint_and_publish_roundtrip_never_revives(client, auth_headers):
    page_id = await _create_page(client, auth_headers, slug="page-preview-publish")
    token = (await _mint(client, auth_headers, page_id))["token"]
    assert (await client.get(f"/api/preview/pages/{token}")).status_code == 200

    publish = await client.patch(
        f"/api/admin/pages/{page_id}",
        json={"published": True},
        headers=auth_headers,
    )
    assert publish.status_code == 200, publish.text
    assert (await client.get(f"/api/preview/pages/{token}")).status_code == 404
    assert (await _list(client, auth_headers, page_id)).json()["items"] == []
    assert (await client.post(f"/api/admin/pages/{page_id}/preview-link", headers=auth_headers)).status_code == 400

    unpublish = await client.patch(
        f"/api/admin/pages/{page_id}",
        json={"published": False},
        headers=auth_headers,
    )
    assert unpublish.status_code == 200, unpublish.text
    # Returning to draft must not revive the old link.
    assert (await client.get(f"/api/preview/pages/{token}")).status_code == 404
    fresh = await _mint(client, auth_headers, page_id)
    assert (await client.get(f"/api/preview/pages/{fresh['token']}")).status_code == 200


async def test_unpublishing_page_revokes_preview_links_even_with_legacy_state(client, auth_headers, db_session):
    page_id = await _create_page(client, auth_headers, slug="page-preview-legacy-published")
    minted = await _mint(client, auth_headers, page_id)
    # Simulate a published page that still has an active link (e.g. restored
    # from an older backup before restore revoked preview links).
    page = await db_session.get(models.Page, page_id)
    assert page is not None
    page.published = True
    await db_session.commit()

    resp = await client.patch(
        f"/api/admin/pages/{page_id}",
        json={"published": False},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert (await client.get(f"/api/preview/pages/{minted['token']}")).status_code == 404
    assert (await _list(client, auth_headers, page_id)).json()["items"] == []


async def test_restoring_draft_revision_over_published_page_revokes_preview_links(client, auth_headers, db_session):
    page_id = await _create_page(client, auth_headers, slug="page-preview-revision-unpublish")
    revisions = (await client.get(f"/api/admin/pages/{page_id}/revisions", headers=auth_headers)).json()
    draft_revision_id = revisions[-1]["id"]
    minted = await _mint(client, auth_headers, page_id)
    page = await db_session.get(models.Page, page_id)
    assert page is not None
    page.published = True
    await db_session.commit()

    restored = await client.post(
        f"/api/admin/pages/{page_id}/revisions/{draft_revision_id}/restore",
        headers=auth_headers,
    )
    assert restored.status_code == 200, restored.text
    assert (await client.get(f"/api/preview/pages/{minted['token']}")).status_code == 404


async def test_content_edit_keeps_link_but_slug_and_language_changes_revoke(client, auth_headers):
    page_id = await _create_page(
        client,
        auth_headers,
        slug="page-preview-lifecycle",
        content="v1",
        language="zh",
    )
    first = await _mint(client, auth_headers, page_id)
    assert (await client.get(f"/api/preview/pages/{first['token']}")).status_code == 200

    edited = await client.patch(
        f"/api/admin/pages/{page_id}",
        json={"content": "v2"},
        headers=auth_headers,
    )
    assert edited.status_code == 200, edited.text
    preview = await client.get(f"/api/preview/pages/{first['token']}")
    assert preview.status_code == 200
    assert preview.json()["content"] == "v2"
    assert len((await _list(client, auth_headers, page_id)).json()["items"]) == 1

    renamed = await client.patch(
        f"/api/admin/pages/{page_id}",
        json={"slug": "page-preview-lifecycle-renamed"},
        headers=auth_headers,
    )
    assert renamed.status_code == 200, renamed.text
    assert (await client.get(f"/api/preview/pages/{first['token']}")).status_code == 404
    assert (await _list(client, auth_headers, page_id)).json()["items"] == []

    second = await _mint(client, auth_headers, page_id)
    relanguaged = await client.patch(
        f"/api/admin/pages/{page_id}",
        json={"language": "en"},
        headers=auth_headers,
    )
    assert relanguaged.status_code == 200, relanguaged.text
    assert (await client.get(f"/api/preview/pages/{second['token']}")).status_code == 404
    assert (await _list(client, auth_headers, page_id)).json()["items"] == []


async def test_content_only_restore_keeps_link_and_shows_restored_body(client, auth_headers):
    page_id = await _create_page(client, auth_headers, slug="page-preview-restore", content="v1")
    await client.patch(
        f"/api/admin/pages/{page_id}",
        json={"content": "v2"},
        headers=auth_headers,
    )
    revisions = (await client.get(f"/api/admin/pages/{page_id}/revisions", headers=auth_headers)).json()
    original_revision_id = revisions[-1]["id"]
    minted = await _mint(client, auth_headers, page_id)
    assert (await client.get(f"/api/preview/pages/{minted['token']}")).status_code == 200

    restored = await client.post(
        f"/api/admin/pages/{page_id}/revisions/{original_revision_id}/restore",
        headers=auth_headers,
    )
    assert restored.status_code == 200, restored.text
    preview = await client.get(f"/api/preview/pages/{minted['token']}")
    assert preview.status_code == 200
    assert preview.json()["content"] == "v1"


async def test_invalid_tampered_expired_and_deleted_page_tokens_all_404(client, auth_headers, monkeypatch, db_session):
    assert (await client.get("/api/preview/pages/not-a-token")).status_code == 404

    page_id = await _create_page(client, auth_headers, slug="page-preview-expiry")
    token = (await _mint(client, auth_headers, page_id))["token"]
    tampered = f"{token[:-1]}{'a' if token[-1] != 'a' else 'b'}"
    assert (await client.get(f"/api/preview/pages/{tampered}")).status_code == 404

    monkeypatch.setattr(auth, "PAGE_PREVIEW_EXPIRE_DAYS", -1)
    expired_token = (await _mint(client, auth_headers, page_id))["token"]
    assert (await client.get(f"/api/preview/pages/{expired_token}")).status_code == 404

    monkeypatch.setattr(auth, "PAGE_PREVIEW_EXPIRE_DAYS", 7)
    live_token = (await _mint(client, auth_headers, page_id))["token"]
    assert (await client.get(f"/api/preview/pages/{live_token}")).status_code == 200
    deleted = await client.delete(f"/api/admin/pages/{page_id}", headers=auth_headers)
    assert deleted.status_code == 204
    assert (await client.get(f"/api/preview/pages/{live_token}")).status_code == 404
    assert (await _list(client, auth_headers, page_id)).status_code == 404
    remaining = (
        await db_session.execute(
            select(func.count()).select_from(models.PagePreviewLink).where(models.PagePreviewLink.page_id == page_id)
        )
    ).scalar_one()
    assert remaining == 0


async def test_list_revoke_one_revoke_all_and_cross_page_isolation(client, editor_headers):
    page_a = await _create_page(client, editor_headers, slug="page-preview-list-a")
    page_b = await _create_page(client, editor_headers, slug="page-preview-list-b")
    first = await _mint(client, editor_headers, page_a)
    second = await _mint(client, editor_headers, page_a)
    other = await _mint(client, editor_headers, page_b)

    listing = await _list(client, editor_headers, page_a)
    assert listing.status_code == 200, listing.text
    items = listing.json()["items"]
    assert [item["id"] for item in items] == [second["id"], first["id"]]
    for item in items:
        assert set(item) == {"id", "created_at", "expires_at"}
        assert "token" not in item

    assert (await client.get(f"/api/preview/pages/{first['token']}")).status_code == 200
    assert (await _revoke(client, editor_headers, page_a, first["id"])).status_code == 204
    assert (await client.get(f"/api/preview/pages/{first['token']}")).status_code == 404
    assert (await client.get(f"/api/preview/pages/{second['token']}")).status_code == 200
    assert (await _revoke(client, editor_headers, page_a, first["id"])).status_code == 204

    # Cross-page operations never touch page B.
    assert (await _list(client, editor_headers, page_a)).json()["items"][0]["id"] == second["id"]
    assert (await _revoke(client, editor_headers, page_a, other["id"])).status_code == 404
    assert (await client.get(f"/api/preview/pages/{other['token']}")).status_code == 200
    assert (await _revoke_all(client, editor_headers, page_a)).json() == {"revoked": 1}
    assert (await _revoke_all(client, editor_headers, page_a)).json() == {"revoked": 0}
    assert (await client.get(f"/api/preview/pages/{second['token']}")).status_code == 404
    assert (await client.get(f"/api/preview/pages/{other['token']}")).status_code == 200

    fresh = await _mint(client, editor_headers, page_a)
    assert (await client.get(f"/api/preview/pages/{fresh['token']}")).status_code == 200
    assert (await client.get(f"/api/preview/pages/{first['token']}")).status_code == 404

    assert (await _list(client, editor_headers, 999999)).status_code == 404
    assert (await _revoke(client, editor_headers, 999999, other["id"])).status_code == 404
    assert (await _revoke_all(client, editor_headers, 999999)).status_code == 404
    assert (await client.post("/api/admin/pages/999999/preview-link", headers=editor_headers)).status_code == 404


async def test_preview_link_endpoints_require_admin(client, auth_headers, editor_headers):
    page_id = await _create_page(client, auth_headers, slug="page-preview-auth")
    link = await _mint(client, auth_headers, page_id)

    assert (await client.post(f"/api/admin/pages/{page_id}/preview-link")).status_code == 401
    assert (await client.get(f"/api/admin/pages/{page_id}/preview-links")).status_code == 401
    assert (await client.delete(f"/api/admin/pages/{page_id}/preview-links/{link['id']}")).status_code == 401

    assert (await client.get(f"/api/preview/pages/{link['token']}")).status_code == 200
    editor_list = await _list(client, editor_headers, page_id)
    assert editor_list.status_code == 200
    assert [item["id"] for item in editor_list.json()["items"]] == [link["id"]]


async def test_password_change_invalidates_outstanding_page_preview_links(client, editor_headers):
    page_id = await _create_page(client, editor_headers, slug="page-preview-password")
    link = await _mint(client, editor_headers, page_id)
    assert (await client.get(f"/api/preview/pages/{link['token']}")).status_code == 200

    changed = await client.post(
        "/api/admin/password",
        json={"current_password": "editorpass123", "new_password": "neweditorpass123"},
        headers=editor_headers,
    )
    assert changed.status_code == 200, changed.text
    assert (await client.get(f"/api/preview/pages/{link['token']}")).status_code == 404
    assert (await _list(client, editor_headers, page_id)).status_code == 401

    login = await client.post(
        "/api/admin/login",
        data={"username": "testeditor", "password": "neweditorpass123"},
    )
    assert login.status_code == 200, login.text
    new_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (await _list(client, new_headers, page_id)).json()["items"] == []


async def test_deleting_creator_admin_purges_page_preview_links(
    client, auth_headers, editor_headers, editor_user, db_session
):
    suffix = uuid.uuid4().hex[:8]
    page_id = await _create_page(client, editor_headers, slug=f"page-preview-user-{suffix}")
    link = await _mint(client, editor_headers, page_id)
    assert (await client.get(f"/api/preview/pages/{link['token']}")).status_code == 200

    deleted = await client.delete(f"/api/admin/users/{editor_user.id}", headers=auth_headers)
    assert deleted.status_code == 204, deleted.text
    assert (await client.get(f"/api/preview/pages/{link['token']}")).status_code == 404
    row = await db_session.get(models.PagePreviewLink, link["id"])
    assert row is None
    assert (await _list(client, auth_headers, page_id)).json()["items"] == []


async def test_removing_admin_role_permanently_revokes_page_preview_link(
    client, auth_headers, editor_headers, editor_user, db_session
):
    suffix = uuid.uuid4().hex[:8]
    page_id = await _create_page(client, editor_headers, slug=f"page-preview-role-{suffix}")
    link = await _mint(client, editor_headers, page_id)
    assert (await client.get(f"/api/preview/pages/{link['token']}")).status_code == 200

    editor = await db_session.get(auth.User, editor_user.id)
    assert editor is not None
    editor.role = "viewer"
    await db_session.commit()
    assert (await client.get(f"/api/preview/pages/{link['token']}")).status_code == 404
    assert (await _list(client, auth_headers, page_id)).json()["items"] == []

    editor.role = auth.ROLE_EDITOR
    editor.is_superuser = False
    await db_session.commit()
    assert (await client.get(f"/api/preview/pages/{link['token']}")).status_code == 404
    assert (await _list(client, auth_headers, page_id)).json()["items"] == []
