from datetime import UTC, datetime, timedelta

import pytest

from app import auth


async def _create_post(
    client,
    auth_headers,
    *,
    slug: str,
    title: str = "Preview Me",
    content: str = "# Preview\n\nbody",
    published: bool = False,
    publish_at: str | None = None,
) -> int:
    payload: dict = {
        "title": title,
        "slug": slug,
        "content": content,
        "published": published,
    }
    if publish_at is not None:
        payload["publish_at"] = publish_at
    response = await client.post(
        "/api/admin/posts",
        json=payload,
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


async def _mint(client, auth_headers, post_id: int) -> dict:
    response = await client.post(f"/api/admin/posts/{post_id}/preview-link", headers=auth_headers)
    assert response.status_code == 200, response.json()
    return response.json()


async def test_draft_preview_link_renders_read_only_without_auth(client, auth_headers):
    post_id = await _create_post(client, auth_headers, slug="draft-preview")
    minted = await _mint(client, auth_headers, post_id)

    assert minted["path"] == f"/preview/{minted['token']}"
    assert isinstance(minted["id"], int)
    token = minted["token"]
    claims = auth.decode_post_preview_token(token)
    assert claims is not None
    assert claims.post_id == post_id
    assert claims.status == "draft"
    assert claims.jti
    expires = datetime.fromisoformat(minted["expires_at"].replace("Z", "+00:00"))
    assert timedelta(days=6) < expires - datetime.now(UTC) <= timedelta(days=7, minutes=1)

    preview = await client.get(f"/api/preview/posts/{token}")
    assert preview.status_code == 200
    assert preview.json()["id"] == post_id
    assert preview.json()["title"] == "Preview Me"
    assert preview.json()["content"].startswith("# Preview")
    assert preview.headers["cache-control"] == "no-store"
    assert "noindex" in preview.headers["x-robots-tag"]
    assert preview.headers["referrer-policy"] == "no-referrer"

    # Minting/reading must not publish the draft or leak it through the public
    # read paths.
    detail = await client.get(f"/api/admin/posts/{post_id}", headers=auth_headers)
    assert detail.json()["published"] is False
    assert detail.json()["publish_at"] is None
    assert (await client.get("/api/posts")).json()["pagination"]["total"] == 0
    assert (await client.get("/api/posts/draft-preview")).status_code == 404
    sitemap = await client.get("/sitemap.xml")
    rss = await client.get("/rss/feed.xml")
    assert "draft-preview" not in sitemap.text
    assert "draft-preview" not in rss.text


async def test_preview_token_cannot_be_used_as_an_admin_token(client, auth_headers):
    post_id = await _create_post(client, auth_headers, slug="draft-token-scope")
    token = (await _mint(client, auth_headers, post_id))["token"]

    response = await client.get("/api/admin/posts", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


async def test_scheduled_post_preview_is_private_and_mintable(client, auth_headers):
    future = (datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)).isoformat()
    post_id = await _create_post(
        client,
        auth_headers,
        slug="scheduled-preview",
        published=True,
        publish_at=future,
    )
    assert (await client.get("/api/posts/scheduled-preview")).status_code == 404

    minted = await _mint(client, auth_headers, post_id)
    preview = await client.get(f"/api/preview/posts/{minted['token']}")
    assert preview.status_code == 200
    assert preview.json()["publish_at"] == future
    assert (await client.get("/api/posts")).json()["pagination"]["total"] == 0


async def test_published_post_cannot_mint_and_old_link_dies_on_publish(client, auth_headers):
    post_id = await _create_post(client, auth_headers, slug="publish-after-preview")
    token = (await _mint(client, auth_headers, post_id))["token"]
    assert (await client.get(f"/api/preview/posts/{token}")).status_code == 200

    update = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"published": True},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert update.status_code == 200
    assert (await client.get(f"/api/preview/posts/{token}")).status_code == 404
    assert (await client.get("/api/posts/publish-after-preview")).status_code == 200

    rejected = await client.post(f"/api/admin/posts/{post_id}/preview-link", headers=auth_headers)
    assert rejected.status_code == 400


async def test_status_change_invalidates_existing_preview_token(client, auth_headers):
    future = (datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)).isoformat()
    post_id = await _create_post(client, auth_headers, slug="draft-to-scheduled")
    token = (await _mint(client, auth_headers, post_id))["token"]

    update = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"published": True, "publish_at": future},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert update.status_code == 200
    assert (await client.get(f"/api/preview/posts/{token}")).status_code == 404

    # A freshly minted scheduled token works, then a publish transition kills it.
    scheduled_token = (await _mint(client, auth_headers, post_id))["token"]
    assert (await client.get(f"/api/preview/posts/{scheduled_token}")).status_code == 200
    published = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"publish_at": (datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)).isoformat()},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert published.status_code == 200
    assert (await client.get(f"/api/preview/posts/{scheduled_token}")).status_code == 404


async def test_invalid_tampered_expired_and_deleted_tokens_all_404(client, auth_headers, monkeypatch):
    assert (await client.get("/api/preview/posts/not-a-token")).status_code == 404

    post_id = await _create_post(client, auth_headers, slug="tampered-preview")
    token = (await _mint(client, auth_headers, post_id))["token"]
    tampered = f"{token[:-1]}{'a' if token[-1] != 'a' else 'b'}"
    assert (await client.get(f"/api/preview/posts/{tampered}")).status_code == 404

    monkeypatch.setattr(auth, "POST_PREVIEW_EXPIRE_DAYS", -1)
    expired_token = (await _mint(client, auth_headers, post_id))["token"]
    assert (await client.get(f"/api/preview/posts/{expired_token}")).status_code == 404

    monkeypatch.setattr(auth, "POST_PREVIEW_EXPIRE_DAYS", 7)
    live_token = (await _mint(client, auth_headers, post_id))["token"]
    delete = await client.delete(f"/api/admin/posts/{post_id}", headers=auth_headers)
    assert delete.status_code == 204
    assert (await client.get(f"/api/preview/posts/{live_token}")).status_code == 404


async def test_missing_post_preview_link_404(client, auth_headers):
    assert (await client.post("/api/admin/posts/999999/preview-link", headers=auth_headers)).status_code == 404


@pytest.mark.parametrize("token", ["", " "])
async def test_blank_preview_path_is_not_a_token(client, token):
    # Path validation rejects blank/too-short tokens with 404/422 rather than a
    # 500; the exact status is FastAPI's routing contract, not a leak.
    response = await client.get(f"/api/preview/posts/{token}")
    assert response.status_code in {404, 422}
