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
        "language": "zh",
        "translation_group": None,
        "joins_existing_translation_group": False,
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


async def test_missing_language_v1_file_uses_default_language(client, auth_headers):
    text = "---\ntitle: Legacy v1\nslug: legacy-v1\n---\nbody\n"
    response = await _upload(client, auth_headers, text, path="preview")
    assert response.status_code == 200, response.json()
    preview = response.json()
    assert preview["language"] == "zh"
    assert preview["translation_group"] is None
    assert preview["joins_existing_translation_group"] is False

    imported = await _upload(client, auth_headers, text, path="")
    assert imported.status_code == 201, imported.json()
    detail = (await client.get(f"/api/admin/posts/{imported.json()['id']}", headers=auth_headers)).json()
    assert detail["language"] == "zh"


@pytest.mark.parametrize("first_language", ["en", "zh"])
async def test_exported_translation_pair_round_trips_in_either_order(client, auth_headers, first_language):
    zh_id = await _create_post(client, auth_headers, slug="pair-zh", language="zh", content="中文正文")
    en_id = await _create_post(client, auth_headers, slug="pair-en", language="en", content="English body")
    linked = await client.post(
        f"/api/admin/posts/{zh_id}/translations",
        json={"target_post_id": en_id},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200, linked.json()
    group_key = linked.json()["translation_group_key"]

    exports = {
        "zh": (await client.get(f"/api/admin/posts/{zh_id}/export", headers=auth_headers)).text,
        "en": (await client.get(f"/api/admin/posts/{en_id}/export", headers=auth_headers)).text,
    }
    for exported_text in exports.values():
        assert f'translation_group: "{group_key}"' in exported_text

    await client.delete(f"/api/admin/posts/{zh_id}", headers=auth_headers)
    await client.delete(f"/api/admin/posts/{en_id}", headers=auth_headers)

    second_language = "zh" if first_language == "en" else "en"
    first = await _upload(client, auth_headers, exports[first_language], path="preview")
    assert first.status_code == 200, first.json()
    first_preview = first.json()
    assert first_preview["language"] == first_language
    assert first_preview["translation_group"] == group_key
    assert first_preview["joins_existing_translation_group"] is False
    first_import = await _upload(client, auth_headers, exports[first_language], path="")
    assert first_import.status_code == 201, first_import.json()

    second = await _upload(client, auth_headers, exports[second_language], path="preview")
    assert second.status_code == 200, second.json()
    second_preview = second.json()
    assert second_preview["language"] == second_language
    assert second_preview["translation_group"] == group_key
    assert second_preview["joins_existing_translation_group"] is True
    second_import = await _upload(client, auth_headers, exports[second_language], path="")
    assert second_import.status_code == 201, second_import.json()

    first_detail = (await client.get(f"/api/admin/posts/{first_import.json()['id']}", headers=auth_headers)).json()
    second_detail = (await client.get(f"/api/admin/posts/{second_import.json()['id']}", headers=auth_headers)).json()
    assert first_detail["language"] == first_language
    assert second_detail["language"] == second_language
    assert first_detail["translation_group_key"] == group_key
    assert second_detail["translation_group_key"] == group_key
    assert first_detail["translations"][0]["slug"] == second_detail["slug"]
    assert second_detail["translations"][0]["slug"] == first_detail["slug"]
    assert first_detail["published"] is False
    assert second_detail["published"] is False


async def test_import_rejects_invalid_language_and_translation_group(client, auth_headers):
    before = await _count_posts(client, auth_headers)
    for text, field in (
        ("---\ntitle: B\nslug: bad-lang-1\nlanguage: fr\n---\nbody\n", "language"),
        ("---\ntitle: B\nslug: bad-lang-2\nlanguage: 123\n---\nbody\n", "language"),
        ("---\ntitle: B\nslug: bad-group-1\ntranslation_group: nope\n---\nbody\n", "translation_group"),
        (
            "---\ntitle: B\nslug: bad-group-2\ntranslation_group: ABCDEF0123456789ABCDEF0123456789\n---\nbody\n",
            "translation_group",
        ),
    ):
        preview = await _upload(client, auth_headers, text, path="preview")
        assert preview.status_code == 422, (text, preview.text)
        assert field in preview.json()["error"]["message"], preview.json()
        imported = await _upload(client, auth_headers, text, path="")
        assert imported.status_code == 422, (text, imported.text)
    assert (await _count_posts(client, auth_headers)) == before


async def test_import_duplicate_language_in_group_conflicts_without_mutation(client, auth_headers):
    group_key = "0123456789abcdef0123456789abcdef"
    first = (
        "---\ntitle: First ZH\nslug: group-first-zh\nlanguage: zh\ntranslation_group: " + group_key + "\n---\nbody\n"
    )
    imported = await _upload(client, auth_headers, first, path="")
    assert imported.status_code == 201, imported.json()
    before = await _count_posts(client, auth_headers)

    dup = (
        "---\ntitle: Second ZH\nslug: group-second-zh\nlanguage: zh\ntranslation_group: " + group_key + "\n---\nbody\n"
    )
    preview = await _upload(client, auth_headers, dup, path="preview")
    assert preview.status_code == 409
    assert "already contains a post" in preview.json()["error"]["message"]
    create = await _upload(client, auth_headers, dup, path="")
    assert create.status_code == 409
    assert (await _count_posts(client, auth_headers)) == before


async def test_missing_slug_is_derived_and_body_is_preserved(client, auth_headers):
    text = "---\ntitle: Derived Title\nstatus: published\n---\n# Body\n\ntext\n"
    response = await _upload(client, auth_headers, text, path="preview")
    assert response.status_code == 200, response.json()
    preview = response.json()
    assert preview["slug"] == "derived-title"
    assert preview["content"] == "# Body\n\ntext\n"
    assert preview["status"] == "draft"


async def test_explicit_numeric_slug_is_accepted(client, auth_headers):
    text = '---\ntitle: "Numeric"\nslug: "2026"\n---\nbody\n'
    response = await _upload(client, auth_headers, text, path="preview")
    assert response.status_code == 200, response.json()
    assert response.json()["slug"] == "2026"


async def test_crlf_frontmatter_is_accepted_and_body_line_endings_preserved(client, auth_headers):
    text = "---\r\ntitle: Windows File\r\n---\r\n# Body\r\n\r\nline\r\n"
    response = await _upload(client, auth_headers, text, path="preview")
    assert response.status_code == 200, response.json()
    preview = response.json()
    assert preview["title"] == "Windows File"
    assert preview["slug"] == "windows-file"
    assert preview["content"] == "# Body\r\n\r\nline\r\n"


async def test_missing_title_reports_the_field_name(client, auth_headers):
    for text in ("---\ntitle: null\n---\nbody\n", "---\nslug: no-title-slug\n---\nbody\n"):
        response = await _upload(client, auth_headers, text, path="preview")
        assert response.status_code == 422
        assert "title" in response.json()["error"]["message"]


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

    wrong_extension = await client.post(
        "/api/admin/posts/import/preview",
        files={"file": ("notes.txt", b"---\ntitle: X\n---\nbody", MD)},
        headers=auth_headers,
    )
    assert wrong_extension.status_code == 415

    wrong_mime = await client.post(
        "/api/admin/posts/import/preview",
        files={"file": ("notes.md", b"---\ntitle: X\n---\nbody", "image/png")},
        headers=auth_headers,
    )
    assert wrong_mime.status_code == 415

    parameterized_mime = await client.post(
        "/api/admin/posts/import/preview",
        files={"file": ("notes.md", b"---\ntitle: X\n---\nbody", "text/markdown; charset=utf-8")},
        headers=auth_headers,
    )
    assert parameterized_mime.status_code == 200, parameterized_mime.json()

    anonymous = await client.post(
        "/api/admin/posts/import/preview",
        files={"file": ("import.md", b"---\ntitle: X\n---\nbody", MD)},
    )
    assert anonymous.status_code == 401


async def test_import_rejects_nul_control_and_nonstring_forms(client, auth_headers):
    for text, field in (
        ('---\ntitle: "bad\\u0000title"\n---\nbody\n', "title"),
        ("---\ntitle: Bad body\n---\nbody\u0000truncated\n", "content"),
        ('---\ntitle: T\ncategory: "cat\\u0000x"\n---\nbody\n', "category"),
        ("---\ntitle: T\ntags: [null]\n---\nbody\n", "tags"),
        ("---\n1: x\ntitle: T\n---\nbody\n", "frontmatter"),
        ("---\ntitle: T\nslug: Bad Slug\n---\nbody\n", "slug"),
    ):
        response = await _upload(client, auth_headers, text, path="preview")
        assert response.status_code == 422, (text, response.text)
        assert field in response.json()["error"]["message"], response.json()
        created = await _upload(client, auth_headers, text, path="")
        assert created.status_code == 422, (text, created.text)


async def test_empty_body_round_trips_as_a_draft(client, auth_headers):
    source_id = await _create_post(
        client,
        auth_headers,
        slug="empty-body-source",
        title="Empty body",
        content="",
    )
    exported = await client.get(f"/api/admin/posts/{source_id}/export", headers=auth_headers)
    assert exported.status_code == 200
    await client.delete(f"/api/admin/posts/{source_id}", headers=auth_headers)

    previewed = await _upload(client, auth_headers, exported.text, path="preview")
    assert previewed.status_code == 200, previewed.json()
    assert previewed.json()["content"] == ""
    imported = await _upload(client, auth_headers, exported.text, path="")
    assert imported.status_code == 201, imported.json()
    detail = (await client.get(f"/api/admin/posts/{imported.json()['id']}", headers=auth_headers)).json()
    assert detail["content"] == ""
    assert detail["published"] is False


async def test_oversized_tag_list_and_frontmatter_are_rejected(client, auth_headers):
    many_tags = ", ".join(f"t{i}" for i in range(51))
    tags_response = await _upload(
        client,
        auth_headers,
        f"---\ntitle: Too many\ntags: [{many_tags}]\n---\nbody\n",
        path="preview",
    )
    assert tags_response.status_code == 422
    assert "tags" in tags_response.json()["error"]["message"]

    huge_frontmatter = "x" * 64_001
    huge = await _upload(
        client,
        auth_headers,
        f"---\ntitle: Huge\nnotes: {huge_frontmatter}\n---\nbody\n",
        path="preview",
    )
    assert huge.status_code == 422
    assert "frontmatter" in huge.json()["error"]["message"]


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
        ("foo_bar", "foobar"),
        ("你好", "post-dzq5"),
        ("🚀", "post-1202r"),
        ("2026", "2026"),
    ],
)
async def test_slug_derivation_matches_editor_ascii_rule(client, auth_headers, title, expected):
    text = f'---\ntitle: "{title}"\n---\nbody\n'
    response = await _upload(client, auth_headers, text, path="preview")
    assert response.status_code == 200, response.json()
    assert response.json()["slug"] == expected


async def test_import_conflict_with_linked_group_returns_409_without_writing(client, auth_headers):
    zh_id = await _create_post(client, auth_headers, slug="import-group-zh", language="zh")
    en_id = await _create_post(client, auth_headers, slug="import-group-en", language="en")
    linked = await client.post(
        f"/api/admin/posts/{zh_id}/translations",
        json={"target_post_id": en_id},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200, linked.json()
    group_key = linked.json()["translation_group_key"]
    before = await _count_posts(client, auth_headers)

    text = (
        f"---\ntitle: Duplicate EN\nslug: import-group-en-2\nlanguage: en\ntranslation_group: {group_key}\n---\nbody\n"
    )
    preview = await _upload(client, auth_headers, text, path="preview")
    assert preview.status_code == 409, preview.text
    assert "already contains a post" in preview.json()["error"]["message"]
    created = await _upload(client, auth_headers, text, path="")
    assert created.status_code == 409, created.text
    assert (await _count_posts(client, auth_headers)) == before
