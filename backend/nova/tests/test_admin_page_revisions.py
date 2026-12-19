"""Admin static-page revision-history tests.

Covers: snapshots captured on create/import/update/translation-draft creation,
list/detail/diff endpoints, restore (including slug redirects, collisions, and
language conflicts against a translation group), auth gating, deletion purge,
and the per-page retention cap.
"""

import uuid

from sqlalchemy import func, select

from app import models


async def _create_page(
    client,
    headers,
    *,
    slug=None,
    title="Privacy Policy",
    content="v0",
    published=False,
    **extra,
):
    slug = slug or f"rev-page-{uuid.uuid4().hex[:10]}"
    resp = await client.post(
        "/api/admin/pages",
        json={
            "title": title,
            "slug": slug,
            "content": content,
            "published": published,
            **extra,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json(), slug


async def _patch_page(client, headers, page_id, **fields):
    resp = await client.patch(
        f"/api/admin/pages/{page_id}",
        json=fields,
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _revisions(client, headers, page_id):
    resp = await client.get(f"/api/admin/pages/{page_id}/revisions", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _diff(client, headers, page_id, revision_id, against=None):
    params = {"against_revision_id": against} if against is not None else None
    return await client.get(
        f"/api/admin/pages/{page_id}/revisions/{revision_id}/diff",
        params=params,
        headers=headers,
    )


class TestPageRevisions:
    async def test_requires_admin(self, client):
        assert (await client.get("/api/admin/pages/1/revisions")).status_code == 401
        assert (await client.get("/api/admin/pages/1/revisions/1")).status_code == 401
        assert (await client.get("/api/admin/pages/1/revisions/1/diff")).status_code == 401
        assert (await client.post("/api/admin/pages/1/revisions/1/restore")).status_code == 401

    async def test_editor_allowed_and_create_captures_revision(self, client, editor_headers):
        page, slug = await _create_page(
            client,
            editor_headers,
            title="Terms",
            content="alpha",
            language="en",
            published=True,
        )
        revisions = await _revisions(client, editor_headers, page["id"])
        assert len(revisions) == 1
        summary = revisions[0]
        assert summary["title"] == "Terms"
        assert summary["language"] == "en"
        assert summary["published"] is True
        assert summary["created_at"]

        detail = await client.get(
            f"/api/admin/pages/{page['id']}/revisions/{summary['id']}",
            headers=editor_headers,
        )
        assert detail.status_code == 200, detail.text
        data = detail.json()
        assert data["page_id"] == page["id"]
        assert data["slug"] == slug
        assert data["content"] == "alpha"

    async def test_update_appends_newest_first(self, client, auth_headers):
        page, _ = await _create_page(client, auth_headers, content="alpha")
        await _patch_page(
            client,
            auth_headers,
            page["id"],
            title="Updated",
            content="beta",
            published=True,
        )
        revisions = await _revisions(client, auth_headers, page["id"])
        assert len(revisions) == 2
        assert revisions[0]["created_at"] >= revisions[1]["created_at"]
        assert revisions[0]["title"] == "Updated"
        assert revisions[0]["published"] is True
        assert revisions[1]["title"] == "Privacy Policy"

        detail = await client.get(
            f"/api/admin/pages/{page['id']}/revisions/{revisions[0]['id']}",
            headers=auth_headers,
        )
        assert detail.status_code == 200
        assert detail.json()["content"] == "beta"

    async def test_restore_applies_and_is_undoable_with_slug_redirect(self, client, auth_headers):
        page, original_slug = await _create_page(
            client,
            auth_headers,
            title="Original",
            content="alpha",
            published=True,
        )
        renamed_slug = f"{original_slug}-renamed"
        await _patch_page(
            client,
            auth_headers,
            page["id"],
            title="Updated",
            slug=renamed_slug,
            content="beta",
            published=False,
            language="en",
        )

        revisions = await _revisions(client, auth_headers, page["id"])
        first_rev_id = revisions[-1]["id"]  # original "alpha" revision
        restored = await client.post(
            f"/api/admin/pages/{page['id']}/revisions/{first_rev_id}/restore",
            headers=auth_headers,
        )
        assert restored.status_code == 200, restored.text
        body = restored.json()
        assert body["title"] == "Original"
        assert body["slug"] == original_slug
        assert body["content"] == "alpha"
        assert body["language"] == "zh"
        assert body["published"] is True

        history = await _revisions(client, auth_headers, page["id"])
        assert len(history) == 3
        assert history[0]["title"] == "Updated"

        assert (await client.get(f"/api/pages/{original_slug}")).status_code == 200
        redirect = await client.get(f"/api/pages/{renamed_slug}")
        assert redirect.status_code == 404
        assert redirect.headers["x-redirect-to"] == f"/pages/{original_slug}"

    async def test_restore_slug_collision_is_409(self, client, auth_headers):
        original_slug = f"rev-collision-{uuid.uuid4().hex[:8]}"
        page, _ = await _create_page(client, auth_headers, slug=original_slug, content="alpha")
        await _patch_page(
            client,
            auth_headers,
            page["id"],
            slug=f"{original_slug}-renamed",
        )
        other, _ = await _create_page(client, auth_headers, slug=original_slug, content="other")
        revisions = await _revisions(client, auth_headers, page["id"])
        target_id = revisions[-1]["id"]
        restored = await client.post(
            f"/api/admin/pages/{page['id']}/revisions/{target_id}/restore",
            headers=auth_headers,
        )
        assert restored.status_code == 409
        assert "Slug already in use" in restored.json()["error"]["message"]

        listed = {item["id"]: item for item in (await client.get("/api/admin/pages", headers=auth_headers)).json()}
        assert listed[page["id"]]["slug"] == f"{original_slug}-renamed"
        assert listed[other["id"]]["slug"] == original_slug

    async def test_restore_language_conflict_in_group_is_422_and_atomic(self, client, auth_headers):
        page, _ = await _create_page(client, auth_headers, language="zh", content="v1")
        await _patch_page(
            client,
            auth_headers,
            page["id"],
            language="en",
            content="v2",
        )
        peer, _ = await _create_page(client, auth_headers, language="zh", content="peer")
        linked = await client.post(
            f"/api/admin/pages/{page['id']}/translations",
            json={"target_page_id": peer["id"]},
            headers=auth_headers,
        )
        assert linked.status_code == 200, linked.text

        revisions = await _revisions(client, auth_headers, page["id"])
        original_id = revisions[-1]["id"]  # zh revision
        restored = await client.post(
            f"/api/admin/pages/{page['id']}/revisions/{original_id}/restore",
            headers=auth_headers,
        )
        assert restored.status_code == 422
        assert "Translation group" in restored.json()["error"]["message"]
        listed = {item["id"]: item for item in (await client.get("/api/admin/pages", headers=auth_headers)).json()}
        assert listed[page["id"]]["language"] == "en"
        assert listed[page["id"]]["content"] == "v2"
        # Validation fails before snapshotting, so history must not grow.
        assert len(await _revisions(client, auth_headers, page["id"])) == 2

    async def test_import_and_translation_draft_capture_revisions(self, client, auth_headers):
        source = (
            "---\n"
            'kind: "page"\n'
            'title: "Imported Terms"\n'
            'slug: "imported-terms-rev"\n'
            'language: "en"\n'
            "---\n"
            "Imported body\n"
        )
        imported = await client.post(
            "/api/admin/pages/import",
            files={"file": ("terms.md", source, "text/markdown")},
            headers=auth_headers,
        )
        assert imported.status_code == 201, imported.text
        imported_id = imported.json()["id"]
        imported_revisions = await _revisions(client, auth_headers, imported_id)
        assert len(imported_revisions) == 1
        assert imported_revisions[0]["title"] == "Imported Terms"
        assert imported_revisions[0]["language"] == "en"

        draft = await client.post(
            f"/api/admin/pages/{imported_id}/translations/new",
            json={"language": "zh"},
            headers=auth_headers,
        )
        assert draft.status_code == 201, draft.text
        draft_revisions = await _revisions(client, auth_headers, draft.json()["id"])
        assert len(draft_revisions) == 1
        assert draft_revisions[0]["language"] == "zh"
        detail = await client.get(
            f"/api/admin/pages/{draft.json()['id']}/revisions/{draft_revisions[0]['id']}",
            headers=auth_headers,
        )
        assert detail.json()["content"] == "Imported body\n"

    async def test_restore_missing_and_list_missing_are_404(self, client, auth_headers):
        assert (await client.get("/api/admin/pages/999999/revisions", headers=auth_headers)).status_code == 404
        page, _ = await _create_page(client, auth_headers)
        assert (
            await client.post(
                f"/api/admin/pages/{page['id']}/revisions/999999/restore",
                headers=auth_headers,
            )
        ).status_code == 404
        assert (
            await client.get(
                f"/api/admin/pages/{page['id']}/revisions/999999",
                headers=auth_headers,
            )
        ).status_code == 404

    async def test_delete_purges_revisions(self, client, auth_headers, db_session):
        page, _ = await _create_page(client, auth_headers)
        assert len(await _revisions(client, auth_headers, page["id"])) == 1
        deleted = await client.delete(f"/api/admin/pages/{page['id']}", headers=auth_headers)
        assert deleted.status_code == 204
        count = (
            await db_session.execute(
                select(func.count()).select_from(models.PageRevision).where(models.PageRevision.page_id == page["id"])
            )
        ).scalar_one()
        assert count == 0

    async def test_retention_cap_prunes_oldest(self, client, auth_headers, monkeypatch):
        from app.services import page_revisions

        monkeypatch.setattr(page_revisions, "MAX_REVISIONS_PER_PAGE", 3)
        page, _ = await _create_page(client, auth_headers, content="0")
        for i in range(1, 5):
            await _patch_page(client, auth_headers, page["id"], content=f"update {i}")
        data = await _revisions(client, auth_headers, page["id"])
        assert len(data) == 3
        newest = await client.get(
            f"/api/admin/pages/{page['id']}/revisions/{data[0]['id']}",
            headers=auth_headers,
        )
        assert newest.json()["content"] == "update 4"


class TestPageRevisionDiff:
    async def test_editor_allowed_and_payload_is_scoped(self, client, editor_headers):
        page, _ = await _create_page(client, editor_headers, content="line")
        rev_id = (await _revisions(client, editor_headers, page["id"]))[0]["id"]
        resp = await _diff(client, editor_headers, page["id"], rev_id)
        assert resp.status_code == 200, resp.text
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
        assert "content" not in data
        assert "title" not in data
        assert "slug" not in data

    async def test_identical_content_is_empty(self, client, auth_headers):
        page, _ = await _create_page(client, auth_headers, content="same\nbody\n")
        rev_id = (await _revisions(client, auth_headers, page["id"]))[0]["id"]
        data = (await _diff(client, auth_headers, page["id"], rev_id)).json()
        assert data["added"] == 0
        assert data["removed"] == 0
        assert data["lines"] == []
        assert data["truncated"] is False

    async def test_additions_and_removals_with_line_numbers(self, client, auth_headers):
        page, _ = await _create_page(client, auth_headers, content="alpha\nkeep\nbeta\n")
        await _patch_page(
            client,
            auth_headers,
            page["id"],
            content="alpha\nkeep\ninserted\nbeta\ngamma\n",
        )
        revisions = await _revisions(client, auth_headers, page["id"])
        old_rev = revisions[-1]
        added = (await _diff(client, auth_headers, page["id"], old_rev["id"])).json()
        assert added["added"] == 2
        assert added["removed"] == 0
        assert added["lines"] == [
            {"kind": "context", "old_line": 1, "new_line": 1, "text": "alpha"},
            {"kind": "context", "old_line": 2, "new_line": 2, "text": "keep"},
            {"kind": "add", "old_line": None, "new_line": 3, "text": "inserted"},
            {"kind": "context", "old_line": 3, "new_line": 4, "text": "beta"},
            {"kind": "add", "old_line": None, "new_line": 5, "text": "gamma"},
        ]

        await _patch_page(client, auth_headers, page["id"], content="alpha\nd\n")
        revisions = await _revisions(client, auth_headers, page["id"])
        prev_rev = revisions[1]
        changed = (await _diff(client, auth_headers, page["id"], prev_rev["id"])).json()
        assert changed["added"] == 1
        assert changed["removed"] == 4
        kinds = [(line["kind"], line["text"]) for line in changed["lines"]]
        assert ("remove", "keep") in kinds
        assert ("add", "d") in kinds

    async def test_compare_against_another_revision(self, client, auth_headers):
        page, _ = await _create_page(client, auth_headers, content="v0\n")
        await _patch_page(client, auth_headers, page["id"], content="v1\n")
        revisions = await _revisions(client, auth_headers, page["id"])
        v0_id, v1_id = revisions[-1]["id"], revisions[0]["id"]
        resp = await _diff(client, auth_headers, page["id"], v0_id, against=v1_id)
        assert resp.status_code == 200
        data = resp.json()
        assert data["revision_id"] == v0_id
        assert data["against_revision_id"] == v1_id
        assert data["added"] == 1
        assert data["removed"] == 1
        kinds = [(line["kind"], line["text"]) for line in data["lines"]]
        assert ("remove", "v0") in kinds
        assert ("add", "v1") in kinds

    async def test_missing_and_foreign_revisions_are_404(self, client, auth_headers):
        page, _ = await _create_page(client, auth_headers, content="body")
        other, _ = await _create_page(client, auth_headers, content="other")
        rev_id = (await _revisions(client, auth_headers, page["id"]))[0]["id"]
        other_rev = (await _revisions(client, auth_headers, other["id"]))[0]["id"]
        assert (await _diff(client, auth_headers, 999999, 1)).status_code == 404
        assert (await _diff(client, auth_headers, page["id"], 999999)).status_code == 404
        assert (await _diff(client, auth_headers, page["id"], rev_id, against=999999)).status_code == 404
        assert (await _diff(client, auth_headers, page["id"], other_rev)).status_code == 404
        assert (await client.delete(f"/api/admin/pages/{page['id']}", headers=auth_headers)).status_code == 204
        assert (await _diff(client, auth_headers, page["id"], rev_id)).status_code == 404
