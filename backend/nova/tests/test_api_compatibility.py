"""Contract for the legacy numeric-id read alias."""

from __future__ import annotations


async def test_numeric_id_stays_a_read_alias_and_surfaces_canonical_slug(client, auth_headers):
    created = await client.post(
        "/api/posts",
        json={
            "title": "Compatibility Post",
            "slug": "compat-post",
            "content": "Body",
            "published": True,
        },
        headers=auth_headers,
    )
    assert created.status_code == 201
    post_id = created.json()["id"]

    by_id = await client.get(f"/api/posts/{post_id}")
    by_slug = await client.get("/api/posts/compat-post")

    assert by_id.status_code == 200
    assert by_slug.status_code == 200
    assert by_id.json() == by_slug.json()
    assert by_id.headers["X-API-Version"] == "1"
    assert by_id.headers["Deprecation"] == "true"
    assert by_id.headers["Link"] == '</api/posts/compat-post>; rel="canonical"'
    assert by_slug.headers["X-API-Version"] == "1"
    assert "Deprecation" not in by_slug.headers
