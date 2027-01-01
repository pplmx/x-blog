from app.services import post_lifecycle
from tests.support import create_admin_post as _create_post


async def _taxonomy(client, auth_headers, payload: dict):
    return await client.post(
        "/api/admin/posts/bulk/taxonomy",
        json=payload,
        headers={**auth_headers, "Content-Type": "application/json"},
    )


async def _detail(client, auth_headers, post_id: int) -> dict:
    response = await client.get(f"/api/admin/posts/{post_id}", headers=auth_headers)
    assert response.status_code == 200, response.json()
    return response.json()


async def _taxonomy_fixtures(client, auth_headers) -> dict:
    tech = (await client.post("/api/categories", json={"name": "Tech"}, headers=auth_headers)).json()
    design = (await client.post("/api/categories", json={"name": "Design"}, headers=auth_headers)).json()
    python = (await client.post("/api/tags", json={"name": "Python"}, headers=auth_headers)).json()
    rust = (await client.post("/api/tags", json={"name": "Rust"}, headers=auth_headers)).json()
    css = (await client.post("/api/tags", json={"name": "CSS"}, headers=auth_headers)).json()
    return {
        "tech": tech["id"],
        "design": design["id"],
        "python": python["id"],
        "rust": rust["id"],
        "css": css["id"],
    }


async def test_bulk_taxonomy_sets_and_clears_category_and_merges_tags(client, auth_headers, monkeypatch):
    fx = await _taxonomy_fixtures(client, auth_headers)
    first = await _create_post(
        client,
        auth_headers,
        slug="taxonomy-one",
        title="Keep my title",
        content="keep my content",
        excerpt="keep excerpt",
        published=True,
        category_id=fx["tech"],
        tags=["Python", "Rust"],
    )
    second = await _create_post(
        client,
        auth_headers,
        slug="taxonomy-two",
        published=False,
        category_id=fx["tech"],
        tags=["Rust"],
    )

    cache_calls: list[str] = []
    monkeypatch.setattr(post_lifecycle, "clear_posts_list_cache", lambda: cache_calls.append("posts"))
    monkeypatch.setattr(post_lifecycle, "clear_categories_cache", lambda: cache_calls.append("categories"))
    monkeypatch.setattr(post_lifecycle, "clear_tags_cache", lambda: cache_calls.append("tags"))

    # Duplicate ids and duplicate tag ids are normalized; setting category +
    # adding CSS + removing Rust applies to every selected post.
    response = await _taxonomy(
        client,
        auth_headers,
        {
            "ids": [first, second, first],
            "category_id": fx["design"],
            "add_tag_ids": [fx["css"], fx["css"], fx["python"]],
            "remove_tag_ids": [fx["rust"], fx["rust"]],
        },
    )
    assert response.status_code == 200, response.json()
    assert response.json() == {"updated": 2}
    assert cache_calls == ["posts", "categories", "tags"]

    one = await _detail(client, auth_headers, first)
    assert one["category_id"] == fx["design"]
    assert sorted(one["tag_ids"]) == sorted([fx["python"], fx["css"]])
    # Unrelated metadata is untouched.
    assert one["title"] == "Keep my title"
    assert one["content"] == "keep my content"
    assert one["excerpt"] == "keep excerpt"
    assert one["published"] is True

    two = await _detail(client, auth_headers, second)
    assert two["category_id"] == fx["design"]
    assert sorted(two["tag_ids"]) == sorted([fx["css"], fx["python"]])
    assert two["published"] is False

    # Explicit null clears the category; omitting category_id leaves it alone.
    cleared = await _taxonomy(client, auth_headers, {"ids": [first], "category_id": None})
    assert cleared.status_code == 200
    assert (await _detail(client, auth_headers, first))["category_id"] is None
    assert sorted((await _detail(client, auth_headers, second))["tag_ids"]) == sorted([fx["css"], fx["python"]])

    tag_only = await _taxonomy(
        client,
        auth_headers,
        {"ids": [first, second], "add_tag_ids": [fx["rust"]]},
    )
    assert tag_only.status_code == 200
    one_after = await _detail(client, auth_headers, first)
    assert one_after["category_id"] is None
    assert sorted(one_after["tag_ids"]) == sorted([fx["python"], fx["css"], fx["rust"]])


