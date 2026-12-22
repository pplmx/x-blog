async def _create(
    client,
    auth_headers,
    *,
    slug: str,
    language: str = "zh",
    published: bool = False,
    **overrides,
) -> dict:
    payload = {
        "title": f"Title {slug}",
        "slug": slug,
        "language": language,
        "content": f"# {slug}",
        "published": published,
        **overrides,
    }
    response = await client.post(
        "/api/admin/posts",
        json=payload,
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.json()
    return response.json()


async def _admin_detail(client, auth_headers, post_id: int) -> dict:
    response = await client.get(f"/api/admin/posts/{post_id}", headers=auth_headers)
    assert response.status_code == 200, response.json()
    return response.json()


async def _link(client, auth_headers, source_id: int, target_id: int):
    return await client.post(
        f"/api/admin/posts/{source_id}/translations",
        json={"target_post_id": target_id},
        headers={**auth_headers, "Content-Type": "application/json"},
    )


async def test_link_existing_translations_by_slug_and_unlink(client, auth_headers):
    source = await _create(client, auth_headers, slug="translation-zh", language="zh")
    target = await _create(client, auth_headers, slug="translation-en", language="en")

    linked = await client.post(
        f"/api/admin/posts/{source['id']}/translations",
        json={"target_slug": "translation-en"},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200, linked.json()
    body = linked.json()
    assert body["translation_group_key"]
    assert body["translations"] == [
        {
            "id": target["id"],
            "title": "Title translation-en",
            "slug": "translation-en",
            "language": "en",
            "status": "draft",
            "ai_assisted": False,
        }
    ]

    source_detail = await _admin_detail(client, auth_headers, source["id"])
    assert source_detail["translation_group_key"] == body["translation_group_key"]
    assert source_detail["translations"][0]["id"] == target["id"]
    target_detail = await _admin_detail(client, auth_headers, target["id"])
    assert target_detail["translations"][0]["id"] == source["id"]

    unlinked = await client.delete(f"/api/admin/posts/{source['id']}/translations", headers=auth_headers)
    assert unlinked.status_code == 204
    assert (await _admin_detail(client, auth_headers, source["id"]))["translations"] == []
    target_after = await _admin_detail(client, auth_headers, target["id"])
    assert target_after["translations"] == []
    assert target_after["translation_group_key"] is None


async def test_linking_duplicate_language_is_422_and_atomic(client, auth_headers):
    source = await _create(client, auth_headers, slug="dup-zh", language="zh")
    english = await _create(client, auth_headers, slug="dup-en", language="en")
    another_english = await _create(client, auth_headers, slug="dup-en-2", language="en")

    first = await _link(client, auth_headers, source["id"], english["id"])
    assert first.status_code == 200
    before = await _admin_detail(client, auth_headers, source["id"])

    duplicate = await _link(client, auth_headers, source["id"], another_english["id"])
    assert duplicate.status_code == 422
    assert "language" in duplicate.json()["error"]["message"].lower()

    after = await _admin_detail(client, auth_headers, source["id"])
    after_other = await _admin_detail(client, auth_headers, another_english["id"])
    assert after["translations"] == before["translations"]
    assert after["translation_group_key"] == before["translation_group_key"]
    assert after_other["translation_group_key"] is None
    assert after_other["translations"] == []

    same_language = await _create(client, auth_headers, slug="dup-zh-2", language="zh")
    rejected = await _link(client, auth_headers, source["id"], same_language["id"])
    assert rejected.status_code == 422


async def test_changing_language_into_existing_group_language_is_422(client, auth_headers):
    zh = await _create(client, auth_headers, slug="lang-conflict-zh", language="zh")
    en = await _create(client, auth_headers, slug="lang-conflict-en", language="en")
    assert (await _link(client, auth_headers, zh["id"], en["id"])).status_code == 200

    response = await client.put(
        f"/api/admin/posts/{en['id']}",
        json={"language": "zh"},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert (await _admin_detail(client, auth_headers, en["id"]))["language"] == "en"


async def test_create_translation_draft_joins_group_and_is_not_published(client, auth_headers):
    source = await _create(client, auth_headers, slug="source-zh", language="zh", published=True)

    created = await client.post(
        f"/api/admin/posts/{source['id']}/translations/new",
        json={},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert created.status_code == 201, created.json()
    assert created.json()["language"] == "en"
    draft_detail = await _admin_detail(client, auth_headers, created.json()["id"])
    assert draft_detail["published"] is False
    assert draft_detail["language"] == "en"
    assert draft_detail["translation_group_key"]
    assert draft_detail["slug"] == "source-zh-en"

    source_detail = await _admin_detail(client, auth_headers, source["id"])
    assert source_detail["translation_group_key"] == draft_detail["translation_group_key"]
    assert source_detail["translations"][0]["id"] == draft_detail["id"]
    assert source_detail["translations"][0]["status"] == "draft"

    # One post per language in the group: a second English translation fails.
    duplicate = await client.post(
        f"/api/admin/posts/{source['id']}/translations/new",
        json={"language": "en"},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert duplicate.status_code == 422
    assert (await _admin_detail(client, auth_headers, source["id"]))["translations"][0]["id"] == draft_detail["id"]

    same_source_language = await client.post(
        f"/api/admin/posts/{source['id']}/translations/new",
        json={"language": "zh"},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert same_source_language.status_code == 422


async def test_create_post_with_translation_of_id_links_atomically(client, auth_headers):
    source = await _create(client, auth_headers, slug="direct-source", language="zh")
    response = await client.post(
        "/api/admin/posts",
        json={
            "title": "Direct English",
            "slug": "direct-source-en",
            "language": "en",
            "content": "# Direct English",
            "translation_of_id": source["id"],
        },
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.json()
    source_detail = await _admin_detail(client, auth_headers, source["id"])
    assert source_detail["translations"][0]["id"] == response.json()["id"]

    same_language = await client.post(
        "/api/admin/posts",
        json={
            "title": "Bad translation",
            "slug": "direct-source-zh-2",
            "language": "zh",
            "content": "# Bad",
            "translation_of_id": source["id"],
        },
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert same_language.status_code == 422


async def test_public_detail_exposes_only_published_translations(client, auth_headers):
    zh = await _create(client, auth_headers, slug="public-zh", language="zh", published=True)
    en = await _create(client, auth_headers, slug="public-en", language="en")
    await _link(client, auth_headers, zh["id"], en["id"])

    public_zh = await client.get("/api/posts/public-zh")
    assert public_zh.status_code == 200
    assert public_zh.json()["language"] == "zh"
    assert public_zh.json()["translations"] == []

    # Still draft: the public page must not disclose it.
    assert (await client.get("/api/posts/public-en")).status_code == 404

    await client.put(
        f"/api/admin/posts/{en['id']}",
        json={"published": True},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    public_zh = await client.get("/api/posts/public-zh")
    assert public_zh.json()["translations"] == [
        {"language": "en", "slug": "public-en", "title": "Title public-en", "ai_assisted": False}
    ]
    public_en = await client.get("/api/posts/public-en")
    assert public_en.status_code == 200
    assert public_en.json()["translations"] == [
        {"language": "zh", "slug": "public-zh", "title": "Title public-zh", "ai_assisted": False}
    ]

    # Scheduled translation in the future is still invisible.
    future = "2099-01-01T00:00:00"
    await client.put(
        f"/api/admin/posts/{en['id']}",
        json={"publish_at": future},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert (await client.get("/api/posts/public-zh")).json()["translations"] == []

    # Preview responses carry no public translation switcher data.
    draft_preview = await client.post(f"/api/admin/posts/{zh['id']}/preview-link", headers=auth_headers)
    # zh is still published -> minting a preview is rejected; use a fresh draft group.
    assert draft_preview.status_code == 400
    draft_source = await _create(client, auth_headers, slug="preview-source", language="zh")
    minted = await client.post(f"/api/admin/posts/{draft_source['id']}/preview-link", headers=auth_headers)
    preview = await client.get(f"/api/preview/posts/{minted.json()['token']}")
    assert preview.status_code == 200
    assert "translations" not in preview.json()


async def test_unpaired_posts_are_unchanged_and_auth_is_required(client, auth_headers):
    post = await _create(client, auth_headers, slug="solo-post", language="zh", published=True)
    detail = await client.get("/api/posts/solo-post")
    assert detail.json()["translations"] == []
    admin = await _admin_detail(client, auth_headers, post["id"])
    assert admin["translations"] == []
    assert admin["translation_group_key"] is None

    other = await _create(client, auth_headers, slug="solo-other", language="en")
    assert (
        await client.post(
            f"/api/admin/posts/{post['id']}/translations",
            json={"target_post_id": other["id"]},
        )
    ).status_code == 401
    assert (await client.post(f"/api/admin/posts/{post['id']}/translations/new", json={})).status_code == 401
    assert (await client.delete(f"/api/admin/posts/{post['id']}/translations")).status_code == 401

    registered = await client.post(
        "/api/reader/register",
        json={"email": "translation-reader@example.com", "password": "readerpass123"},
    )
    assert registered.status_code == 201
    reader_headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    assert (
        await client.post(
            f"/api/admin/posts/{post['id']}/translations",
            json={"target_post_id": other["id"]},
            headers={**reader_headers, "Content-Type": "application/json"},
        )
    ).status_code in {401, 403}


async def test_deleting_translation_cleans_up_remaining_group(client, auth_headers):
    zh = await _create(client, auth_headers, slug="delete-zh", language="zh")
    en = await _create(client, auth_headers, slug="delete-en", language="en")
    await _link(client, auth_headers, zh["id"], en["id"])

    deleted = await client.delete(f"/api/admin/posts/{zh['id']}", headers=auth_headers)
    assert deleted.status_code == 204
    remaining = await _admin_detail(client, auth_headers, en["id"])
    assert remaining["translations"] == []
    assert remaining["translation_group_key"] is None

    # The remaining post can be paired with a new zh post and confirm a fresh
    # group key is minted.
    fresh_zh = await _create(client, auth_headers, slug="fresh-zh", language="zh")
    linked = await _link(client, auth_headers, en["id"], fresh_zh["id"])
    assert linked.status_code == 200
    assert linked.json()["translation_group_key"]


async def test_linking_or_unlinking_missing_posts_is_422_without_writes(client, auth_headers):
    source = await _create(client, auth_headers, slug="missing-link-source", language="zh")
    headers = {**auth_headers, "Content-Type": "application/json"}

    for body in ({"target_post_id": 999999}, {"target_slug": "does-not-exist"}):
        response = await client.post(f"/api/admin/posts/{source['id']}/translations", json=body, headers=headers)
        assert response.status_code == 422, response.text

    missing_source = await client.post(
        "/api/admin/posts/999999/translations",
        json={"target_post_id": source["id"]},
        headers=headers,
    )
    assert missing_source.status_code == 422, missing_source.text

    missing_unlink = await client.delete("/api/admin/posts/999999/translations", headers=auth_headers)
    assert missing_unlink.status_code == 422, missing_unlink.text

    detail = await _admin_detail(client, auth_headers, source["id"])
    assert detail["translation_group_key"] is None
    assert detail["translations"] == []


async def test_revision_restore_language_conflict_is_422_without_mutation(client, auth_headers):
    headers = {**auth_headers, "Content-Type": "application/json"}
    post = await _create(client, auth_headers, slug="rev-conflict-x", language="zh")
    # Capture a revision whose language is zh, then move the live post to en
    # while it is still unpaired.
    first = await client.put(
        f"/api/admin/posts/{post['id']}",
        json={"language": "en", "content": "english body"},
        headers=headers,
    )
    assert first.status_code == 200, first.text
    peer = await _create(client, auth_headers, slug="rev-conflict-peer", language="zh")
    linked = await _link(client, auth_headers, post["id"], peer["id"])
    assert linked.status_code == 200, linked.text
    group_key = linked.json()["translation_group_key"]
    revisions = (await client.get(f"/api/admin/posts/{post['id']}/revisions", headers=auth_headers)).json()
    original_zh = revisions[-1]
    assert original_zh["language"] == "zh"
    revision_count = len(revisions)
    peer_before = await _admin_detail(client, auth_headers, peer["id"])
    assert peer_before["translations"][0]["id"] == post["id"]
    assert peer_before["translations"][0]["language"] == "en"

    rejected = await client.post(
        f"/api/admin/posts/{post['id']}/revisions/{original_zh['id']}/restore",
        headers=auth_headers,
    )
    assert rejected.status_code == 422, rejected.text

    after = await _admin_detail(client, auth_headers, post["id"])
    assert after["language"] == "en"
    assert after["content"] == "english body"
    assert after["translation_group_key"] == group_key
    assert after["translations"] == [
        {
            "id": peer["id"],
            "title": peer_before["title"],
            "slug": peer_before["slug"],
            "language": "zh",
            "status": "draft",
            "ai_assisted": False,
        }
    ]
    assert (
        len((await client.get(f"/api/admin/posts/{post['id']}/revisions", headers=auth_headers)).json())
        == revision_count
    )
    peer_after = await _admin_detail(client, auth_headers, peer["id"])
    assert peer_after["translation_group_key"] == group_key
    assert peer_after["translations"][0]["id"] == post["id"]


async def test_deleting_paired_translation_removes_public_links_immediately(client, auth_headers):
    zh = await _create(client, auth_headers, slug="delete-public-zh", language="zh", published=True)
    en = await _create(client, auth_headers, slug="delete-public-en", language="en", published=True)
    assert (await _link(client, auth_headers, zh["id"], en["id"])).status_code == 200
    assert (await client.get("/api/posts/delete-public-en")).json()["translations"][0]["slug"] == "delete-public-zh"
    warm_sitemap = (await client.get("/sitemap.xml")).text
    assert 'hreflang="zh"' in warm_sitemap and 'hreflang="en"' in warm_sitemap

    assert (await client.delete(f"/api/admin/posts/{zh['id']}", headers=auth_headers)).status_code == 204

    public_en = await client.get("/api/posts/delete-public-en")
    assert public_en.status_code == 200
    assert public_en.json()["translations"] == []
    sitemap = (await client.get("/sitemap.xml")).text
    assert "/posts/delete-public-zh" not in sitemap
    assert 'hreflang="zh"' not in sitemap and 'hreflang="en"' not in sitemap
    remaining = await _admin_detail(client, auth_headers, en["id"])
    assert remaining["translation_group_key"] is None
    assert remaining["translations"] == []
