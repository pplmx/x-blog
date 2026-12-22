"""Static pages: admin CRUD + public surface.

The public surface is anonymous and no-oracle (an unpublished or unknown slug
answer the same 404), admin management is any-admin (get_current_admin — an
editor can curate pages just like categories/series), writes are rate-limited
(not asserted here), and slug collisions are 409s.
"""

from app.core.config import settings
from app.services.translations import new_translation_group_key


async def _create(
    client,
    headers,
    slug="privacy",
    title="Privacy Policy",
    content="## Data",
    published=False,
    **overrides,
):
    payload = {"slug": slug, "title": title, "content": content, "published": published, **overrides}
    return await client.post("/api/admin/pages", json=payload, headers=headers)


# --- Public surface -----------------------------------------------------------


async def test_public_get_published_page(client, auth_headers):
    await _create(client, auth_headers, slug="privacy", title="Privacy Policy", content="## Data", published=True)
    resp = await client.get("/api/pages/privacy")
    assert resp.status_code == 200
    data = resp.json()
    assert data["slug"] == "privacy"
    assert data["title"] == "Privacy Policy"
    assert data["content"] == "## Data"
    assert "updated_at" in data
    assert data["language"] == "zh"
    assert data["translations"] == []


async def test_public_page_unpublished_404(client, auth_headers):
    # A draft must be indistinguishable from a never-created page (no-oracle).
    await _create(client, auth_headers, slug="draft", published=False)
    assert (await client.get("/api/pages/draft")).status_code == 404
    assert (await client.get("/api/pages/never-existed")).status_code == 404


async def test_public_pages_list_is_published_only(client, auth_headers):
    await _create(client, auth_headers, slug="terms", title="Terms", published=True)
    await _create(client, auth_headers, slug="contact", title="Contact", published=True)
    await _create(client, auth_headers, slug="draft", title="Draft", published=False)
    resp = await client.get("/api/pages")
    assert resp.status_code == 200
    data = resp.json()
    slugs = {item["slug"] for item in data}
    assert slugs == {"terms", "contact"}
    assert "draft" not in slugs
    # The list row is identity + language only (no content body).
    for item in data:
        assert set(item.keys()) == {"slug", "title", "language"}
        assert item["language"] == "zh"


async def test_public_pages_list_language_filter_excludes_variants_and_drafts(client, auth_headers):
    zh = await _create(client, auth_headers, slug="pair-zh", title="Pair ZH", language="zh", published=True)
    en = await _create(client, auth_headers, slug="pair-en", title="Pair EN", language="en", published=True)
    await client.post(
        f"/api/admin/pages/{zh.json()['id']}/translations",
        json={"target_page_id": en.json()["id"]},
        headers=auth_headers,
    )
    await _create(client, auth_headers, slug="unpaired-en", title="Unpaired EN", language="en", published=True)
    await _create(client, auth_headers, slug="draft-en", title="Draft EN", language="en", published=False)

    unfiltered = await client.get("/api/pages")
    assert unfiltered.status_code == 200
    assert {item["slug"] for item in unfiltered.json()} == {"pair-zh", "pair-en", "unpaired-en"}

    en_only = await client.get("/api/pages", params={"language": "en"})
    assert en_only.status_code == 200
    assert {item["slug"] for item in en_only.json()} == {"pair-en", "unpaired-en"}
    assert all(item["language"] == "en" for item in en_only.json())

    zh_only = await client.get("/api/pages", params={"language": "zh"})
    assert [item["slug"] for item in zh_only.json()] == ["pair-zh"]
    assert (await client.get("/api/pages", params={"language": "fr"})).status_code == 422


# --- Admin management ---------------------------------------------------------


async def test_admin_create_page(client, auth_headers):
    resp = await _create(client, auth_headers, slug="about", title="About", content="hello", published=True)
    assert resp.status_code == 201
    data = resp.json()
    assert data["id"]
    assert data["slug"] == "about"
    assert data["published"] is True
    assert data["content"] == "hello"
    assert data["language"] == "zh"
    assert data["translation_group_key"] is None
    assert data["translations"] == []