async def test_bulk_taxonomy_captures_revisions(client, auth_headers):
    fx = await _taxonomy_fixtures(client, auth_headers)
    post_id = await _create_post(client, auth_headers, slug="taxonomy-rev", category_id=fx["tech"], tags=["Python"])
    before = (await client.get(f"/api/admin/posts/{post_id}/revisions", headers=auth_headers)).json()
    response = await _taxonomy(
        client,
        auth_headers,
        {
            "ids": [post_id],
            "category_id": fx["design"],
            "add_tag_ids": [fx["css"]],
            "remove_tag_ids": [],
        },
    )
    assert response.status_code == 200, response.text
    after = (await client.get(f"/api/admin/posts/{post_id}/revisions", headers=auth_headers)).json()
    assert len(after) == len(before) + 1
    detail = (await client.get(f"/api/admin/posts/{post_id}/revisions/{after[0]['id']}", headers=auth_headers)).json()
    assert detail["category_id"] == fx["design"]


async def test_bulk_taxonomy_validation_errors_abort_without_writes(client, auth_headers, monkeypatch):
    fx = await _taxonomy_fixtures(client, auth_headers)
    post_id = await _create_post(
        client,
        auth_headers,
        slug="taxonomy-validation",
        category_id=fx["tech"],
        tags=["Python"],
    )
    cache_calls: list[str] = []
    monkeypatch.setattr(post_lifecycle, "clear_posts_list_cache", lambda: cache_calls.append("posts"))
    monkeypatch.setattr(post_lifecycle, "clear_categories_cache", lambda: cache_calls.append("categories"))
    monkeypatch.setattr(post_lifecycle, "clear_tags_cache", lambda: cache_calls.append("tags"))

    overlap = await _taxonomy(
        client,
        auth_headers,
        {
            "ids": [post_id],
            "add_tag_ids": [fx["rust"]],
            "remove_tag_ids": [fx["rust"]],
        },
    )
    assert overlap.status_code == 422
    assert "both added and removed" in overlap.json()["error"]["message"]

    unknown_category = await _taxonomy(client, auth_headers, {"ids": [post_id], "category_id": 999999})
    assert unknown_category.status_code == 422
    message = unknown_category.json()["error"]["message"]
    assert "category_id" in message and "999999" in message

    unknown_add = await _taxonomy(client, auth_headers, {"ids": [post_id], "add_tag_ids": [fx["css"], 888888]})
    assert unknown_add.status_code == 422
    message = unknown_add.json()["error"]["message"]
    assert "add_tag_ids" in message and "888888" in message

    unknown_remove = await _taxonomy(client, auth_headers, {"ids": [post_id], "remove_tag_ids": [777777]})
    assert unknown_remove.status_code == 422
    message = unknown_remove.json()["error"]["message"]
    assert "remove_tag_ids" in message and "777777" in message

    missing_post = await _taxonomy(client, auth_headers, {"ids": [post_id, 999999], "category_id": fx["design"]})
    assert missing_post.status_code == 422
    assert "999999" in missing_post.json()["error"]["message"]

    no_changes = await _taxonomy(client, auth_headers, {"ids": [post_id]})
    assert no_changes.status_code == 422

    # Every failure happened before commit/mutation/cache invalidation.
    assert cache_calls == []
    post = await _detail(client, auth_headers, post_id)
    assert post["category_id"] == fx["tech"]
    assert post["tag_ids"] == [fx["python"]]


async def test_bulk_taxonomy_limits_and_permission(client, auth_headers):
    assert (await _taxonomy(client, auth_headers, {"ids": [], "add_tag_ids": [1]})).status_code == 422
    over_limit = await _taxonomy(client, auth_headers, {"ids": list(range(1, 102)), "add_tag_ids": [1]})
    assert over_limit.status_code == 422
    huge_id = await _taxonomy(client, auth_headers, {"ids": [1], "category_id": 10**30})
    assert huge_id.status_code == 422
    huge_tag = await _taxonomy(client, auth_headers, {"ids": [1], "add_tag_ids": [10**30]})
    assert huge_tag.status_code == 422
    too_many_tags = await _taxonomy(
        client,
        auth_headers,
        {"ids": [1], "remove_tag_ids": list(range(1, 102))},
    )
    assert too_many_tags.status_code == 422

    anonymous = await client.post(
        "/api/admin/posts/bulk/taxonomy",
        json={"ids": [1], "add_tag_ids": [1]},
    )
    assert anonymous.status_code == 401
