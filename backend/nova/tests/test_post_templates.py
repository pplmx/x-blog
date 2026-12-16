"""Reusable post templates: admin CRUD, validation, authz, apply, audit, backup.

Templates are editorial scaffolding only: CRUD is admin/editor-scoped, names
are unique, bodies are bounded Markdown, apply never publishes, and the v2
backup snapshot round-trips templates by natural key with preview counts.
"""

from __future__ import annotations

import pytest
from sqlalchemy import delete, func, select

from app import auth, models
from app.repositories import create_post
from app.schemas import PostCreate

URL = "/api/admin/post-templates"
BACKUP_URL = "/api/admin/backup"


async def _seed_taxonomy(db_session):
    category = models.Category(name="AI")
    tag_a = models.Tag(name="python")
    tag_b = models.Tag(name="nuxt")
    series = models.Series(title="Deep dive", slug="deep-dive", description="d")
    db_session.add_all([category, tag_a, tag_b, series])
    await db_session.flush()
    return category, tag_a, tag_b, series


def _payload(**overrides):
    payload = {
        "name": "Weekly digest",
        "description": "Recurring weekly roundup scaffold",
        "title": "Weekly digest",
        "slug": "weekly-digest",
        "body": "## Highlights\n\n- ",
        "category_name": "AI",
        "tags": ["python", "nuxt"],
        "series_slug": "deep-dive",
    }
    payload.update(overrides)
    return payload