async def test_admin_create_duplicate_slug_409(client, auth_headers):
    await _create(client, auth_headers, slug="privacy")
    resp = await _create(client, auth_headers, slug="privacy", title="Other")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "CONFLICT"


async def test_admin_create_requires_admin(client):
    assert (await _create(client, {}, slug="anon")).status_code == 401


async def test_editor_can_manage_pages(client, editor_headers):
    # get_current_admin (not superuser-only): an editor curates pages the same
    # way they curate categories/series.
    resp = await _create(client, editor_headers, slug="contact", title="Contact", published=True)
    assert resp.status_code == 201
    pid = resp.json()["id"]
    assert (await client.get("/api/pages/contact")).status_code == 200
    assert (
        await client.patch(f"/api/admin/pages/{pid}", json={"title": "Contact us"}, headers=editor_headers)
    ).status_code == 200


async def test_admin_list_includes_drafts(client, auth_headers):
    await _create(client, auth_headers, slug="published", published=True)
    await _create(client, auth_headers, slug="draft", published=False)
    resp = await client.get("/api/admin/pages", headers=auth_headers)
    assert resp.status_code == 200
    slugs = {item["slug"] for item in resp.json()}
    assert slugs == {"published", "draft"}


async def test_admin_update_fields_and_slug_swap(client, auth_headers):
    pid = (await _create(client, auth_headers, slug="privacy", title="Privacy", content="v1", published=False)).json()[
        "id"
    ]
    # Publish + edit content in one PATCH.
    resp = await client.patch(
        f"/api/admin/pages/{pid}", json={"published": True, "content": "v2"}, headers=auth_headers
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["published"] is True
    assert data["content"] == "v2"
    # Public route now serves the edited body.
    assert (await client.get("/api/pages/privacy")).json()["content"] == "v2"
    # Renaming the slug moves the public URL and 404s the old one.
    resp = await client.patch(f"/api/admin/pages/{pid}", json={"slug": "privacy-policy"}, headers=auth_headers)
    assert resp.status_code == 200
    assert (await client.get("/api/pages/privacy-policy")).status_code == 200
    assert (await client.get("/api/pages/privacy")).status_code == 404


async def test_admin_update_to_taken_slug_409(client, auth_headers):
    await _create(client, auth_headers, slug="terms", published=True)
    pid = (await _create(client, auth_headers, slug="contact", published=False)).json()["id"]
    resp = await client.patch(f"/api/admin/pages/{pid}", json={"slug": "terms"}, headers=auth_headers)
    assert resp.status_code == 409


async def test_admin_update_missing_page_404(client, auth_headers):
    resp = await client.patch("/api/admin/pages/999999", json={"title": "x"}, headers=auth_headers)
    assert resp.status_code == 404


async def test_admin_update_rejects_explicit_null_fields(client, auth_headers):
    pid = (
        await _create(
            client,
            auth_headers,
            slug="non-null-page",
            title="Original",
            content="body",
            published=True,
        )
    ).json()["id"]
    for field_name in ("title", "slug", "content", "published"):
        resp = await client.patch(
            f"/api/admin/pages/{pid}",
            json={field_name: None},
            headers=auth_headers,
        )
        assert resp.status_code == 422, (field_name, resp.text)
    page = (await client.get("/api/pages/non-null-page")).json()
    assert page["title"] == "Original"
    assert page["content"] == "body"


async def test_admin_export_page_markdown(client, auth_headers, editor_headers):
    content = "## Data\n\nBody line\n"
    created = await _create(
        client,
        auth_headers,
        slug="privacy",
        title='Privacy "Policy"',
        content=content,
        published=True,
    )
    pid = created.json()["id"]
    assert (await client.get(f"/api/admin/pages/{pid}/export")).status_code == 401
    exported = await client.get(f"/api/admin/pages/{pid}/export", headers=auth_headers)
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("text/markdown")
    assert exported.headers["content-disposition"] == 'attachment; filename="privacy.md"'
    assert exported.text == (
        "---\n"
        'kind: "page"\n'
        'title: "Privacy \\"Policy\\""\n'
        'slug: "privacy"\n'
        'status: "published"\n'
        'language: "zh"\n'
        "---\n"
        f"{content}"
    )

    draft = await _create(
        client,
        auth_headers,
        slug="draft-page",
        content="## Draft\n",
        published=False,
    )
    draft_export = await client.get(
        f"/api/admin/pages/{draft.json()['id']}/export",
        headers=editor_headers,
    )
    assert draft_export.status_code == 200
    assert 'status: "draft"' in draft_export.text
    assert "translation_group:" not in draft_export.text

    english = await _create(
        client,
        auth_headers,
        slug="privacy-en",
        title="Privacy Policy",
        language="en",
        content=content,
        published=True,
    )
    linked = await client.post(
        f"/api/admin/pages/{pid}/translations",
        json={"target_page_id": english.json()["id"]},
        headers=auth_headers,
    )
    assert linked.status_code == 200, linked.text
    group_key = linked.json()["translation_group_key"]
    paired_export = await client.get(f"/api/admin/pages/{pid}/export", headers=auth_headers)
    assert f'translation_group: "{group_key}"' in paired_export.text
    assert (await client.get("/api/admin/pages/999999/export", headers=auth_headers)).status_code == 404


async def test_admin_page_markdown_import_preview_and_create_draft(client, auth_headers, editor_headers):
    source = (
        "---\n"
        'kind: "page"\n'
        'title: "Imported Page"\n'
        'slug: "imported-page"\n'
        'status: "published"\n'
        'language: "en"\n'
        "---\n"
        "## Imported\n\nBody\n"
    )
    files = {"file": ("imported-page.md", source, "text/markdown")}
    assert (await client.post("/api/admin/pages/import/preview", files=files)).status_code == 401
    preview = await client.post("/api/admin/pages/import/preview", files=files, headers=editor_headers)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        "title": "Imported Page",
        "slug": "imported-page",
        "content": "## Imported\n\nBody\n",
        "status": "draft",
        "language": "en",
        "translation_group": None,
        "joins_existing_translation_group": False,
    }
    assert (await client.get("/api/pages/imported-page")).status_code == 404

    imported = await client.post("/api/admin/pages/import", files=files, headers=editor_headers)
    assert imported.status_code == 201, imported.text
    assert imported.json()["language"] == "en"
    # Import always creates a draft, even when frontmatter says published.
    assert (await client.get("/api/pages/imported-page")).status_code == 404
    listed = await client.get("/api/admin/pages", headers=auth_headers)
    created = next(page for page in listed.json() if page["slug"] == "imported-page")
    assert created["published"] is False
    assert created["language"] == "en"
    assert created["content"] == "## Imported\n\nBody\n"

    conflict = await client.post("/api/admin/pages/import/preview", files=files, headers=auth_headers)
    assert conflict.status_code == 409
    assert "Slug 'imported-page' already exists" in conflict.json()["error"]["message"]
    assert (await client.post("/api/admin/pages/import", files=files, headers=auth_headers)).status_code == 409


