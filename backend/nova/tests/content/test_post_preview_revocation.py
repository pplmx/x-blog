"""Preview link lifecycle: listing, revocation, permissions, expiry, credentials."""

import uuid
from datetime import timedelta

from sqlalchemy import select

from app import auth, models
from app.repositories._base import utc_now_naive


async def _create_post(
    client,
    headers,
    *,
    slug: str,
    published: bool = False,
    publish_at: str | None = None,
) -> int:
    payload = {
        "title": f"Post {slug}",
        "slug": slug,
        "content": f"# {slug}\n\nbody",
        "published": published,
    }
    if publish_at is not None:
        payload["publish_at"] = publish_at
    response = await client.post(
        "/api/admin/posts",
        json=payload,
        headers={**headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


async def _mint(client, headers, post_id: int) -> dict:
    response = await client.post(f"/api/admin/posts/{post_id}/preview-link", headers=headers)
    assert response.status_code == 200, response.json()
    return response.json()


async def _list(client, headers, post_id: int):
    return await client.get(f"/api/admin/posts/{post_id}/preview-links", headers=headers)


async def _revoke(client, headers, post_id: int, link_id: int):
    return await client.delete(f"/api/admin/posts/{post_id}/preview-links/{link_id}", headers=headers)


async def _revoke_all(client, headers, post_id: int):
    return await client.delete(f"/api/admin/posts/{post_id}/preview-links", headers=headers)


async def test_list_shows_active_links_metadata_and_revoke_one_is_immediate(client, auth_headers):
    post_id = await _create_post(client, auth_headers, slug="preview-list-one")
    first = await _mint(client, auth_headers, post_id)
    second = await _mint(client, auth_headers, post_id)

    listing = await _list(client, auth_headers, post_id)
    assert listing.status_code == 200, listing.text
    items = listing.json()["items"]
    assert [item["id"] for item in items] == [second["id"], first["id"]]
    for item in items:
        assert set(item) == {"id", "created_at", "expires_at"}
        assert item["created_at"]
        assert item["expires_at"]
        assert "token" not in item

    assert (await client.get(f"/api/preview/posts/{first['token']}")).status_code == 200
    revoked = await _revoke(client, auth_headers, post_id, first["id"])
    assert revoked.status_code == 204

    # Revoked link dies immediately; sibling link is unaffected.
    assert (await client.get(f"/api/preview/posts/{first['token']}")).status_code == 404
    assert (await client.get(f"/api/preview/posts/{second['token']}")).status_code == 200
    remaining = (await _list(client, auth_headers, post_id)).json()["items"]
    assert [item["id"] for item in remaining] == [second["id"]]

    # Minting a new link does not revive the revoked one.
    third = await _mint(client, auth_headers, post_id)
    assert (await client.get(f"/api/preview/posts/{third['token']}")).status_code == 200
    assert (await client.get(f"/api/preview/posts/{first['token']}")).status_code == 404
    # Revoking an already-revoked link of the same post is idempotent.
    assert (await _revoke(client, auth_headers, post_id, first["id"])).status_code == 204


async def test_revoke_all_kills_every_link_and_minting_new_does_not_revive(client, auth_headers):
    post_id = await _create_post(client, auth_headers, slug="preview-revoke-all")
    first = await _mint(client, auth_headers, post_id)
    second = await _mint(client, auth_headers, post_id)

    revoked = await _revoke_all(client, auth_headers, post_id)
    assert revoked.status_code == 200
    assert revoked.json() == {"revoked": 2}

    for link in (first, second):
        assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404
    assert (await _list(client, auth_headers, post_id)).json()["items"] == []
    # Nothing left to revoke.
    assert (await _revoke_all(client, auth_headers, post_id)).json() == {"revoked": 0}

    fresh = await _mint(client, auth_headers, post_id)
    assert (await client.get(f"/api/preview/posts/{fresh['token']}")).status_code == 200
    for link in (first, second):
        assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404


async def test_cross_post_link_access_is_denied_without_touching_other_post(client, auth_headers):
    post_a = await _create_post(client, auth_headers, slug="preview-cross-a")
    post_b = await _create_post(client, auth_headers, slug="preview-cross-b")
    link_b = await _mint(client, auth_headers, post_b)

    assert (await _list(client, auth_headers, post_a)).json()["items"] == []
    assert (await _revoke(client, auth_headers, post_a, link_b["id"])).status_code == 404
    assert (await _revoke_all(client, auth_headers, post_a)).json() == {"revoked": 0}
    # Post B's link is still valid and listed only under post B.
    assert (await client.get(f"/api/preview/posts/{link_b['token']}")).status_code == 200
    items_b = (await _list(client, auth_headers, post_b)).json()["items"]
    assert [item["id"] for item in items_b] == [link_b["id"]]

    assert (await _list(client, auth_headers, 999999)).status_code == 404
    assert (await _revoke(client, auth_headers, 999999, link_b["id"])).status_code == 404
    assert (await _revoke_all(client, auth_headers, 999999)).status_code == 404


async def test_list_and_revoke_require_admin_roles_and_allow_editors(client, auth_headers, editor_headers, db_session):
    post_id = await _create_post(client, auth_headers, slug="preview-permissions")
    link = await _mint(client, auth_headers, post_id)

    # Anonymous and reader credentials are rejected.
    assert (await client.get(f"/api/admin/posts/{post_id}/preview-links")).status_code == 401
    assert (await client.delete(f"/api/admin/posts/{post_id}/preview-links/{link['id']}")).status_code == 401

    reader_login = await client.post(
        "/api/reader/register",
        json={"email": f"preview-{uuid.uuid4().hex}@example.com", "password": "readerpass123"},
    )
    assert reader_login.status_code in {200, 201}, reader_login.text
    reader_headers = {"Authorization": f"Bearer {reader_login.json()['access_token']}"}
    assert (await _list(client, reader_headers, post_id)).status_code == 401

    # A non-admin account row (role outside ADMIN_ROLES) is 403.
    viewer = auth.User(
        username=f"viewer-{uuid.uuid4().hex[:8]}",
        password=auth.get_password_hash("viewerpass123"),
        role="viewer",
        is_superuser=False,
    )
    db_session.add(viewer)
    await db_session.flush()
    viewer_token = auth.create_access_token(data={"sub": viewer.id}, token_version=viewer.token_version or 0)
    viewer_headers = {"Authorization": f"Bearer {viewer_token}"}
    assert (await _list(client, viewer_headers, post_id)).status_code == 403
    assert (await _revoke(client, viewer_headers, post_id, link["id"])).status_code == 403

    # Editors are authorized for the post's links, including admin-created ones.
    editor_list = await _list(client, editor_headers, post_id)
    assert editor_list.status_code == 200
    assert [item["id"] for item in editor_list.json()["items"]] == [link["id"]]
    assert (await _revoke(client, editor_headers, post_id, link["id"])).status_code == 204
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404


async def test_expired_link_is_hidden_from_list_and_404_even_with_valid_jwt(client, auth_headers, db_session):
    post_id = await _create_post(client, auth_headers, slug="preview-db-expiry")
    link = await _mint(client, auth_headers, post_id)
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 200

    row = (
        await db_session.execute(select(models.PostPreviewLink).where(models.PostPreviewLink.id == link["id"]))
    ).scalar_one()
    row.expires_at = utc_now_naive() - timedelta(seconds=1)
    await db_session.commit()

    assert (await _list(client, auth_headers, post_id)).json()["items"] == []
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404


async def test_password_change_invalidates_outstanding_preview_links(client, auth_headers):
    post_id = await _create_post(client, auth_headers, slug="preview-password-change")
    link = await _mint(client, auth_headers, post_id)
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 200

    changed = await client.post(
        "/api/admin/password",
        json={"current_password": "testpass123", "new_password": "newpass12345"},
        headers=auth_headers,
    )
    assert changed.status_code == 200, changed.text

    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404
    # The admin's previous session token was also invalidated (token_version bump).
    assert (await _list(client, auth_headers, post_id)).status_code == 401

    login = await client.post(
        "/api/admin/login",
        data={"username": "testadmin", "password": "newpass12345"},
    )
    assert login.status_code == 200
    new_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (await _list(client, new_headers, post_id)).json()["items"] == []


async def test_removing_admin_role_invalidates_creator_links(
    client, auth_headers, editor_headers, editor_user, db_session
):
    post_id = await _create_post(client, editor_headers, slug="preview-role-removal")
    link = await _mint(client, editor_headers, post_id)
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 200
    assert len((await _list(client, auth_headers, post_id)).json()["items"]) == 1

    editor = await db_session.get(auth.User, editor_user.id)
    assert editor is not None
    editor.role = "viewer"
    await db_session.commit()

    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404
    assert (await _list(client, auth_headers, post_id)).json()["items"] == []

    # Restoring the admin role must not revive a link already invalidated by
    # the access removal.
    editor.role = auth.ROLE_EDITOR
    editor.is_superuser = False
    await db_session.commit()
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404
    assert (await _list(client, auth_headers, post_id)).json()["items"] == []


async def test_role_change_within_admin_roles_keeps_link_valid(
    client, auth_headers, editor_headers, editor_user, db_session
):
    post_id = await _create_post(client, editor_headers, slug="preview-role-promotion")
    link = await _mint(client, editor_headers, post_id)

    editor = await db_session.get(auth.User, editor_user.id)
    assert editor is not None
    editor.role = auth.ROLE_SUPERUSER
    editor.is_superuser = True
    await db_session.commit()

    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 200
    assert len((await _list(client, auth_headers, post_id)).json()["items"]) == 1


async def test_status_round_trip_permanently_revokes_preview_link(client, auth_headers):
    post_id = await _create_post(client, auth_headers, slug="preview-status-roundtrip")
    link = await _mint(client, auth_headers, post_id)
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 200

    publish = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"published": True},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert publish.status_code == 200, publish.text
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404

    draft = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"published": False},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert draft.status_code == 200, draft.text
    # Returning to the original draft status must not revive the old link.
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404
    assert (await _list(client, auth_headers, post_id)).json()["items"] == []

    fresh = await _mint(client, auth_headers, post_id)
    assert (await client.get(f"/api/preview/posts/{fresh['token']}")).status_code == 200


