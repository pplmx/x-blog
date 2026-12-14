import pytest

MD = "text/markdown"


async def _count_posts(client, auth_headers) -> int:
    response = await client.get("/api/admin/posts?limit=1", headers=auth_headers)
    assert response.status_code == 200
    return response.json()["pagination"]["total"]


async def _upload(client, auth_headers, text: str, *, path: str = "preview", name: str = "import.md"):
    return await client.post(
        f"/api/admin/posts/import/{path}" if path else "/api/admin/posts/import",
        files={"file": (name, text.encode(), MD)},
        headers=auth_headers,
    )


async def _create_post(client, auth_headers, *, slug: str, **overrides) -> int:
    payload = {
        "title": "Source",
        "slug": slug,
        "content": "source body",
        "published": False,
        **overrides,
    }
    response = await client.post(
        "/api/admin/posts",
        json=payload,
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


async def test_exported_markdown_round_trips_as_a_draft(client, auth_headers):
    category = await client.post("/api/categories", json={"name": "AI"}, headers=auth_headers)
    await client.post("/api/tags", json={"name": "Python"}, headers=auth_headers)
    series = await client.post(
        "/api/series",
        json={"title": "Deep Dive", "slug": "deep-dive", "description": None},
        headers=auth_headers,
    )
    published_at = "2026-01-02T03:04:05+00:00"
    source_id = await _create_post(
        client,
        auth_headers,
        slug="round-trip-source",
        title="Round trip",
        content="# Original\n\n![pic](/static/uploads/a.png)\n",
        published=True,
        publish_at=published_at,
        category_id=category.json()["id"],
        series_id=series.json()["id"],
        tags=["Python"],
    )

    exported = await client.get(f"/api/admin/posts/{source_id}/export", headers=auth_headers)
    assert exported.status_code == 200
    # Export and re-import represent moving content to a fresh instance; on
    # the same instance the source slug must be free before importing.
    deleted = await client.delete(f"/api/admin/posts/{source_id}", headers=auth_headers)
    assert deleted.status_code == 204
    before = await _count_posts(client, auth_headers)

    previewed = await _upload(client, auth_headers, exported.text, path="preview")
    assert previewed.status_code == 200, previewed.json()
    preview = previewed.json()
    assert preview == {
        "title": "Round trip",
        "slug": "round-trip-source",
        "content": "# Original\n\n![pic](/static/uploads/a.png)\n",
        "category": "AI",
        "tags": ["Python"],
        "series": "deep-dive",
        "status": "draft",
    }
    # Preview must not write.
    assert (await _count_posts(client, auth_headers)) == before

    imported = await _upload(client, auth_headers, exported.text, path="")
    assert imported.status_code == 201, imported.json()
    post_id = imported.json()["id"]
    detail = (await client.get(f"/api/admin/posts/{post_id}", headers=auth_headers)).json()
    assert detail["title"] == "Round trip"
    assert detail["slug"] == "round-trip-source"
    assert detail["content"] == "# Original\n\n![pic](/static/uploads/a.png)\n"
    assert detail["published"] is False
    assert detail["publish_at"] is None
    assert detail["category_id"] == category.json()["id"]
    assert detail["series_id"] == series.json()["id"]
    assert len(detail["tag_ids"]) == 1


async def test_missing_slug_is_derived_and_body_is_preserved(client, auth_headers):
    text = "---\ntitle: Derived Title\nstatus: published\n---\n# Body\n\ntext\n"
    response = await _upload(client, auth_headers, text, path="preview")
    assert response.status_code == 200, response.json()
    preview = response.json()
    assert preview["slug"] == "derived-title"
    assert preview["content"] == "# Body\n\ntext\n"
    assert preview["status"] == "draft"


async def test_import_rejects_malformed_frontmatter_and_bad_files(client, auth_headers):
    missing = await _upload(client, auth_headers, "# no frontmatter\n", path="preview")
    assert missing.status_code == 422
    assert "frontmatter" in missing.json()["error"]["message"]

    malformed = await _upload(client, auth_headers, "---\ntitle: [unclosed\n---\nbody\n", path="preview")
    assert malformed.status_code == 422

    huge = await _upload(
        client,
        auth_headers,
        "---\ntitle: Huge\n---\n" + "x" * 2_000_001,
        path="preview",
    )
    assert huge.status_code == 413

    wrong_type = await client.post(
        "/api/admin/posts/import/preview",
        files={"file": ("notes.txt", b"# not markdown", "text/csv")},
        headers=auth_headers,
    )
    assert wrong_type.status_code == 415

    anonymous = await client.post(
        "/api/admin/posts/import/preview",
        files={"file": ("import.md", b"---\ntitle: X\n---\nbody", MD)},
    )
    assert anonymous.status_code == 401


async def test_unknown_taxonomy_and_slug_collision_never_create_partial_posts(client, auth_headers):
    await _create_post(client, auth_headers, slug="taken-slug")
    before = await _count_posts(client, auth_headers)

    collision_text = "---\ntitle: Collision\nslug: taken-slug\n---\nbody\n"
    collision = await _upload(client, auth_headers, collision_text, path="preview")
    assert collision.status_code == 409
    assert "taken-slug" in collision.json()["error"]["message"]
    assert (await _count_posts(client, auth_headers)) == before

    unknown_text = "---\ntitle: Unknown\ncategory: Does Not Exist\ntags: [Also Missing]\n---\nbody\n"
    unknown = await _upload(client, auth_headers, unknown_text, path="preview")
    assert unknown.status_code == 422
    message = unknown.json()["error"]["message"]
    assert "category" in message
    assert "tags" in message
    assert (await _count_posts(client, auth_headers)) == before

    create_unknown = await _upload(client, auth_headers, unknown_text, path="")
    assert create_unknown.status_code == 422
    assert (await _count_posts(client, auth_headers)) == before


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Hello, World!", "hello-world"),
        ("你好", "post-"),
    ],
)
async def test_slug_derivation_matches_editor_ascii_rule(client, auth_headers, title, expected):
    text = f"---\ntitle: {title}\n---\nbody\n"
    response = await _upload(client, auth_headers, text, path="preview")
    assert response.status_code == 200, response.json()
    slug = response.json()["slug"]
    if expected.endswith("-"):
        assert slug.startswith(expected)
    else:
        assert slug == expected