async def test_admin_page_markdown_import_validates_contract_and_groups(client, auth_headers):
    bad_cases = [
        ('---\ntitle: "Missing kind"\nslug: "missing-kind"\n---\nbody', "kind"),
        (
            '---\nkind: "post"\ntitle: "Wrong kind"\nslug: "wrong-kind"\n---\nbody',
            "kind",
        ),
        (
            '---\nkind: "page"\ntitle: "Unknown"\nslug: "unknown"\ncategory: "AI"\n---\nbody',
            "unknown field",
        ),
        (
            '---\nkind: "page"\nslug: "missing-title"\n---\nbody',
            "title",
        ),
        (
            '---\nkind: "page"\ntitle: "Bad Lang"\nslug: "bad-lang"\nlanguage: "fr"\n---\nbody',
            "language",
        ),
        (
            '---\nkind: "page"\ntitle: "Bad Status"\nslug: "bad-status"\nstatus: "archived"\n---\nbody',
            "status",
        ),
    ]
    for source, expected in bad_cases:
        response = await client.post(
            "/api/admin/pages/import/preview",
            files={"file": ("page.md", source, "text/markdown")},
            headers=auth_headers,
        )
        assert response.status_code == 422, (expected, response.text)
        assert expected in response.json()["error"]["message"]

    group_key = new_translation_group_key()
    existing = await _create(
        client,
        auth_headers,
        slug="group-zh",
        language="zh",
        translation_group_key=group_key,
    )
    assert existing.status_code == 201, existing.text
    join_source = (
        "---\n"
        'kind: "page"\n'
        'title: "Group English"\n'
        'slug: "group-en"\n'
        'language: "en"\n'
        f'translation_group: "{group_key}"\n'
        "---\n"
        "English body\n"
    )
    join_preview = await client.post(
        "/api/admin/pages/import/preview",
        files={"file": ("group-en.md", join_source, "text/markdown")},
        headers=auth_headers,
    )
    assert join_preview.status_code == 200, join_preview.text
    assert join_preview.json()["joins_existing_translation_group"] is True
    assert join_preview.json()["translation_group"] == group_key
    imported = await client.post(
        "/api/admin/pages/import",
        files={"file": ("group-en.md", join_source, "text/markdown")},
        headers=auth_headers,
    )
    assert imported.status_code == 201, imported.text

    duplicate_language = join_source.replace('slug: "group-en"', 'slug: "group-en-2"')
    assert (
        await client.post(
            "/api/admin/pages/import/preview",
            files={"file": ("dup.md", duplicate_language, "text/markdown")},
            headers=auth_headers,
        )
    ).status_code == 409