async def test_bulk_status_transition_permanently_revokes_preview_link(client, auth_headers):
    post_id = await _create_post(client, auth_headers, slug="preview-bulk-status-roundtrip")
    link = await _mint(client, auth_headers, post_id)
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 200

    for target in ("published", "draft"):
        response = await client.post(
            "/api/admin/posts/bulk/status",
            json={"ids": [post_id], "status": target},
            headers={**auth_headers, "Content-Type": "application/json"},
        )
        assert response.status_code == 200, response.text
        assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404
    assert (await _list(client, auth_headers, post_id)).json()["items"] == []


async def test_deleting_creator_admin_purges_and_invalidates_links(
    client, auth_headers, editor_headers, editor_user, db_session
):
    post_id = await _create_post(client, editor_headers, slug="preview-user-delete")
    link = await _mint(client, editor_headers, post_id)
    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 200

    deleted = await client.delete(f"/api/admin/users/{editor_user.id}", headers=auth_headers)
    assert deleted.status_code == 204, deleted.text

    assert (await client.get(f"/api/preview/posts/{link['token']}")).status_code == 404
    row = (
        await db_session.execute(select(models.PostPreviewLink).where(models.PostPreviewLink.id == link["id"]))
    ).scalar_one_or_none()
    assert row is None
    assert (await _list(client, auth_headers, post_id)).json()["items"] == []
