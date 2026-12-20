"""Admin audit log persistence, API filters, mutation coverage, and redaction."""

from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select

from app import models
from app.repositories._base import utc_now_naive
from app.routers import upload as upload_module
from app.services import audit as audit_service

pytestmark = pytest.mark.usefixtures("isolated_upload_dir")


def _png_bytes(width: int = 4, height: int = 4) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), (30, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


async def _upload(client, headers) -> str:
    resp = await client.post(
        "/api/upload",
        files={"file": ("audit.png", _png_bytes(), "image/png")},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["url"]


async def _create_post(client, headers, slug: str, *, published: bool = False) -> int:
    resp = await client.post(
        "/api/admin/posts",
        json={"title": f"Title {slug}", "slug": slug, "content": "# body", "published": published},
        headers={**headers, "Content-Type": "application/json"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _create_page(client, headers, slug: str, *, content: str = "body") -> int:
    resp = await client.post(
        "/api/admin/pages",
        json={"title": f"Page {slug}", "slug": slug, "content": content, "published": False},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _events(db_session, action: str | None = None) -> list[models.AuditLog]:
    stmt = select(models.AuditLog).order_by(models.AuditLog.id)
    if action is not None:
        stmt = stmt.where(models.AuditLog.action == action)
    return list((await db_session.execute(stmt)).scalars().all())


def _media_archive(files: dict[str, bytes]) -> bytes:
    manifest = {
        "format": "x-blog-media-archive",
        "version": 1,
        "exported_at": "2026-12-16T05:00:00",
        "files": [
            {"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for path, data in sorted(files.items())
        ],
    }
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        for path, data in sorted(files.items()):
            zf.writestr(path, data)
    return buf.getvalue()


async def test_audit_api_auth_pagination_filters_and_deterministic_order(
    client, db_session, admin_user, auth_headers, editor_headers, monkeypatch
):
    base = datetime(2026, 12, 10, 12, 0, 0)
    rows = [
        models.AuditLog(
            created_at=base,
            actor_id=admin_user.id,
            actor_role="superuser",
            action="site_setting.update",
            target_summary="first",
            metadata_json='{"value": "true"}',
        ),
        models.AuditLog(
            created_at=base,
            actor_id=admin_user.id,
            actor_role="superuser",
            action="site_setting.update",
            target_summary="second-same-timestamp",
            metadata_json="{}",
        ),
        models.AuditLog(
            created_at=base + timedelta(days=1),
            actor_id=admin_user.id + 99,
            actor_role="editor",
            action="page.delete",
            target_summary="page privacy — Privacy (#1)",
            metadata_json='{"page_id": 1}',
        ),
    ]
    db_session.add_all(rows)
    await db_session.commit()

    assert (await client.get("/api/admin/audit-logs")).status_code == 401
    registration = await client.post(
        "/api/reader/register",
        json={"email": "audit-reader@example.com", "password": "readerpass123"},
    )
    reader_headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    assert (await client.get("/api/admin/audit-logs", headers=reader_headers)).status_code == 401
    # Editors are admins too (admin-only, not superuser-only).
    assert (await client.get("/api/admin/audit-logs", headers=editor_headers)).status_code == 200

    response = await client.get("/api/admin/audit-logs", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    # Newest first; equal timestamps tiebreak by id desc.
    assert [item["id"] for item in body["items"]] == [rows[2].id, rows[1].id, rows[0].id]
    assert body["pagination"] == {"total": 3, "page": 1, "limit": 20, "total_pages": 1}
    assert body["items"][0]["metadata"] == {"page_id": 1}
    assert body["items"][0]["actor_id"] == admin_user.id + 99
    assert body["items"][0]["actor_role"] == "editor"
    assert body["items"][0]["created_at"] == "2026-12-11T12:00:00"

    by_action = await client.get("/api/admin/audit-logs?action=site_setting.update", headers=auth_headers)
    assert by_action.json()["pagination"]["total"] == 2
    assert [item["target_summary"] for item in by_action.json()["items"]] == [
        "second-same-timestamp",
        "first",
    ]

    by_actor = await client.get(f"/api/admin/audit-logs?actor_id={admin_user.id + 99}", headers=auth_headers)
    assert by_actor.json()["pagination"]["total"] == 1
    assert by_actor.json()["items"][0]["action"] == "page.delete"

    by_target = await client.get("/api/admin/audit-logs?target=PRIVACY", headers=auth_headers)
    assert by_target.json()["pagination"]["total"] == 1
    assert by_target.json()["items"][0]["action"] == "page.delete"
    target_combined = await client.get(
        f"/api/admin/audit-logs?target=second&action=site_setting.update&actor_id={admin_user.id}",
        headers=auth_headers,
    )
    assert target_combined.json()["pagination"]["total"] == 1
    assert target_combined.json()["items"][0]["target_summary"] == "second-same-timestamp"
    literal_wildcard = await client.get("/api/admin/audit-logs?target=%25", headers=auth_headers)
    assert literal_wildcard.json()["pagination"]["total"] == 0
    assert (await client.get("/api/admin/audit-logs?target=bad%00value", headers=auth_headers)).status_code == 422

    date_filtered = await client.get(
        "/api/admin/audit-logs?date_from=2026-12-10&date_to=2026-12-10", headers=auth_headers
    )
    assert date_filtered.json()["pagination"]["total"] == 2
    later = await client.get("/api/admin/audit-logs?date_from=2026-12-10T12:01:00", headers=auth_headers)
    assert later.json()["pagination"]["total"] == 1

    paged = await client.get("/api/admin/audit-logs?page=2&limit=2", headers=auth_headers)
    assert paged.json()["pagination"] == {"total": 3, "page": 2, "limit": 2, "total_pages": 2}
    assert [item["id"] for item in paged.json()["items"]] == [rows[0].id]

    empty = await client.get("/api/admin/audit-logs?page=5&limit=2", headers=auth_headers)
    assert empty.json()["items"] == []
    assert empty.json()["pagination"]["total_pages"] == 2

    alias_paged = await client.get("/api/admin/audit-logs?page=1&page_size=1", headers=auth_headers)
    assert alias_paged.json()["pagination"]["limit"] == 1
    assert len(alias_paged.json()["items"]) == 1
    alias_actor = await client.get(f"/api/admin/audit-logs?actor={admin_user.id + 99}", headers=auth_headers)
    assert alias_actor.json()["pagination"]["total"] == 1

    assert (await client.get("/api/admin/audit-logs?limit=0", headers=auth_headers)).status_code == 422
    assert (await client.get("/api/admin/audit-logs?limit=101", headers=auth_headers)).status_code == 422
    assert (await client.get("/api/admin/audit-logs?date_from=not-a-date", headers=auth_headers)).status_code == 422

    assert (await client.get("/api/admin/audit-logs/export")).status_code == 401
    assert (await client.get("/api/admin/audit-logs/export", headers=reader_headers)).status_code == 401
    assert (await client.get("/api/admin/audit-logs/export", headers=editor_headers)).status_code == 200
    exported = await client.get("/api/admin/audit-logs/export", headers=auth_headers)
    assert exported.status_code == 200, exported.text
    exported_body = exported.json()
    assert exported_body["schema_version"] == audit_service.AUDIT_EXPORT_SCHEMA
    assert exported_body["exported_at"]
    assert exported_body["filters"] == {
        "action": None,
        "actor_id": None,
        "target": None,
        "date_from": None,
        "date_to": None,
    }
    assert exported_body["total"] == 3
    assert exported_body["returned"] == 3
    assert exported_body["truncated"] is False
    assert [item["id"] for item in exported_body["items"]] == [rows[2].id, rows[1].id, rows[0].id]
    assert exported_body["items"][0]["metadata"] == {"page_id": 1}
    filtered_export = await client.get(
        f"/api/admin/audit-logs/export?action=site_setting.update&actor={admin_user.id + 99}",
        headers=auth_headers,
    )
    assert filtered_export.status_code == 200, filtered_export.text
    filtered_body = filtered_export.json()
    assert filtered_body["filters"] == {
        "action": "site_setting.update",
        "actor_id": admin_user.id + 99,
        "target": None,
        "date_from": None,
        "date_to": None,
    }
    assert filtered_body["total"] == 0
    assert filtered_body["items"] == []
    target_export = await client.get(
        "/api/admin/audit-logs/export?target=privacy&action=page.delete",
        headers=auth_headers,
    )
    assert target_export.status_code == 200
    target_body = target_export.json()
    assert target_body["filters"] == {
        "action": "page.delete",
        "actor_id": None,
        "target": "privacy",
        "date_from": None,
        "date_to": None,
    }
    assert target_body["total"] == 1
    assert [item["id"] for item in target_body["items"]] == [rows[2].id]
    date_export = await client.get(
        "/api/admin/audit-logs/export?date_from=2026-12-10&date_to=2026-12-10",
        headers=auth_headers,
    )
    assert date_export.status_code == 200
    assert date_export.json()["total"] == 2
    assert (
        await client.get("/api/admin/audit-logs/export?date_from=not-a-date", headers=auth_headers)
    ).status_code == 422
    monkeypatch.setattr(audit_service, "AUDIT_EXPORT_MAX_ITEMS", 2)
    truncated = await client.get("/api/admin/audit-logs/export", headers=auth_headers)
    assert truncated.status_code == 200
    assert truncated.json()["total"] == 3
    assert truncated.json()["returned"] == 2
    assert truncated.json()["truncated"] is True
    assert [item["id"] for item in truncated.json()["items"]] == [rows[2].id, rows[1].id]


async def test_backup_and_media_archive_restore_audited_and_audit_excluded_from_snapshot(
    client, db_session, admin_user, auth_headers
):
    post_id = await _create_post(client, auth_headers, "backup-audit")
    assert post_id > 0
    page_id = await _create_page(client, auth_headers, "backup-page")
    assert page_id > 0

    # Existing audit row must survive a content restore and never appear in the snapshot.
    existing = models.AuditLog(
        created_at=utc_now_naive() - timedelta(hours=1),
        actor_id=admin_user.id,
        actor_role="superuser",
        action="site_setting.update",
        target_summary="sentinel-before-backup",
        metadata_json="{}",
    )
    db_session.add(existing)
    await db_session.commit()

    snapshot_response = await client.get("/api/admin/backup", headers=auth_headers)
    assert snapshot_response.status_code == 200
    snapshot = snapshot_response.json()
    assert "audit_logs" not in snapshot
    raw_snapshot = snapshot_response.text
    assert "sentinel-before-backup" not in raw_snapshot
    assert "audit_logs" not in raw_snapshot

    restore = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
    assert restore.status_code == 200, restore.text
    restore_events = await _events(db_session, audit_service.ACTION_BACKUP_RESTORE)
    assert len(restore_events) == 1
    event = restore_events[0]
    assert event.actor_id == admin_user.id
    assert event.actor_role == "superuser"
    assert "content snapshot restore" in event.target_summary
    assert json.loads(event.metadata_json)["counts"]["posts_updated"] == 1
    # Pre-existing audit row survives the content restore.
    assert [row.id for row in await _events(db_session) if row.target_summary == "sentinel-before-backup"] == [
        existing.id
    ]

    before_failed = len(await _events(db_session, audit_service.ACTION_BACKUP_RESTORE))
    failed = await client.post(
        "/api/admin/backup/restore",
        json={**snapshot, "version": 99},
        headers=auth_headers,
    )
    assert failed.status_code == 422
    assert len(await _events(db_session, audit_service.ACTION_BACKUP_RESTORE)) == before_failed

    media_bytes = _png_bytes()
    archive = _media_archive({"uploads/2026/12/11111111-2222-4333-8444-555555555555.png": media_bytes})
    restored = await client.post(
        "/api/admin/backup/media/restore",
        headers=auth_headers,
        files={"file": ("media.zip", archive, "application/zip")},
    )
    assert restored.status_code == 200, restored.text
    media_events = await _events(db_session, audit_service.ACTION_MEDIA_ARCHIVE_RESTORE)
    assert len(media_events) == 1
    media_event = media_events[0]
    assert media_event.actor_id == admin_user.id
    assert media_event.actor_role == "superuser"
    assert "media archive restore" in media_event.target_summary
    assert json.loads(media_event.metadata_json) == {"restored": 1, "skipped": 0, "total": 1}

    before_media_failed = len(await _events(db_session, audit_service.ACTION_MEDIA_ARCHIVE_RESTORE))
    bad_archive = await client.post(
        "/api/admin/backup/media/restore",
        headers=auth_headers,
        files={"file": ("bad.zip", b"not a zip", "application/zip")},
    )
    assert bad_archive.status_code == 422
    assert len(await _events(db_session, audit_service.ACTION_MEDIA_ARCHIVE_RESTORE)) == before_media_failed


async def test_media_delete_batch_and_unreferenced_cleanup_audited(client, db_session, admin_user, auth_headers):
    single_url = await _upload(client, auth_headers)
    parts = single_url.split("/")
    year, month, filename = parts[-3], parts[-2], parts[-1]
    deleted = await client.delete(f"/api/upload/files/{year}/{month}/{filename}", headers=auth_headers)
    assert deleted.status_code == 204
    events = await _events(db_session, audit_service.ACTION_MEDIA_DELETE)
    assert len(events) == 1
    assert events[0].target_summary == single_url
    assert events[0].actor_id == admin_user.id
    assert events[0].actor_role == "superuser"

    # A refused delete (referenced image) must not be recorded as success.
    referenced_url = await _upload(client, auth_headers)
    post = models.Post(title="Uses media", slug="uses-media", content=f"![x]({referenced_url})", published=False)
    db_session.add(post)
    await db_session.commit()
    ref_parts = referenced_url.split("/")
    refused = await client.delete(
        f"/api/upload/files/{ref_parts[-3]}/{ref_parts[-2]}/{ref_parts[-1]}",
        headers=auth_headers,
    )
    assert refused.status_code == 409
    assert len(await _events(db_session, audit_service.ACTION_MEDIA_DELETE)) == 1

    batch_urls = [await _upload(client, auth_headers), await _upload(client, auth_headers)]
    batch = await client.post("/api/upload/files/batch-delete", json={"urls": batch_urls}, headers=auth_headers)
    assert batch.status_code == 200
    assert batch.json() == {"deleted": 2}
    batch_events = await _events(db_session, audit_service.ACTION_MEDIA_BATCH_DELETE)
    assert len(batch_events) == 1
    assert all(url in batch_events[0].target_summary for url in batch_urls)
    assert json.loads(batch_events[0].metadata_json)["deleted"] == 2

    cleanup_url = await _upload(client, auth_headers)
    page_url = await _upload(client, auth_headers)
    page_id = await _create_page(client, auth_headers, "cleanup-page", content=f"![p]({page_url})")
    assert page_id > 0
    cleanup = await client.post("/api/upload/files/cleanup-unreferenced", headers=auth_headers)
    assert cleanup.status_code == 200, cleanup.text
    assert cleanup.json() == {"deleted": 1}
    cleanup_events = await _events(db_session, audit_service.ACTION_MEDIA_CLEANUP)
    assert len(cleanup_events) == 1
    assert cleanup_url in cleanup_events[0].target_summary
    assert json.loads(cleanup_events[0].metadata_json)["deleted"] == 1

    # The page-referenced upload is kept; the unreferenced original is gone.
    def _path(url: str) -> Path:
        p = url.split("/")
        return Path(upload_module.STATIC_DIR) / "uploads" / p[-3] / p[-2] / p[-1]

    assert not _path(cleanup_url).exists()
    assert _path(page_url).exists()
    # Auth required on cleanup.
    assert (await client.post("/api/upload/files/cleanup-unreferenced")).status_code == 401


async def test_post_page_preview_settings_and_admin_user_audit(client, db_session, admin_user, auth_headers):
    post_id = await _create_post(client, auth_headers, "audit-post")
    # Preview mint -> no token/password anywhere in the audit row.
    mint = await client.post(f"/api/admin/posts/{post_id}/preview-link", headers=auth_headers)
    assert mint.status_code == 200
    preview_token = mint.json()["token"]
    mint_events = await _events(db_session, audit_service.ACTION_PREVIEW_LINK_MINT)
    assert len(mint_events) == 1
    mint_event = mint_events[0]
    assert "audit-post" in mint_event.target_summary
    assert preview_token not in mint_event.target_summary
    assert preview_token not in mint_event.metadata_json
    assert "token" not in json.loads(mint_event.metadata_json)

    link_id = mint.json()["id"]
    revoke = await client.delete(
        f"/api/admin/posts/{post_id}/preview-links/{link_id}",
        headers=auth_headers,
    )
    assert revoke.status_code == 204
    revoke_events = await _events(db_session, audit_service.ACTION_PREVIEW_LINK_REVOKE)
    assert len(revoke_events) == 1
    assert "audit-post" in revoke_events[0].target_summary

    # Failed mint (published post) is not recorded.
    published_id = await _create_post(client, auth_headers, "published-no-preview", published=True)
    before_mint = len(await _events(db_session, audit_service.ACTION_PREVIEW_LINK_MINT))
    failed_mint = await client.post(f"/api/admin/posts/{published_id}/preview-link", headers=auth_headers)
    assert failed_mint.status_code == 400
    assert len(await _events(db_session, audit_service.ACTION_PREVIEW_LINK_MINT)) == before_mint

    # Second draft post for revoke-all.
    draft2 = await _create_post(client, auth_headers, "audit-post-2")
    mint2 = await client.post(f"/api/admin/posts/{draft2}/preview-link", headers=auth_headers)
    assert mint2.status_code == 200
    revoke_all = await client.delete(f"/api/admin/posts/{draft2}/preview-links", headers=auth_headers)
    assert revoke_all.status_code == 200
    revoke_all_events = await _events(db_session, audit_service.ACTION_PREVIEW_LINK_REVOKE_ALL)
    assert len(revoke_all_events) == 1
    assert "audit-post-2" in revoke_all_events[0].target_summary
    assert json.loads(revoke_all_events[0].metadata_json)["revoked"] == 1

    # Post delete + failed delete.
    delete_post = await client.delete(f"/api/admin/posts/{post_id}", headers=auth_headers)
    assert delete_post.status_code == 204
    post_delete_events = await _events(db_session, audit_service.ACTION_POST_DELETE)
    assert len(post_delete_events) == 1
    assert "audit-post" in post_delete_events[0].target_summary
    assert "Title audit-post" in post_delete_events[0].target_summary
    failed_delete = await client.delete(f"/api/admin/posts/{post_id}", headers=auth_headers)
    assert failed_delete.status_code == 404
    assert len(await _events(db_session, audit_service.ACTION_POST_DELETE)) == 1

    # Page delete + failed delete.
    page_id = await _create_page(client, auth_headers, "audit-page")
    page_delete = await client.delete(f"/api/admin/pages/{page_id}", headers=auth_headers)
    assert page_delete.status_code == 204
    page_events = await _events(db_session, audit_service.ACTION_PAGE_DELETE)
    assert len(page_events) == 1
    assert "audit-page" in page_events[0].target_summary
    assert "Page audit-page" in page_events[0].target_summary
    failed_page = await client.delete(f"/api/admin/pages/{page_id}", headers=auth_headers)
    assert failed_page.status_code == 404
    assert len(await _events(db_session, audit_service.ACTION_PAGE_DELETE)) == 1

    # Site setting changes (successful only).
    setting_url = "/api/admin/settings/auto_approve_reader_comments"
    assert (await client.put(setting_url, json={"value": "true"}, headers=auth_headers)).status_code == 200
    setting_events = await _events(db_session, audit_service.ACTION_SITE_SETTING_UPDATE)
    assert len(setting_events) == 1
    assert setting_events[0].target_summary == "auto_approve_reader_comments"
    assert json.loads(setting_events[0].metadata_json) == {
        "key": "auto_approve_reader_comments",
        "previous": None,
        "value": "true",
    }
    invalid_setting = await client.put(setting_url, json={"value": "banana"}, headers=auth_headers)
    assert invalid_setting.status_code == 422
    assert len(await _events(db_session, audit_service.ACTION_SITE_SETTING_UPDATE)) == 1
    assert (await client.put(setting_url, json={"value": "false"}, headers=auth_headers)).status_code == 200
    setting_events = await _events(db_session, audit_service.ACTION_SITE_SETTING_UPDATE)
    assert len(setting_events) == 2
    assert json.loads(setting_events[1].metadata_json)["previous"] == "true"

    # Admin user create/update/role-change/delete (password never stored).
    created = await client.post(
        "/api/admin/users",
        json={"username": "audit-target", "password": "super-secret-password"},
        headers=auth_headers,
    )
    assert created.status_code == 200
    target_id = created.json()["id"]
    create_events = await _events(db_session, audit_service.ACTION_ADMIN_USER_CREATE)
    assert len(create_events) == 1
    assert "audit-target" in create_events[0].target_summary
    assert "super-secret-password" not in create_events[0].metadata_json
    assert "password" not in json.loads(create_events[0].metadata_json)

    failed_user = await client.post(
        "/api/admin/users",
        json={"username": "audit-target", "password": "super-secret-password"},
        headers=auth_headers,
    )
    assert failed_user.status_code == 400
    assert len(await _events(db_session, audit_service.ACTION_ADMIN_USER_CREATE)) == 1

    profile = await client.patch(
        f"/api/admin/users/{target_id}",
        json={"display_name": "Target Writer"},
        headers=auth_headers,
    )
    assert profile.status_code == 200
    update_events = await _events(db_session, audit_service.ACTION_ADMIN_USER_UPDATE)
    assert len(update_events) == 1
    assert json.loads(update_events[0].metadata_json)["fields"] == ["display_name"]

    role_change = await client.patch(
        f"/api/admin/users/{target_id}",
        json={"role": "superuser"},
        headers=auth_headers,
    )
    assert role_change.status_code == 200
    assert role_change.json()["role"] == "superuser"
    assert role_change.json()["is_superuser"] is True
    role_events = await _events(db_session, audit_service.ACTION_ADMIN_USER_ROLE_CHANGE)
    assert len(role_events) == 1
    assert json.loads(role_events[0].metadata_json)["previous_role"] == "editor"
    assert json.loads(role_events[0].metadata_json)["role"] == "superuser"

    unknown_role = await client.patch(f"/api/admin/users/{target_id}", json={"role": "owner"}, headers=auth_headers)
    assert unknown_role.status_code == 422
    assert len(await _events(db_session, audit_service.ACTION_ADMIN_USER_ROLE_CHANGE)) == 1

    deleted_user = await client.delete(f"/api/admin/users/{target_id}", headers=auth_headers)
    assert deleted_user.status_code == 204
    delete_user_events = await _events(db_session, audit_service.ACTION_ADMIN_USER_DELETE)
    assert len(delete_user_events) == 1
    assert "audit-target" in delete_user_events[0].target_summary

    # Self delete is refused and not recorded as success.
    self_delete = await client.delete(f"/api/admin/users/{admin_user.id}", headers=auth_headers)
    assert self_delete.status_code == 400
    assert len(await _events(db_session, audit_service.ACTION_ADMIN_USER_DELETE)) == 1


async def test_bulk_post_status_and_taxonomy_audited(client, db_session, auth_headers):
    first = await _create_post(client, auth_headers, "bulk-one")
    second = await _create_post(client, auth_headers, "bulk-two")

    status_resp = await client.post(
        "/api/admin/posts/bulk/status",
        json={"ids": [first, second], "status": "published"},
        headers=auth_headers,
    )
    assert status_resp.status_code == 200
    status_events = await _events(db_session, audit_service.ACTION_POST_BULK_STATUS)
    assert len(status_events) == 1
    assert "bulk-one" in status_events[0].target_summary
    assert "bulk-two" in status_events[0].target_summary
    metadata = json.loads(status_events[0].metadata_json)
    assert metadata["status"] == "published"
    assert metadata["updated"] == 2
    assert metadata["post_ids"] == [first, second]

    failed_status = await client.post(
        "/api/admin/posts/bulk/status",
        json={"ids": [first, 999999], "status": "draft"},
        headers=auth_headers,
    )
    assert failed_status.status_code == 422
    assert len(await _events(db_session, audit_service.ACTION_POST_BULK_STATUS)) == 1

    category = await client.post("/api/admin/categories", json={"name": "AuditCat"}, headers=auth_headers)
    assert category.status_code == 200
    taxonomy = await client.post(
        "/api/admin/posts/bulk/taxonomy",
        json={"ids": [first, second], "category_id": category.json()["id"], "add_tag_ids": []},
        headers=auth_headers,
    )
    assert taxonomy.status_code == 200
    taxonomy_events = await _events(db_session, audit_service.ACTION_POST_BULK_TAXONOMY)
    assert len(taxonomy_events) == 1
    assert "bulk-one" in taxonomy_events[0].target_summary
    taxonomy_meta = json.loads(taxonomy_events[0].metadata_json)
    assert taxonomy_meta["category_id"] == category.json()["id"]
    assert taxonomy_meta["updated"] == 2

    failed_taxonomy = await client.post(
        "/api/admin/posts/bulk/taxonomy",
        json={"ids": [first]},
        headers=auth_headers,
    )
    assert failed_taxonomy.status_code == 422
    assert len(await _events(db_session, audit_service.ACTION_POST_BULK_TAXONOMY)) == 1


async def test_audit_metadata_redacts_secrets_and_bounds_size(db_session, admin_user):
    long_value = "x" * 1000
    row = await audit_service.record_audit_event(
        db_session,
        admin_user,
        "site_setting.update",
        "target eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature Bearer abc123",
        {
            "password": "hunter2",
            "new_token": "tok-123",
            "nested": {"api_key": "k", "safe": "ok"},
            "authorization": "Bearer secret",
            "list": list(range(50)),
            "long": long_value,
            "jwt_text": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature",
        },
    )
    raw = row.metadata_json
    assert "hunter2" not in raw
    assert "tok-123" not in raw
    assert "Bearer secret" not in raw
    assert "signature" not in raw
    assert '"password": "[REDACTED]"' in raw
    assert '"new_token": "[REDACTED]"' in raw
    assert '"api_key": "[REDACTED]"' in raw
    assert "eyJ" not in row.target_summary
    assert "abc123" not in row.target_summary
    parsed = json.loads(raw)
    assert parsed["nested"]["safe"] == "ok"
    assert len(parsed["list"]) == 21  # 20 items + "+30 more"
    assert len(parsed["long"]) <= 301
    assert len(raw) <= audit_service.MAX_METADATA_JSON + 100
    assert row.actor_id == admin_user.id
    assert row.actor_role == "superuser"
    assert row.created_at is not None