async def test_admin_page_markdown_import_rejects_non_markdown_uploads(client, auth_headers):
    body = '---\nkind: "page"\ntitle: "Valid"\nslug: "valid-page"\n---\nbody\n'
    wrong_extension = await client.post(
        "/api/admin/pages/import/preview",
        files={"file": ("notes.txt", body, "text/markdown")},
        headers=auth_headers,
    )
    assert wrong_extension.status_code == 415
    wrong_mime = await client.post(
        "/api/admin/pages/import/preview",
        files={"file": ("notes.md", body, "image/png")},
        headers=auth_headers,
    )
    assert wrong_mime.status_code == 415


async def test_admin_delete_removes_public_page(client, auth_headers):
    pid = (await _create(client, auth_headers, slug="changelog", title="Changelog", published=True)).json()["id"]
    assert (await client.get("/api/pages/changelog")).status_code == 200
    resp = await client.delete(f"/api/admin/pages/{pid}", headers=auth_headers)
    assert resp.status_code == 204
    assert (await client.get("/api/pages/changelog")).status_code == 404
    assert (await client.delete(f"/api/admin/pages/{pid}", headers=auth_headers)).status_code == 404


async def test_admin_delete_requires_admin(client):
    assert (await client.delete("/api/admin/pages/1")).status_code == 401


# --- Content language ---------------------------------------------------------


async def test_page_language_defaults_to_configured_language(client, auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "default_post_language", "en")
    created = await _create(client, auth_headers, slug="configured-default", published=True)
    assert created.status_code == 201
    assert created.json()["language"] == "en"
    assert (await client.get("/api/pages/configured-default")).json()["language"] == "en"