async def _make_template(client, headers, **overrides):
    resp = await client.post(URL, json=_payload(**overrides), headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


class TestAuthz:
    async def test_anonymous_and_reader_rejected(self, client):
        assert (await client.get(URL)).status_code == 401
        assert (await client.post(URL, json=_payload())).status_code == 401
        assert (await client.put(f"{URL}/1", json=_payload())).status_code == 401
        assert (await client.delete(f"{URL}/1")).status_code == 401
        assert (await client.post(f"{URL}/1/apply", json={})).status_code == 401

        reader_token = auth.create_reader_token({"sub": 1})
        reader_headers = {"Authorization": f"Bearer {reader_token}"}
        assert (await client.get(URL, headers=reader_headers)).status_code == 401
        assert (await client.post(URL, json=_payload(), headers=reader_headers)).status_code == 401

    async def test_editor_can_manage_templates(self, client, db_session, editor_headers):
        await _seed_taxonomy(db_session)
        created = await _make_template(client, editor_headers, name="Editor template")
        assert (await client.get(URL, headers=editor_headers)).status_code == 200
        updated = await client.put(
            f"{URL}/{created['id']}",
            json=_payload(name="Editor template", body="# Edited"),
            headers=editor_headers,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["body"] == "# Edited"
        assert (await client.post(f"{URL}/{created['id']}/apply", json={}, headers=editor_headers)).status_code == 200
        assert (await client.delete(f"{URL}/{created['id']}", headers=editor_headers)).status_code == 204


class TestCrud:
    async def test_create_list_get_update_delete(self, client, db_session, auth_headers):
        await _seed_taxonomy(db_session)
        created = await _make_template(client, auth_headers)
        assert created["name"] == "Weekly digest"
        assert created["category_name"] == "AI"
        assert created["tags"] == ["python", "nuxt"]
        assert created["series_slug"] == "deep-dive"
        assert created["id"] > 0
        assert created["created_at"] and created["updated_at"]

        second = await _make_template(
            client,
            auth_headers,
            name="  Short note  ",
            description="  ",
            title=None,
            slug=None,
            body="Just a body",
            category_name=None,
            tags=["python", " python ", "nuxt"],
            series_slug=None,
        )
        assert second["name"] == "Short note"
        assert second["description"] is None
        assert second["title"] is None
        assert second["slug"] is None
        assert second["category_name"] is None
        assert second["tags"] == ["python", "nuxt"]
        assert second["series_slug"] is None

        listed = (await client.get(URL, headers=auth_headers)).json()
        assert [item["name"] for item in listed] == ["Short note", "Weekly digest"]

        got = await client.get(f"{URL}/{created['id']}", headers=auth_headers)
        assert got.status_code == 200
        assert got.json()["body"] == "## Highlights\n\n- "
        assert (await client.get(f"{URL}/999999", headers=auth_headers)).status_code == 404

        updated = await client.put(
            f"{URL}/{created['id']}",
            json=_payload(
                name="Weekly digest v2",
                description=None,
                title="Digest v2",
                slug="digest-v2",
                body="# New body",
                category_name=None,
                tags=["nuxt"],
                series_slug=None,
            ),
            headers=auth_headers,
        )
        assert updated.status_code == 200, updated.text
        body = updated.json()
        assert body["name"] == "Weekly digest v2"
        assert body["description"] is None
        assert body["title"] == "Digest v2"
        assert body["slug"] == "digest-v2"
        assert body["body"] == "# New body"
        assert body["category_name"] is None
        assert body["tags"] == ["nuxt"]
        assert body["series_slug"] is None

        deleted = await client.delete(f"{URL}/{created['id']}", headers=auth_headers)
        assert deleted.status_code == 204
        assert (await client.get(f"{URL}/{created['id']}", headers=auth_headers)).status_code == 404
        assert (await client.delete(f"{URL}/{created['id']}", headers=auth_headers)).status_code == 404
        assert (await client.put(f"{URL}/999999", json=_payload(), headers=auth_headers)).status_code == 404

    async def test_duplicate_names_conflict(self, client, db_session, auth_headers):
        await _seed_taxonomy(db_session)
        first = await _make_template(client, auth_headers, name="Unique")
        await _make_template(client, auth_headers, name="Other")

        dup = await client.post(URL, json=_payload(name="  Unique  "), headers=auth_headers)
        assert dup.status_code == 409
        assert dup.json()["error"]["code"] == "CONFLICT"

        rename = await client.put(f"{URL}/{first['id']}", json=_payload(name="Other"), headers=auth_headers)
        assert rename.status_code == 409

        # Keeping the template's own name on update is not a duplicate.
        keep = await client.put(f"{URL}/{first['id']}", json=_payload(name="Unique"), headers=auth_headers)
        assert keep.status_code == 200, keep.text

    @pytest.mark.parametrize(
        "overrides",
        [
            {"name": ""},
            {"name": "   "},
            {"name": "x" * 101},
            {"description": "d" * 501},
            {"body": ""},
            {"body": "   "},
            {"body": "b" * 100_001},
            {"body": "bad\x00body"},
            {"body": "bad\x07body"},
            {"slug": "Not A Slug"},
            {"slug": "123"},
            {"category_name": "Missing"},
            {"tags": ["missing-tag"]},
            {"series_slug": "missing-series"},
            {"tags": ["t" * 51]},
            {"tags": [f"t{i}" for i in range(51)]},
        ],
    )
    async def test_validation_errors(self, client, db_session, auth_headers, overrides):
        await _seed_taxonomy(db_session)
        resp = await client.post(URL, json=_payload(**overrides), headers=auth_headers)
        assert resp.status_code == 422, resp.text
        assert resp.json()["error"]["code"] == "VALIDATION_ERROR"

    async def test_missing_required_fields_rejected(self, client, auth_headers):
        for body in ({"body": "# no name"}, {"name": "no body"}):
            resp = await client.post(URL, json=body, headers=auth_headers)
            assert resp.status_code == 422, resp.text

    async def test_audit_events_recorded(self, client, db_session, admin_user, auth_headers):
        await _seed_taxonomy(db_session)
        created = await _make_template(client, auth_headers, name="Audited")
        await client.put(
            f"{URL}/{created['id']}",
            json=_payload(name="Audited v2", body="# Two"),
            headers=auth_headers,
        )
        await client.delete(f"{URL}/{created['id']}", headers=auth_headers)

        rows = list((await db_session.execute(select(models.AuditLog).order_by(models.AuditLog.id))).scalars().all())
        assert [row.action for row in rows] == [
            "post_template.create",
            "post_template.update",
            "post_template.delete",
        ]
        assert all(row.actor_id == admin_user.id for row in rows)
        assert rows[0].target_summary == f"post template Audited (#{created['id']})"
        assert '"name": "Audited"' in rows[0].metadata_json
        assert '"name": "Audited v2"' in rows[1].metadata_json
        assert '"name": "Audited v2"' in rows[2].metadata_json


class TestApply:
    async def test_new_post_defaults_resolved_without_writes(self, client, db_session, auth_headers):
        category, tag_a, tag_b, series = await _seed_taxonomy(db_session)
        template = await _make_template(client, auth_headers)

        resp = await client.post(f"{URL}/{template['id']}/apply", json={}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["template_id"] == template["id"]
        assert body["post_id"] is None
        assert body["applied_fields"] == ["title", "slug", "body", "category", "tags", "series"]
        assert body["title"] == "Weekly digest"
        assert body["slug"] == "weekly-digest"
        assert body["body"] == "## Highlights\n\n- "
        assert body["category_id"] == category.id
        assert body["tag_ids"] == [tag_a.id, tag_b.id]
        assert body["series_id"] == series.id
        assert "published" not in body

        # Applying is read-only for new posts: no post was created or published.
        post_count = (await db_session.execute(select(func.count()).select_from(models.Post))).scalar()
        assert post_count == 0

    async def test_new_post_subset_fields(self, client, db_session, auth_headers):
        await _seed_taxonomy(db_session)
        template = await _make_template(client, auth_headers, title=None, slug=None, category_name=None, tags=[])
        resp = await client.post(
            f"{URL}/{template['id']}/apply",
            json={"fields": ["body"]},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["applied_fields"] == ["body"]
        assert body["title"] is None
        assert body["slug"] is None
        assert body["category_id"] is None
        assert body["tag_ids"] == []
        assert body["series_id"] is None

    async def test_existing_post_requires_fields_and_preserves_unselected(self, client, db_session, auth_headers):
        category, tag_a, tag_b, series = await _seed_taxonomy(db_session)
        template = await _make_template(client, auth_headers)
        post_resp = await client.post(
            "/api/admin/posts",
            json={
                "title": "Original title",
                "slug": "original-slug",
                "content": "# Original body",
                "published": False,
                "category_id": category.id,
                "tags": ["python"],
            },
            headers=auth_headers,
        )
        assert post_resp.status_code == 201, post_resp.text
        post_id = post_resp.json()["id"]

        required = await client.post(f"{URL}/{template['id']}/apply", json={"post_id": post_id}, headers=auth_headers)
        assert required.status_code == 422, required.text
        empty = await client.post(
            f"{URL}/{template['id']}/apply",
            json={"post_id": post_id, "fields": []},
            headers=auth_headers,
        )
        assert empty.status_code == 422, empty.text

        applied = await client.post(
            f"{URL}/{template['id']}/apply",
            json={"post_id": post_id, "fields": ["body"]},
            headers=auth_headers,
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["post_id"] == post_id
        assert applied.json()["applied_fields"] == ["body"]

        detail = await client.get(f"/api/admin/posts/{post_id}", headers=auth_headers)
        assert detail.status_code == 200, detail.text
        post = detail.json()
        assert post["content"] == "## Highlights\n\n- "
        assert post["title"] == "Original title"
        assert post["slug"] == "original-slug"
        assert post["published"] is False
        assert post["category_id"] == category.id
        assert set(post["tag_ids"]) == {tag_a.id}

        # Applying every defined field replaces only those fields, never publishes.
        all_fields = await client.post(
            f"{URL}/{template['id']}/apply",
            json={
                "post_id": post_id,
                "fields": ["title", "slug", "body", "category", "tags", "series"],
            },
            headers=auth_headers,
        )
        assert all_fields.status_code == 200, all_fields.text
        detail = (await client.get(f"/api/admin/posts/{post_id}", headers=auth_headers)).json()
        assert detail["title"] == "Weekly digest"
        assert detail["slug"] == "weekly-digest"
        assert detail["published"] is False
        assert detail["category_id"] == category.id
        assert set(detail["tag_ids"]) == {tag_a.id, tag_b.id}
        assert detail["series_id"] == series.id

    async def test_apply_to_existing_published_post_never_changes_publication(self, client, db_session, auth_headers):
        await _seed_taxonomy(db_session)
        template = await _make_template(client, auth_headers)
        post = await create_post(
            db_session,
            PostCreate(
                title="Published",
                slug="published-post",
                content="# Live",
                published=True,
            ),
        )
        await db_session.commit()
        before = await client.get(f"/api/admin/posts/{post.id}", headers=auth_headers)
        publish_at = before.json()["publish_at"]

        resp = await client.post(
            f"{URL}/{template['id']}/apply",
            json={"post_id": post.id, "fields": ["body", "title"]},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text

        after = (await client.get(f"/api/admin/posts/{post.id}", headers=auth_headers)).json()
        assert after["published"] is True
        assert after["publish_at"] == publish_at
        assert after["title"] == "Weekly digest"
        assert after["content"] == "## Highlights\n\n- "

    async def test_unavailable_field_and_missing_references_rejected(self, client, db_session, auth_headers):
        category, tag_a, tag_b, series = await _seed_taxonomy(db_session)
        template = await _make_template(client, auth_headers, title=None, slug=None)
        post = await create_post(
            db_session,
            PostCreate(title="P", slug="p-post", content="# x", published=False),
        )
        await db_session.commit()
        unavailable = await client.post(
            f"{URL}/{template['id']}/apply",
            json={"post_id": post.id, "fields": ["title"]},
            headers=auth_headers,
        )
        assert unavailable.status_code == 422, unavailable.text
        unknown_post = await client.post(
            f"{URL}/{template['id']}/apply",
            json={"post_id": 999999, "fields": ["body"]},
            headers=auth_headers,
        )
        assert unknown_post.status_code == 404, unknown_post.text

        # Deleting the referenced taxonomy row makes applying that field fail
        # explicitly rather than silently dropping/clearing defaults.
        await db_session.delete(tag_a)
        await db_session.delete(tag_b)
        await db_session.commit()
        missing_tags = await client.post(
            f"{URL}/{template['id']}/apply",
            json={"post_id": post.id, "fields": ["tags"]},
            headers=auth_headers,
        )
        assert missing_tags.status_code == 422, missing_tags.text
        # A field whose taxonomy still resolves (body) still applies cleanly.
        still_ok = await client.post(
            f"{URL}/{template['id']}/apply",
            json={"post_id": post.id, "fields": ["body"]},
            headers=auth_headers,
        )
        assert still_ok.status_code == 200, still_ok.text
        assert category.id and series.id

    async def test_template_crud_validation_blocks_dangling_references(self, client, db_session, auth_headers):
        category, tag_a, tag_b, series = await _seed_taxonomy(db_session)
        await db_session.delete(tag_a)
        await db_session.delete(tag_b)
        await db_session.delete(series)
        await db_session.commit()
        missing_tag = await client.post(URL, json=_payload(tags=["python"]), headers=auth_headers)
        assert missing_tag.status_code == 422
        missing_series = await client.post(URL, json=_payload(tags=[], series_slug="deep-dive"), headers=auth_headers)
        assert missing_series.status_code == 422
        assert category.id


class TestBackup:
    async def test_backup_export_preview_restore_round_trip(self, client, db_session, auth_headers):
        await _seed_taxonomy(db_session)
        first = await _make_template(client, auth_headers, name="Alpha", body="# Alpha")
        second = await _make_template(
            client,
            auth_headers,
            name="Beta",
            description=None,
            title=None,
            slug=None,
            body="# Beta",
            category_name=None,
            tags=[],
            series_slug=None,
        )

        snap = (await client.get(BACKUP_URL, headers=auth_headers)).json()
        assert [t["name"] for t in snap["post_templates"]] == ["Alpha", "Beta"]
        assert snap["post_templates"][0] == {
            "name": "Alpha",
            "description": first["description"],
            "title": first["title"],
            "slug": first["slug"],
            "body": "# Alpha",
            "category_name": "AI",
            "tags": ["python", "nuxt"],
            "series_slug": "deep-dive",
            "created_at": first["created_at"],
            "updated_at": first["updated_at"],
        }

        # Preview reports planned creates before any write.
        preview = await client.post(f"{BACKUP_URL}/preview", json=snap, headers=auth_headers)
        assert preview.status_code == 200, preview.text
        assert preview.json()["templates_created"] == 0
        assert preview.json()["templates_updated"] == 2

        # Delete both templates; preview then plans creates and restore restores.
        await db_session.execute(delete(models.PostTemplate))
        await db_session.commit()
        fresh_preview = await client.post(f"{BACKUP_URL}/preview", json=snap, headers=auth_headers)
        assert fresh_preview.status_code == 200, fresh_preview.text
        assert fresh_preview.json()["templates_created"] == 2
        assert fresh_preview.json()["templates_updated"] == 0

        restored = await client.post(f"{BACKUP_URL}/restore", json=snap, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        body = restored.json()
        assert body["templates_created"] == 2
        assert body["templates_updated"] == 0

        listed = (await client.get(URL, headers=auth_headers)).json()
        assert [item["name"] for item in listed] == ["Alpha", "Beta"]
        alpha = listed[0]
        assert alpha["body"] == "# Alpha"
        assert alpha["tags"] == ["python", "nuxt"]
        assert alpha["category_name"] == "AI"
        assert alpha["series_slug"] == "deep-dive"
        assert alpha["created_at"] == first["created_at"]
        assert alpha["updated_at"] == first["updated_at"]
        beta = listed[1]
        assert beta["description"] is None
        assert beta["title"] is None
        assert beta["slug"] is None
        assert beta["tags"] == []
        assert second["id"] > 0

        # Re-import is idempotent and counts updates.
        again_preview = await client.post(f"{BACKUP_URL}/preview", json=snap, headers=auth_headers)
        again = await client.post(f"{BACKUP_URL}/restore", json=snap, headers=auth_headers)
        assert again_preview.json()["templates_created"] == 0
        assert again_preview.json()["templates_updated"] == 2
        assert again.json()["templates_created"] == 0
        assert again.json()["templates_updated"] == 2

    async def test_v1_and_missing_section_leave_templates_untouched(self, client, db_session, auth_headers):
        await _seed_taxonomy(db_session)
        template = await _make_template(client, auth_headers, name="Kept", body="# Kept")

        v1_payload = {
            "format": "x-blog-backup",
            "version": 1,
            "post_templates": [
                {
                    "name": "Kept",
                    "body": "# Changed by v1?",
                    "created_at": "not-a-date",
                }
            ],
        }
        preview = await client.post(f"{BACKUP_URL}/preview", json=v1_payload, headers=auth_headers)
        assert preview.status_code == 200, preview.text
        assert preview.json()["templates_created"] == 0
        assert preview.json()["templates_updated"] == 0
        restored = await client.post(f"{BACKUP_URL}/restore", json=v1_payload, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        current = (await client.get(f"{URL}/{template['id']}", headers=auth_headers)).json()
        assert current["body"] == "# Kept"

        v2_without_templates = {"format": "x-blog-backup", "version": 2, "posts": []}
        restored_v2 = await client.post(f"{BACKUP_URL}/restore", json=v2_without_templates, headers=auth_headers)
        assert restored_v2.status_code == 200, restored_v2.text
        current = (await client.get(f"{URL}/{template['id']}", headers=auth_headers)).json()
        assert current["body"] == "# Kept"

    @pytest.mark.parametrize(
        "templates",
        [
            [{"name": "Same", "body": "# a"}, {"name": " Same ", "body": "# b"}],
            [{"name": "No body"}],
            [{"name": "Empty", "body": "   "}],
            [{"name": "Bad body", "body": "x\x07y"}],
            [{"name": "Bad slug", "slug": "Upper Case", "body": "# ok"}],
            [{"name": "Bad tags", "body": "# ok", "tags": ["ok", 2]}],
        ],
    )
    async def test_restore_rejects_invalid_templates_as_422(self, client, auth_headers, templates):
        payload = {"format": "x-blog-backup", "version": 2, "post_templates": templates}
        preview = await client.post(f"{BACKUP_URL}/preview", json=payload, headers=auth_headers)
        assert preview.status_code == 422, preview.text
        restored = await client.post(f"{BACKUP_URL}/restore", json=payload, headers=auth_headers)
        assert restored.status_code == 422, restored.text
        assert restored.json() == preview.json()

    async def test_restore_template_cap_enforced(self, client, auth_headers):
        templates = [{"name": f"t{i}", "body": "# x"} for i in range(501)]
        payload = {"format": "x-blog-backup", "version": 2, "post_templates": templates}
        for path in ("preview", "restore"):
            resp = await client.post(f"{BACKUP_URL}/{path}", json=payload, headers=auth_headers)
            assert resp.status_code == 422, resp.text

    async def test_restore_template_validation_error_mentions_field(self, client, auth_headers):
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            "post_templates": [{"name": "Bad", "body": ""}],
        }
        resp = await client.post(f"{BACKUP_URL}/preview", json=payload, headers=auth_headers)
        assert resp.status_code == 422
        detail = resp.json()["error"]["message"]
        assert "post_templates[0]" in detail
