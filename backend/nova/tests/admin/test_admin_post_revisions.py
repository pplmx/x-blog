"""Admin post revision-history tests.

Covers: revision snapshots captured on create/update, list/detail endpoints,
restore (which becomes the live post and is itself undo-able), auth gating,
and the per-post retention cap.
"""

import uuid


async def _create_post(client, auth_headers, content="v0"):
    suffix = uuid.uuid4().hex[:10]
    title = f"Rev Post {suffix}"
    resp = await client.post(
        "/api/admin/posts",
        json={
            "title": title,
            "slug": f"rev-post-{suffix}",
            "content": content,
            "published": False,
        },
        headers=auth_headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"], title


async def _update_post(client, auth_headers, post_id, content):
    resp = await client.put(
        f"/api/admin/posts/{post_id}",
        json={"content": content},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestPostRevisions:
    async def test_requires_admin(self, client):
        assert (await client.get("/api/admin/posts/1/revisions")).status_code == 401

    async def test_editor_allowed(self, client, editor_headers):
        post_id, _ = await _create_post(client, editor_headers)
        resp = await client.get(f"/api/admin/posts/{post_id}/revisions", headers=editor_headers)
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    async def test_create_captures_a_revision(self, client, auth_headers):
        post_id, title = await _create_post(client, auth_headers)
        data = (await client.get(f"/api/admin/posts/{post_id}/revisions", headers=auth_headers)).json()
        assert len(data) == 1
        assert data[0]["title"] == title
        assert data[0]["created_at"]
        assert data[0]["published"] is False

    async def test_update_appends_newest_first(self, client, auth_headers):
        post_id, _ = await _create_post(client, auth_headers, "alpha")
        await _update_post(client, auth_headers, post_id, "beta")
        data = (await client.get(f"/api/admin/posts/{post_id}/revisions", headers=auth_headers)).json()
        assert len(data) == 2
        # newest first
        assert data[0]["created_at"] >= data[1]["created_at"]

        # detail of the newest revision reflects the latest save
        rev_id = data[0]["id"]
        detail = (await client.get(f"/api/admin/posts/{post_id}/revisions/{rev_id}", headers=auth_headers)).json()
        assert detail["content"] == "beta"
        assert detail["post_id"] == post_id

    async def test_restore_applies_and_is_undoable(self, client, auth_headers):
        post_id, _ = await _create_post(client, auth_headers, "alpha")
        await _update_post(client, auth_headers, post_id, "beta")

        revisions = (await client.get(f"/api/admin/posts/{post_id}/revisions", headers=auth_headers)).json()
        # newest first: [beta, alpha]
        first_rev_id = revisions[-1]["id"]  # the original "alpha" revision

        restored = await client.post(
            f"/api/admin/posts/{post_id}/revisions/{first_rev_id}/restore",
            headers=auth_headers,
        )
        assert restored.status_code == 200, restored.text
        assert restored.json()["content"] == "alpha"

        # restoring snapshotted the pre-restore "beta" state, so history grew
        history = (await client.get(f"/api/admin/posts/{post_id}/revisions", headers=auth_headers)).json()
        assert len(history) == 3

    async def test_restore_missing_revision_is_404(self, client, auth_headers):
        post_id, _ = await _create_post(client, auth_headers)
        resp = await client.post(
            f"/api/admin/posts/{post_id}/revisions/999999/restore",
            headers=auth_headers,
        )
        assert resp.status_code == 404

    async def test_list_missing_post_is_404(self, client, auth_headers):
        assert (await client.get("/api/admin/posts/999999/revisions", headers=auth_headers)).status_code == 404

    async def test_retention_cap_prunes_oldest(self, client, auth_headers, monkeypatch):
        from app.repositories import posts as posts_repo

        monkeypatch.setattr(posts_repo, "MAX_REVISIONS_PER_POST", 3)
        post_id, _ = await _create_post(client, auth_headers, "0")  # rev 1
        for i in range(1, 5):  # revs 2..5
            await _update_post(client, auth_headers, post_id, f"update {i}")
        data = (await client.get(f"/api/admin/posts/{post_id}/revisions", headers=auth_headers)).json()
        assert len(data) == 3


async def _revisions(client, headers, post_id):
    resp = await client.get(f"/api/admin/posts/{post_id}/revisions", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _diff(client, headers, post_id, revision_id, against=None):
    params = {"against_revision_id": against} if against is not None else None
    return await client.get(
        f"/api/admin/posts/{post_id}/revisions/{revision_id}/diff",
        params=params,
        headers=headers,
    )


class TestPostRevisionDiff:
    async def test_requires_admin(self, client):
        assert (await client.get("/api/admin/posts/1/revisions/1/diff")).status_code == 401

    async def test_editor_allowed_and_payload_is_scoped(self, client, editor_headers):
        post_id, _ = await _create_post(client, editor_headers, "line")
        rev_id = (await _revisions(client, editor_headers, post_id))[0]["id"]
        resp = await _diff(client, editor_headers, post_id, rev_id)
        assert resp.status_code == 200
        data = resp.json()
        assert set(data) == {
            "revision_id",
            "against_revision_id",
            "added",
            "removed",
            "truncated",
            "lines",
        }
        assert data["against_revision_id"] is None
        # Never leaks post fields or the full body.
        assert "content" not in data
        assert "title" not in data
        assert "slug" not in data

    async def test_identical_content_is_empty(self, client, auth_headers):
        post_id, _ = await _create_post(client, auth_headers, "same\nbody\n")
        rev_id = (await _revisions(client, auth_headers, post_id))[0]["id"]
        resp = await _diff(client, auth_headers, post_id, rev_id)
        assert resp.status_code == 200
        data = resp.json()
        assert data["added"] == 0
        assert data["removed"] == 0
        assert data["lines"] == []
        assert data["truncated"] is False

    async def test_additions_and_removals_with_line_numbers(self, client, auth_headers):
        post_id, _ = await _create_post(client, auth_headers, "alpha\nkeep\nbeta\n")
        await _update_post(client, auth_headers, post_id, "alpha\nkeep\ninserted\nbeta\ngamma\n")
        revisions = await _revisions(client, auth_headers, post_id)
        old_rev = revisions[-1]  # the pre-update snapshot

        added = (await _diff(client, auth_headers, post_id, old_rev["id"])).json()
        assert added["added"] == 2
        assert added["removed"] == 0
        assert added["against_revision_id"] is None
        assert added["lines"] == [
            {"kind": "context", "old_line": 1, "new_line": 1, "text": "alpha"},
            {"kind": "context", "old_line": 2, "new_line": 2, "text": "keep"},
            {"kind": "add", "old_line": None, "new_line": 3, "text": "inserted"},
            {"kind": "context", "old_line": 3, "new_line": 4, "text": "beta"},
            {"kind": "add", "old_line": None, "new_line": 5, "text": "gamma"},
        ]

        # Now replace current with a shorter body: b is removed, d is added.
        await _update_post(client, auth_headers, post_id, "alpha\nd\n")
        revisions = await _revisions(client, auth_headers, post_id)
        prev_rev = revisions[1]  # snapshot of the 5-line body
        changed = (await _diff(client, auth_headers, post_id, prev_rev["id"])).json()
        assert changed["added"] == 1  # "d"
        assert changed["removed"] == 4  # keep, inserted, beta, gamma
        kinds = [(line["kind"], line["text"]) for line in changed["lines"]]
        assert ("remove", "keep") in kinds
        assert ("add", "d") in kinds

    async def test_crlf_and_missing_trailing_newline_are_equivalent(self, client, auth_headers):
        post_id, _ = await _create_post(client, auth_headers, "line1\r\nline2\r\n")
        await _update_post(client, auth_headers, post_id, "line1\nline2")
        revisions = await _revisions(client, auth_headers, post_id)
        old_rev = revisions[-1]
        resp = await _diff(client, auth_headers, post_id, old_rev["id"])
        assert resp.status_code == 200
        data = resp.json()
        assert data["added"] == 0
        assert data["removed"] == 0
        assert data["lines"] == []

    async def test_unicode_and_cjk_content_preserved(self, client, auth_headers):
        post_id, _ = await _create_post(client, auth_headers, "你好\n世界\n")
        await _update_post(client, auth_headers, post_id, "你好\n世界\n🌍\n新的段落")
        revisions = await _revisions(client, auth_headers, post_id)
        old_rev = revisions[-1]
        data = (await _diff(client, auth_headers, post_id, old_rev["id"])).json()
        assert data["added"] == 2
        assert data["removed"] == 0
        texts = [line["text"] for line in data["lines"]]
        assert "你好" in texts
        assert "🌍" in texts
        assert "新的段落" in texts

    async def test_truncates_huge_content_safely(self, client, auth_headers):
        from app.services.revision_diff import MAX_DIFF_LINES

        post_id, _ = await _create_post(client, auth_headers, "old\n")
        huge = "\n".join(f"line {i}" for i in range(1200)) + "\n"
        await _update_post(client, auth_headers, post_id, huge)
        revisions = await _revisions(client, auth_headers, post_id)
        old_rev = revisions[-1]
        resp = await _diff(client, auth_headers, post_id, old_rev["id"])
        assert resp.status_code == 200
        data = resp.json()
        assert data["truncated"] is True
        assert len(data["lines"]) == MAX_DIFF_LINES
        assert data["added"] == 1200
        assert data["removed"] == 1
        # First emitted line is the removal, then additions up to the cap.
        assert data["lines"][0] == {"kind": "remove", "old_line": 1, "new_line": None, "text": "old"}
        assert data["lines"][1] == {"kind": "add", "old_line": None, "new_line": 1, "text": "line 0"}

    async def test_truncates_very_long_single_line(self, client, auth_headers):
        from app.services.revision_diff import MAX_DIFF_LINE_CHARS

        post_id, _ = await _create_post(client, auth_headers, "short")
        long_line = "x" * (MAX_DIFF_LINE_CHARS + 50)
        await _update_post(client, auth_headers, post_id, long_line)
        revisions = await _revisions(client, auth_headers, post_id)
        old_rev = revisions[-1]
        data = (await _diff(client, auth_headers, post_id, old_rev["id"])).json()
        assert data["truncated"] is True
        add_line = next(line for line in data["lines"] if line["kind"] == "add")
        assert len(add_line["text"]) == MAX_DIFF_LINE_CHARS

    async def test_compare_against_another_revision(self, client, auth_headers):
        post_id, _ = await _create_post(client, auth_headers, "v0\n")
        await _update_post(client, auth_headers, post_id, "v1\n")
        await _update_post(client, auth_headers, post_id, "v2\n")
        revisions = await _revisions(client, auth_headers, post_id)
        # newest first: [v2, v1, v0]
        v0_id, v1_id = revisions[-1]["id"], revisions[1]["id"]

        resp = await _diff(client, auth_headers, post_id, v0_id, against=v1_id)
        assert resp.status_code == 200
        data = resp.json()
        assert data["revision_id"] == v0_id
        assert data["against_revision_id"] == v1_id
        assert data["added"] == 1
        assert data["removed"] == 1
        kinds = [(line["kind"], line["text"]) for line in data["lines"]]
        assert ("remove", "v0") in kinds
        assert ("add", "v1") in kinds
        # live v2 is not part of this comparison
        assert ("add", "v2") not in kinds

    async def test_missing_post_and_revision_are_404(self, client, auth_headers):
        assert (await _diff(client, auth_headers, 999999, 1)).status_code == 404
        post_id, _ = await _create_post(client, auth_headers, "body")
        rev_id = (await _revisions(client, auth_headers, post_id))[0]["id"]
        assert (await _diff(client, auth_headers, post_id, 999999)).status_code == 404
        assert (await _diff(client, auth_headers, post_id, rev_id, against=999999)).status_code == 404

    async def test_deleted_post_and_foreign_revision_are_404(self, client, auth_headers):
        post_id, _ = await _create_post(client, auth_headers, "body")
        other_id, _ = await _create_post(client, auth_headers, "other")
        rev_id = (await _revisions(client, auth_headers, post_id))[0]["id"]
        other_rev = (await _revisions(client, auth_headers, other_id))[0]["id"]
        assert (await _diff(client, auth_headers, post_id, other_rev)).status_code == 404

        assert (await client.delete(f"/api/admin/posts/{post_id}", headers=auth_headers)).status_code == 204
        assert (await _diff(client, auth_headers, post_id, rev_id)).status_code == 404