async def test_page_language_validation_and_admin_filter(client, auth_headers):
    invalid = await _create(client, auth_headers, slug="invalid-language", language="fr")
    assert invalid.status_code == 422
    assert (await client.get("/api/pages/invalid-language")).status_code == 404

    zh = await _create(client, auth_headers, slug="zh-page", language="zh", published=True)
    en = await _create(client, auth_headers, slug="en-page", language="en", published=True)
    assert zh.status_code == en.status_code == 201

    filtered = await client.get("/api/admin/pages", params={"language": "en"}, headers=auth_headers)
    assert filtered.status_code == 200
    assert [page["slug"] for page in filtered.json()] == ["en-page"]
    assert filtered.json()[0]["language"] == "en"

    zh_filtered = await client.get("/api/admin/pages", params={"language": "zh"}, headers=auth_headers)
    assert [page["slug"] for page in zh_filtered.json()] == ["zh-page"]

    invalid_filter = await client.get("/api/admin/pages", params={"language": "fr"}, headers=auth_headers)
    assert invalid_filter.status_code == 422

    pid = en.json()["id"]
    bad_update = await client.patch(
        f"/api/admin/pages/{pid}",
        json={"language": "de"},
        headers=auth_headers,
    )
    assert bad_update.status_code == 422
    assert (await client.get("/api/pages/en-page")).json()["language"] == "en"


# --- Translation pairing ------------------------------------------------------


async def test_page_translation_group_key_validation_and_conflict_is_atomic(client, auth_headers):
    group_key = new_translation_group_key()

    invalid_create = await _create(
        client,
        auth_headers,
        slug="bad-group-create",
        translation_group_key="not-a-valid-key",
    )
    assert invalid_create.status_code == 422
    assert invalid_create.json()["error"]["message"]
    assert (await client.get("/api/admin/pages", headers=auth_headers)).json() == []

    first = await _create(
        client,
        auth_headers,
        slug="group-zh",
        language="zh",
        translation_group_key=group_key,
    )
    assert first.status_code == 201, first.text
    second = await _create(
        client,
        auth_headers,
        slug="group-en",
        language="en",
        translation_group_key=group_key,
    )
    assert second.status_code == 201, second.text

    conflicting_create = await _create(
        client,
        auth_headers,
        slug="group-zh-duplicate",
        language="zh",
        translation_group_key=group_key,
    )
    assert conflicting_create.status_code == 422
    assert "language" in conflicting_create.json()["error"]["message"].lower()
    assert (await client.get("/api/pages/group-zh-duplicate")).status_code == 404

    conflicting_patch = await client.patch(
        f"/api/admin/pages/{second.json()['id']}",
        json={"language": "zh"},
        headers=auth_headers,
    )
    assert conflicting_patch.status_code == 422
    listed = {page["slug"]: page for page in (await client.get("/api/admin/pages", headers=auth_headers)).json()}
    assert listed["group-en"]["language"] == "en"

    invalid_patch = await client.patch(
        f"/api/admin/pages/{second.json()['id']}",
        json={"translation_group_key": "BAD"},
        headers=auth_headers,
    )
    assert invalid_patch.status_code == 422
    listed = {page["slug"]: page for page in (await client.get("/api/admin/pages", headers=auth_headers)).json()}
    assert listed["group-en"]["translation_group_key"] == group_key


