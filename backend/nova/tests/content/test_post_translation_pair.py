"""Public translation-pair endpoint tests (side-by-side bilingual mode)."""


async def _create_post(client, auth_headers, *, slug, language, title, content, published=True):
    resp = await client.post(
        "/api/admin/posts",
        json={
            "title": title,
            "slug": slug,
            "language": language,
            "content": content,
            "published": published,
        },
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _link(client, auth_headers, source_id, target_id):
    resp = await client.post(
        f"/api/admin/posts/{source_id}/translations",
        json={"target_post_id": target_id},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _publish(client, auth_headers, post_id, *, published=True, publish_at=None):
    payload = {"published": published}
    if publish_at is not None:
        payload["publish_at"] = publish_at
    resp = await client.put(
        f"/api/admin/posts/{post_id}",
        json=payload,
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_translation_pair_returns_public_peer_content(client, auth_headers):
    zh = await _create_post(
        client,
        auth_headers,
        slug="pair-zh",
        language="zh",
        title="中文标题",
        content="## 中文内容\n\n正文。",
    )
    en = await _create_post(
        client,
        auth_headers,
        slug="pair-en",
        language="en",
        title="English title",
        content="## English body\n\nText.",
        published=False,
    )
    await _link(client, auth_headers, zh["id"], en["id"])

    # Draft peer is invisible and the pair endpoint does not leak it.
    assert (await client.get("/api/posts/pair-zh/translation")).status_code == 404
    assert (await client.get("/api/posts/pair-en/translation")).status_code == 404

    await _publish(client, auth_headers, en["id"], published=True)

    zh_pair = await client.get("/api/posts/pair-zh/translation")
    assert zh_pair.status_code == 200, zh_pair.text
    body = zh_pair.json()
    assert set(body) == {"post"}
    assert body["post"]["id"] == en["id"]
    assert body["post"]["slug"] == "pair-en"
    assert body["post"]["title"] == "English title"
    assert body["post"]["language"] == "en"
    assert body["post"]["content"] == "## English body\n\nText."
    assert isinstance(body["post"]["image_metadata"], dict)

    en_pair = await client.get("/api/posts/pair-en/translation")
    assert en_pair.status_code == 200
    assert en_pair.json()["post"]["slug"] == "pair-zh"
    assert en_pair.json()["post"]["language"] == "zh"
    assert en_pair.json()["post"]["title"] == "中文标题"


async def test_translation_pair_excludes_scheduled_peer_and_handles_unlinked(client, auth_headers):
    zh = await _create_post(
        client,
        auth_headers,
        slug="pair-sched-zh",
        language="zh",
        title="Source",
        content="source",
    )
    en = await _create_post(
        client,
        auth_headers,
        slug="pair-sched-en",
        language="en",
        title="Future",
        content="future",
        published=False,
    )
    await _link(client, auth_headers, zh["id"], en["id"])
    await _publish(client, auth_headers, en["id"], published=True, publish_at="2099-01-01T00:00:00Z")
    assert (await client.get("/api/posts/pair-sched-zh/translation")).status_code == 404

    solo = await _create_post(
        client,
        auth_headers,
        slug="pair-solo",
        language="zh",
        title="Solo",
        content="solo",
    )
    assert solo["id"]
    assert (await client.get("/api/posts/pair-solo/translation")).status_code == 404
    assert (await client.get("/api/posts/does-not-exist/translation")).status_code == 404