async def test_link_and_unlink_existing_page_translations(client, auth_headers):
    source = await _create(client, auth_headers, slug="pair-zh", language="zh", published=True)
    target = await _create(client, auth_headers, slug="pair-en", language="en", published=False)

    linked = await client.post(
        f"/api/admin/pages/{source.json()['id']}/translations",
        json={"target_slug": "pair-en"},
        headers=auth_headers,
    )
    assert linked.status_code == 200, linked.text
    body = linked.json()
    group_key = body["translation_group_key"]
    assert group_key
    assert body["translations"] == [
        {
            "id": target.json()["id"],
            "title": "Privacy Policy",
            "slug": "pair-en",
            "language": "en",
            "status": "draft",
        }
    ]

    admin_list = {page["slug"]: page for page in (await client.get("/api/admin/pages", headers=auth_headers)).json()}
    assert admin_list["pair-zh"]["translation_group_key"] == group_key
    assert admin_list["pair-zh"]["translations"][0]["id"] == target.json()["id"]
    assert admin_list["pair-en"]["translation_group_key"] == group_key
    assert admin_list["pair-en"]["translations"][0]["id"] == source.json()["id"]

    unlinked = await client.delete(f"/api/admin/pages/{source.json()['id']}/translations", headers=auth_headers)
    assert unlinked.status_code == 204
    admin_list = {page["slug"]: page for page in (await client.get("/api/admin/pages", headers=auth_headers)).json()}
    assert admin_list["pair-zh"]["translation_group_key"] is None
    assert admin_list["pair-en"]["translation_group_key"] is None
    assert admin_list["pair-zh"]["translations"] == []
    assert admin_list["pair-en"]["translations"] == []


async def test_link_page_translation_conflicts_are_422_and_atomic(client, auth_headers):
    source = await _create(client, auth_headers, slug="conflict-zh", language="zh")
    english = await _create(client, auth_headers, slug="conflict-en", language="en")
    another_english = await _create(client, auth_headers, slug="conflict-en-2", language="en")
    same_language = await _create(client, auth_headers, slug="conflict-zh-2", language="zh")

    first = await client.post(
        f"/api/admin/pages/{source.json()['id']}/translations",
        json={"target_page_id": english.json()["id"]},
        headers=auth_headers,
    )
    assert first.status_code == 200, first.text
    before = {page["slug"]: page for page in (await client.get("/api/admin/pages", headers=auth_headers)).json()}

    duplicate = await client.post(
        f"/api/admin/pages/{source.json()['id']}/translations",
        json={"target_page_id": another_english.json()["id"]},
        headers=auth_headers,
    )
    assert duplicate.status_code == 422
    assert "language" in duplicate.json()["error"]["message"].lower()

    same_lang = await client.post(
        f"/api/admin/pages/{source.json()['id']}/translations",
        json={"target_page_id": same_language.json()["id"]},
        headers=auth_headers,
    )
    assert same_lang.status_code == 422

    self_link = await client.post(
        f"/api/admin/pages/{source.json()['id']}/translations",
        json={"target_page_id": source.json()["id"]},
        headers=auth_headers,
    )
    assert self_link.status_code == 422

    other_zh = await _create(client, auth_headers, slug="other-group-zh", language="zh")
    other_en = await _create(client, auth_headers, slug="other-group-en", language="en")
    other_link = await client.post(
        f"/api/admin/pages/{other_zh.json()['id']}/translations",
        json={"target_page_id": other_en.json()["id"]},
        headers=auth_headers,
    )
    assert other_link.status_code == 200

    different_group = await client.post(
        f"/api/admin/pages/{source.json()['id']}/translations",
        json={"target_page_id": other_en.json()["id"]},
        headers=auth_headers,
    )
    assert different_group.status_code == 422

    after = {page["slug"]: page for page in (await client.get("/api/admin/pages", headers=auth_headers)).json()}
    for slug in ("conflict-zh", "conflict-en", "conflict-en-2", "conflict-zh-2"):
        assert after[slug]["translation_group_key"] == before[slug]["translation_group_key"]
        assert after[slug]["translations"] == before[slug]["translations"]


async def test_create_page_translation_draft_and_public_filtering(client, auth_headers):
    source = await _create(
        client,
        auth_headers,
        slug="translate-zh",
        title="Terms",
        content="# Terms",
        language="zh",
        published=True,
    )
    source_id = source.json()["id"]

    created = await client.post(
        f"/api/admin/pages/{source_id}/translations/new",
        json={},
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["language"] == "en"
    draft_id = created.json()["id"]

    admin_list = {page["slug"]: page for page in (await client.get("/api/admin/pages", headers=auth_headers)).json()}
    draft = admin_list["translate-zh-en"]
    assert draft["id"] == draft_id
    assert draft["published"] is False
    assert draft["translation_group_key"] == admin_list["translate-zh"]["translation_group_key"]
    assert admin_list["translate-zh"]["translations"] == [
        {
            "id": draft_id,
            "title": "Terms",
            "slug": "translate-zh-en",
            "language": "en",
            "status": "draft",
        }
    ]

    duplicate = await client.post(
        f"/api/admin/pages/{source_id}/translations/new",
        json={"language": "en"},
        headers=auth_headers,
    )
    assert duplicate.status_code == 422, duplicate.text
    same_language = await client.post(
        f"/api/admin/pages/{source_id}/translations/new",
        json={"language": "zh"},
        headers=auth_headers,
    )
    assert same_language.status_code == 422, (same_language.status_code, same_language.text)

    # Draft translation is invisible publicly (and its own slug 404s).
    public_source = await client.get("/api/pages/translate-zh")
    assert public_source.status_code == 200
    assert public_source.json()["language"] == "zh"
    assert public_source.json()["translations"] == []
    assert (await client.get("/api/pages/translate-zh-en")).status_code == 404

    published = await client.patch(
        f"/api/admin/pages/{draft_id}",
        json={"published": True},
        headers=auth_headers,
    )
    assert published.status_code == 200

    public_source = (await client.get("/api/pages/translate-zh")).json()
    assert public_source["translations"] == [
        {"language": "en", "slug": "translate-zh-en", "title": "Terms", "ai_assisted": False}
    ]
    public_en = (await client.get("/api/pages/translate-zh-en")).json()
    assert public_en["language"] == "en"
    assert public_en["translations"] == [
        {"language": "zh", "slug": "translate-zh", "title": "Terms", "ai_assisted": False}
    ]

    await client.patch(f"/api/admin/pages/{draft_id}", json={"published": False}, headers=auth_headers)
    assert (await client.get("/api/pages/translate-zh")).json()["translations"] == []


async def test_delete_and_patch_clear_orphan_page_translation_keys(client, auth_headers):
    zh = await _create(client, auth_headers, slug="orphan-zh", language="zh", published=True)
    en = await _create(client, auth_headers, slug="orphan-en", language="en", published=True)
    linked = await client.post(
        f"/api/admin/pages/{zh.json()['id']}/translations",
        json={"target_page_id": en.json()["id"]},
        headers=auth_headers,
    )
    assert linked.status_code == 200

    assert (await client.delete(f"/api/admin/pages/{en.json()['id']}", headers=auth_headers)).status_code == 204
    admin_list = {page["slug"]: page for page in (await client.get("/api/admin/pages", headers=auth_headers)).json()}
    assert admin_list["orphan-zh"]["translation_group_key"] is None
    assert admin_list["orphan-zh"]["translations"] == []
    assert (await client.get("/api/pages/orphan-zh")).json()["translations"] == []

    # PATCH explicit null is the unlink path and clears the remaining peer too.
    zh2 = await _create(client, auth_headers, slug="patch-zh", language="zh")
    en2 = await _create(client, auth_headers, slug="patch-en", language="en")
    await client.post(
        f"/api/admin/pages/{zh2.json()['id']}/translations",
        json={"target_page_id": en2.json()["id"]},
        headers=auth_headers,
    )
    cleared = await client.patch(
        f"/api/admin/pages/{zh2.json()['id']}",
        json={"translation_group_key": None},
        headers=auth_headers,
    )
    assert cleared.status_code == 200
    assert cleared.json()["translation_group_key"] is None
    admin_list = {page["slug"]: page for page in (await client.get("/api/admin/pages", headers=auth_headers)).json()}
    assert admin_list["patch-zh"]["translation_group_key"] is None
    assert admin_list["patch-en"]["translation_group_key"] is None
