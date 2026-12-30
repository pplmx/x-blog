"""Walletless publication manifest tests: signing, idempotency, chain, visibility."""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from sqlalchemy import delete, func, select

from app import models
from app.core.config import settings
from app.services import publication_manifest as manifest_service


def _private_key_b64() -> str:
    raw = Ed25519PrivateKey.generate().private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


@pytest.fixture
def manifest_enabled(monkeypatch):
    private_key = _private_key_b64()
    monkeypatch.setattr(settings, "publication_manifest_enabled", True)
    monkeypatch.setattr(settings, "publication_manifest_private_key", private_key)
    monkeypatch.setattr(settings, "site_url", "https://blog.example")
    return private_key


async def _add_manifest_post(
    db_session,
    admin_user,
    *,
    slug: str = "manifest-post",
    published: bool = True,
    publish_at: datetime | None = None,
    content: str = "# Hello manifest\n\nBody **markdown**.",
):
    category = (
        (await db_session.execute(select(models.Category).where(models.Category.name == "Tech"))).scalars().first()
    )
    if category is None:
        category = models.Category(name="Tech")
        db_session.add(category)
    tag_rust = (await db_session.execute(select(models.Tag).where(models.Tag.name == "Rust"))).scalars().first()
    if tag_rust is None:
        tag_rust = models.Tag(name="Rust")
        db_session.add(tag_rust)
    tag_python = (await db_session.execute(select(models.Tag).where(models.Tag.name == "Python"))).scalars().first()
    if tag_python is None:
        tag_python = models.Tag(name="Python")
        db_session.add(tag_python)
    series = (await db_session.execute(select(models.Series).where(models.Series.slug == "series"))).scalars().first()
    if series is None:
        series = models.Series(title="Series", slug="series", description=None)
        db_session.add(series)
    await db_session.flush()
    if admin_user.display_name != "Alice":
        admin_user.display_name = "Alice"
    post = models.Post(
        title="发布版本 Manifest",
        slug=slug,
        language="zh",
        content=content,
        excerpt="摘要",
        published=published,
        publish_at=publish_at or datetime(2026, 1, 2, 3, 4, 5),
        created_at=datetime(2026, 1, 1, 0, 0, 0),
        updated_at=datetime(2026, 1, 1, 0, 0, 0),
        cover_image="https://cdn.example/cover.png",
        category_id=category.id,
        series_id=series.id,
        series_order=2,
        author_id=admin_user.id,
    )
    post.tags = [tag_rust, tag_python]
    db_session.add(post)
    await db_session.commit()
    return post


def _assert_envelope_valid(envelope: dict, public_key: str) -> bytes:
    manifest = envelope["manifest"]
    canonical = manifest_service.canonical_json_bytes(manifest)
    assert envelope["canonical_sha256"] == hashlib.sha256(canonical).hexdigest()
    assert envelope["signature"]["algorithm"] == "Ed25519"
    assert envelope["signature"]["key_id"] == manifest["key_id"]
    assert manifest_service.verify_signature(canonical, envelope["signature"]["value"], public_key)
    assert (
        manifest["publication_sha256"]
        == hashlib.sha256(manifest_service.canonical_json_bytes(manifest["publication"])).hexdigest()
    )
    return canonical


async def test_issue_latest_list_keyring_and_signature_verification(
    client, db_session, auth_headers, admin_user, manifest_enabled, monkeypatch
):
    monkeypatch.setattr(settings, "site_language", "zh-CN")
    post = await _add_manifest_post(db_session, admin_user)
    response = await client.post(
        f"/api/admin/posts/{post.id}/manifests",
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reused"] is False
    envelope = body["manifest"]
    assert envelope["schema_version"] == manifest_service.ENVELOPE_SCHEMA
    manifest = envelope["manifest"]
    publication = manifest["publication"]
    assert manifest["schema"] == manifest_service.MANIFEST_SCHEMA
    assert manifest["canonicalization"] == manifest_service.CANONICALIZATION
    assert manifest["version"] == 1
    assert manifest["previous_manifest_sha256"] is None
    assert manifest["key_id"].startswith("ed25519:")
    assert manifest["site_url"] == "https://blog.example"
    assert publication["url"] == "https://blog.example/posts/manifest-post"
    assert publication["title"] == "发布版本 Manifest"
    assert publication["excerpt"] == "摘要"
    assert publication["author"] == "Alice"
    assert publication["category"] == "Tech"
    assert publication["series"] == "series"
    assert publication["series_order"] == 2
    assert publication["tags"] == ["Python", "Rust"]
    assert publication["published_at"] == "2026-01-02T03:04:05Z"
    assert publication["content_bytes"] == len(post.content.encode("utf-8"))
    assert publication["content_sha256"] == hashlib.sha256(post.content.encode("utf-8")).hexdigest()
    assert publication["content_format"] == "text/markdown; charset=utf-8"
    assert "sk-test-secret" not in response.text

    keyring_resp = await client.get("/api/publication-manifests/keyring")
    assert keyring_resp.status_code == 200
    keyring = keyring_resp.json()
    assert keyring["schema_version"] == manifest_service.KEYRING_SCHEMA
    key = next(item for item in keyring["keys"] if item["key_id"] == manifest["key_id"])
    assert key["algorithm"] == "Ed25519"
    assert key["public_key"] != manifest_enabled
    _assert_envelope_valid(envelope, key["public_key"])

    latest = await client.get("/api/posts/manifest-post/manifests/latest")
    assert latest.status_code == 200
    assert latest.json() == envelope
    listed = await client.get("/api/posts/manifest-post/manifests")
    assert listed.status_code == 200
    assert listed.json() == {"post_slug": "manifest-post", "manifests": [envelope]}
    versioned = await client.get("/api/posts/manifest-post/manifests/1")
    assert versioned.status_code == 200
    assert versioned.json() == envelope
    assert (await client.get("/api/posts/manifest-post/manifests/2")).status_code == 404

    audit = (
        (
            await db_session.execute(
                select(models.AuditLog).where(models.AuditLog.action == "publication_manifest.issue")
            )
        )
        .scalars()
        .all()
    )
    assert len(audit) == 1
    metadata = json.loads(audit[0].metadata_json)
    assert metadata["post_id"] == post.id
    assert metadata["slug"] == "manifest-post"
    assert metadata["version"] == 1
    assert metadata["manifest_sha256"] == envelope["canonical_sha256"]
    assert metadata["key_id"] == manifest["key_id"]
    assert manifest_enabled not in audit[0].metadata_json


@pytest.mark.usefixtures("manifest_enabled")
async def test_manifest_coverage_tracks_published_post_statuses(
    client, db_session, auth_headers, admin_user, monkeypatch
):
    first = await _add_manifest_post(db_session, admin_user, slug="coverage-one")
    second = await _add_manifest_post(db_session, admin_user, slug="coverage-two")
    await _add_manifest_post(db_session, admin_user, slug="coverage-draft", published=False)
    assert (await client.get("/api/admin/publication-manifests/coverage")).status_code == 401
    unsigned = await client.get("/api/admin/publication-manifests/coverage", headers=auth_headers)
    assert unsigned.status_code == 200, unsigned.text
    unsigned_body = unsigned.json()
    assert unsigned_body["schema_version"] == manifest_service.MANIFEST_COVERAGE_SCHEMA
    assert unsigned_body["total_published"] == 2
    assert unsigned_body["counts"] == {
        "unsigned": 2,
        "current": 0,
        "changed": 0,
        "key_changed": 0,
    }
    assert unsigned_body["signing_key_id"]
    assert [item["slug"] for item in unsigned_body["attention"]] == [
        "coverage-one",
        "coverage-two",
    ]
    assert all(item["latest_version"] is None for item in unsigned_body["attention"])

    first_issue = await client.post(f"/api/admin/posts/{first.id}/manifests", headers=auth_headers)
    assert first_issue.status_code == 200
    partial = (await client.get("/api/admin/publication-manifests/coverage", headers=auth_headers)).json()
    assert partial["counts"] == {"unsigned": 1, "current": 1, "changed": 0, "key_changed": 0}
    assert [item["slug"] for item in partial["attention"]] == ["coverage-two"]

    second_issue = await client.post(f"/api/admin/posts/{second.id}/manifests", headers=auth_headers)
    assert second_issue.status_code == 200
    updated = await client.put(
        f"/api/admin/posts/{second.id}",
        headers=auth_headers,
        json={"content": "# Changed coverage content"},
    )
    assert updated.status_code == 200, updated.text
    changed = (await client.get("/api/admin/publication-manifests/coverage", headers=auth_headers)).json()
    assert changed["counts"] == {"unsigned": 0, "current": 1, "changed": 1, "key_changed": 0}
    assert changed["attention"] == [
        {
            "post_id": second.id,
            "slug": "coverage-two",
            "title": "发布版本 Manifest",
            "status": "changed",
            "latest_version": 1,
        }
    ]

    previous_key_id = changed["signing_key_id"]
    monkeypatch.setattr(settings, "publication_manifest_private_key", _private_key_b64())
    rotated = (await client.get("/api/admin/publication-manifests/coverage", headers=auth_headers)).json()
    assert rotated["signing_key_id"] != previous_key_id
    assert rotated["counts"] == {"unsigned": 0, "current": 0, "changed": 1, "key_changed": 1}
    assert [(item["slug"], item["status"]) for item in rotated["attention"]] == [
        ("coverage-one", "key_changed"),
        ("coverage-two", "changed"),
    ]

    unpublished = await client.put(
        f"/api/admin/posts/{first.id}",
        headers=auth_headers,
        json={"published": False},
    )
    assert unpublished.status_code == 200, unpublished.text
    after_unpublish = (await client.get("/api/admin/publication-manifests/coverage", headers=auth_headers)).json()
    assert after_unpublish["total_published"] == 1
    assert after_unpublish["counts"] == {
        "unsigned": 0,
        "current": 0,
        "changed": 1,
        "key_changed": 0,
    }
    assert [item["slug"] for item in after_unpublish["attention"]] == ["coverage-two"]


@pytest.mark.usefixtures("manifest_enabled")
async def test_manifest_status_tracks_content_and_key_changes(
    client, db_session, auth_headers, admin_user, monkeypatch
):
    post = await _add_manifest_post(db_session, admin_user)
    assert (await client.get(f"/api/admin/posts/{post.id}/manifest-status")).status_code == 401
    assert (await client.get("/api/admin/posts/999999/manifest-status", headers=auth_headers)).status_code == 404
    unsigned = await client.get(f"/api/admin/posts/{post.id}/manifest-status", headers=auth_headers)
    assert unsigned.status_code == 200, unsigned.text
    unsigned_body = unsigned.json()
    assert unsigned_body["schema_version"] == manifest_service.MANIFEST_STATUS_SCHEMA
    assert unsigned_body["eligible"] is True
    assert unsigned_body["status"] == "unsigned"
    assert unsigned_body["latest"] is None
    assert unsigned_body["current_publication_sha256"]
    assert unsigned_body["signing_key_id"]
    assert unsigned_body["changed_fields"] == []
    assert unsigned_body["versions"] == []

    issued = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert issued.status_code == 200
    issued_envelope = issued.json()["manifest"]
    current = await client.get(f"/api/admin/posts/{post.id}/manifest-status", headers=auth_headers)
    assert current.status_code == 200
    current_body = current.json()
    assert current_body["status"] == "current"
    assert current_body["latest"] == issued_envelope
    assert current_body["current_publication_sha256"] == issued_envelope["manifest"]["publication_sha256"]
    assert current_body["signing_key_id"] == issued_envelope["manifest"]["key_id"]
    assert current_body["changed_fields"] == []
    assert current_body["versions"] == [
        {
            "version": 1,
            "signed_at": issued_envelope["manifest"]["signed_at"],
            "key_id": issued_envelope["manifest"]["key_id"],
            "canonical_sha256": issued_envelope["canonical_sha256"],
            "publication_sha256": issued_envelope["manifest"]["publication_sha256"],
        }
    ]

    rotated_private = _private_key_b64()
    monkeypatch.setattr(settings, "publication_manifest_private_key", rotated_private)
    key_changed = await client.get(f"/api/admin/posts/{post.id}/manifest-status", headers=auth_headers)
    assert key_changed.status_code == 200
    key_changed_body = key_changed.json()
    assert key_changed_body["status"] == "key_changed"
    assert key_changed_body["signing_key_id"] != issued_envelope["manifest"]["key_id"]
    assert key_changed_body["latest"]["manifest"]["version"] == 1
    assert key_changed_body["changed_fields"] == []
    assert [item["version"] for item in key_changed_body["versions"]] == [1]

    second = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert second.status_code == 200
    assert second.json()["manifest"]["manifest"]["version"] == 2
    updated = await client.put(
        f"/api/admin/posts/{post.id}",
        headers=auth_headers,
        json={"content": "# Status changed content"},
    )
    assert updated.status_code == 200, updated.text
    changed = await client.get(f"/api/admin/posts/{post.id}/manifest-status", headers=auth_headers)
    assert changed.status_code == 200
    changed_body = changed.json()
    assert changed_body["status"] == "changed"
    assert changed_body["latest"]["manifest"]["version"] == 2
    assert changed_body["current_publication_sha256"] != changed_body["latest"]["manifest"]["publication_sha256"]
    assert changed_body["changed_fields"] == ["content"]
    assert [item["version"] for item in changed_body["versions"]] == [2, 1]
    assert changed_body["versions"][0]["key_id"] == key_changed_body["signing_key_id"]
    assert changed_body["versions"][1]["key_id"] == issued_envelope["manifest"]["key_id"]
    titled = await client.put(
        f"/api/admin/posts/{post.id}",
        headers=auth_headers,
        json={"title": "Renamed status title", "content": "# Status changed content"},
    )
    assert titled.status_code == 200, titled.text
    retitled = await client.get(f"/api/admin/posts/{post.id}/manifest-status", headers=auth_headers)
    assert retitled.status_code == 200
    assert retitled.json()["changed_fields"] == ["title", "content"]

    unpublished = await client.put(
        f"/api/admin/posts/{post.id}",
        headers=auth_headers,
        json={"published": False},
    )
    assert unpublished.status_code == 200, unpublished.text
    ineligible = await client.get(f"/api/admin/posts/{post.id}/manifest-status", headers=auth_headers)
    assert ineligible.status_code == 200
    assert ineligible.json()["eligible"] is False
    assert ineligible.json()["status"] == "ineligible"
    assert ineligible.json()["current_publication_sha256"] is None
    assert ineligible.json()["changed_fields"] == []
    assert ineligible.json()["latest"]["manifest"]["version"] == 2
    assert [item["version"] for item in ineligible.json()["versions"]] == [2, 1]


@pytest.mark.usefixtures("manifest_enabled")
async def test_idempotent_reissue_update_chain_and_key_rotation(
    client, db_session, auth_headers, admin_user, monkeypatch
):
    post = await _add_manifest_post(db_session, admin_user)
    first = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert first.status_code == 200
    envelope1 = first.json()["manifest"]
    again = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert again.status_code == 200
    assert again.json()["reused"] is True
    assert again.json()["manifest"] == envelope1
    audits = (
        await db_session.execute(
            select(func.count())
            .select_from(models.AuditLog)
            .where(models.AuditLog.action == "publication_manifest.issue")
        )
    ).scalar_one()
    assert audits == 1

    update = await client.put(
        f"/api/admin/posts/{post.id}",
        headers=auth_headers,
        json={"content": "# Updated\n\nSecond version **content**."},
    )
    assert update.status_code == 200, update.text
    second = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert second.status_code == 200
    assert second.json()["reused"] is False
    envelope2 = second.json()["manifest"]
    manifest2 = envelope2["manifest"]
    assert manifest2["version"] == 2
    assert manifest2["previous_manifest_sha256"] == envelope1["canonical_sha256"]
    assert manifest2["publication"]["content_sha256"] != envelope1["manifest"]["publication"]["content_sha256"]
    keyring2 = (await client.get("/api/publication-manifests/keyring")).json()
    key2 = next(item["public_key"] for item in keyring2["keys"] if item["key_id"] == envelope2["signature"]["key_id"])
    _assert_envelope_valid(envelope2, key2)

    listed = await client.get("/api/posts/manifest-post/manifests")
    assert [item["manifest"]["version"] for item in listed.json()["manifests"]] == [2, 1]
    old = await client.get("/api/posts/manifest-post/manifests/1")
    assert old.json() == envelope1

    # Rotating the signing key issues a new chained version even for unchanged content.
    rotated_private = _private_key_b64()
    monkeypatch.setattr(settings, "publication_manifest_private_key", rotated_private)
    third = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert third.status_code == 200
    envelope3 = third.json()["manifest"]
    assert envelope3["manifest"]["version"] == 3
    assert envelope3["manifest"]["previous_manifest_sha256"] == envelope2["canonical_sha256"]
    keyring = (await client.get("/api/publication-manifests/keyring")).json()
    key_map = {item["key_id"]: item["public_key"] for item in keyring["keys"]}
    assert len(key_map) == 2
    for envelope in (envelope1, envelope2, envelope3):
        _assert_envelope_valid(envelope, key_map[envelope["signature"]["key_id"]])

    audit_count = (
        await db_session.execute(
            select(func.count())
            .select_from(models.AuditLog)
            .where(models.AuditLog.action == "publication_manifest.issue")
        )
    ).scalar_one()
    assert audit_count == 3


async def test_disabled_auth_visibility_and_key_errors(
    client, db_session, auth_headers, editor_headers, admin_user, monkeypatch
):
    post = await _add_manifest_post(db_session, admin_user)
    monkeypatch.setattr(settings, "publication_manifest_enabled", False)
    assert (await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)).status_code == 404
    assert (await client.get("/api/publication-manifests/keyring")).status_code == 404
    assert (await client.get("/api/publication-manifests/ledger")).status_code == 404
    assert (await client.get("/api/publication-manifests/ledger/latest")).status_code == 404
    assert (await client.get("/api/publication-manifests/ledger/1")).status_code == 404
    assert (await client.get("/api/publication-manifests/ledger/verify")).status_code == 404
    assert (await client.get("/api/publication-manifests/bundle")).status_code == 404
    assert (await client.get("/api/admin/publication-manifests/ledger", headers=auth_headers)).status_code == 404
    assert (
        await client.post("/api/admin/publication-manifests/ledger/backfill", headers=auth_headers)
    ).status_code == 404
    assert (await client.get(f"/api/admin/posts/{post.id}/manifest-status", headers=auth_headers)).status_code == 404
    assert (await client.get("/api/admin/publication-manifests/coverage", headers=auth_headers)).status_code == 404
    assert (await client.get("/api/posts/manifest-post/manifests")).status_code == 404
    assert (await client.get("/api/posts/manifest-post/manifests/latest")).status_code == 404

    monkeypatch.setattr(settings, "publication_manifest_enabled", True)
    monkeypatch.setattr(settings, "publication_manifest_private_key", None)
    missing_key = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert missing_key.status_code == 503
    assert "not configured" in missing_key.json()["error"]["message"]
    keyring = await client.get("/api/publication-manifests/keyring")
    assert keyring.status_code == 200
    assert keyring.json()["keys"] == []

    monkeypatch.setattr(settings, "publication_manifest_private_key", "not-a-key")
    invalid_key = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert invalid_key.status_code == 503
    assert "invalid" in invalid_key.json()["error"]["message"]

    monkeypatch.setattr(settings, "publication_manifest_private_key", _private_key_b64())
    unauth = await client.post(f"/api/admin/posts/{post.id}/manifests")
    assert unauth.status_code == 401
    assert (await client.post(f"/api/admin/posts/{post.id}/manifests", headers=editor_headers)).status_code == 200

    draft = await _add_manifest_post(db_session, admin_user, slug="manifest-draft", published=False)
    draft_resp = await client.post(f"/api/admin/posts/{draft.id}/manifests", headers=auth_headers)
    assert draft_resp.status_code == 422
    assert "published and visible" in draft_resp.json()["error"]["message"]
    scheduled = await _add_manifest_post(
        db_session,
        admin_user,
        slug="manifest-scheduled",
        publish_at=datetime(2999, 1, 1, 0, 0, 0),
    )
    scheduled_resp = await client.post(f"/api/admin/posts/{scheduled.id}/manifests", headers=auth_headers)
    assert scheduled_resp.status_code == 422
    assert (await client.get("/api/posts/manifest-draft/manifests/latest")).status_code == 404
    assert (await client.post("/api/admin/posts/999999/manifests", headers=auth_headers)).status_code == 404


@pytest.mark.usefixtures("manifest_enabled")
async def test_post_delete_purges_manifests(client, db_session, auth_headers, admin_user):
    post = await _add_manifest_post(db_session, admin_user)
    issued = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert issued.status_code == 200
    deleted = await client.delete(f"/api/admin/posts/{post.id}", headers=auth_headers)
    assert deleted.status_code == 204
    remaining = (
        await db_session.execute(
            select(func.count()).select_from(models.PostManifest).where(models.PostManifest.post_id == post.id)
        )
    ).scalar_one()
    assert remaining == 0
    assert (await client.get("/api/posts/manifest-post/manifests/latest")).status_code == 404
    ledger = await client.get("/api/publication-manifests/ledger")
    assert ledger.status_code == 200
    assert len(ledger.json()["entries"]) == 1
    assert ledger.json()["entries"][0]["entry"]["post"]["slug"] == "manifest-post"
    assert (await client.get("/api/publication-manifests/ledger/latest")).status_code == 200
    verified = await client.get("/api/publication-manifests/ledger/verify")
    assert verified.status_code == 200
    assert verified.json()["valid"] is True
    assert verified.json()["entries"] == 1
    keyring = (await client.get("/api/publication-manifests/keyring")).json()
    assert len(keyring["keys"]) == 1


@pytest.mark.usefixtures("manifest_enabled")
async def test_publication_bundle_hides_manifests_for_unpublished_posts(client, db_session, auth_headers, admin_user):
    visible = await _add_manifest_post(db_session, admin_user, slug="visible-bundle-post")
    hidden = await _add_manifest_post(db_session, admin_user, slug="hidden-bundle-post")
    for post in (visible, hidden):
        issued = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
        assert issued.status_code == 200, issued.text
    unpublish = await client.put(
        f"/api/admin/posts/{hidden.id}",
        headers=auth_headers,
        json={"published": False},
    )
    assert unpublish.status_code == 200, unpublish.text

    bundle_resp = await client.get("/api/publication-manifests/bundle")
    assert bundle_resp.status_code == 200, bundle_resp.text
    bundle = bundle_resp.json()
    assert [item["manifest"]["publication"]["slug"] for item in bundle["manifests"]] == ["visible-bundle-post"]
    # The ledger deliberately retains historical entries for tamper evidence.
    assert [entry["entry"]["post"]["slug"] for entry in bundle["ledger"]["entries"]] == [
        "visible-bundle-post",
        "hidden-bundle-post",
    ]
    assert (await client.get("/api/posts/hidden-bundle-post/manifests/latest")).status_code == 404


@pytest.mark.usefixtures("manifest_enabled")
async def test_local_publication_ledger_chain_endpoints_and_offline_verifier(
    client, db_session, auth_headers, admin_user, monkeypatch, tmp_path: Path
):
    empty = await client.get("/api/publication-manifests/ledger")
    assert empty.status_code == 200
    assert empty.json() == {"schema_version": manifest_service.LEDGER_SCHEMA, "entries": []}
    empty_admin = await client.get("/api/admin/publication-manifests/ledger", headers=auth_headers)
    assert empty_admin.status_code == 200
    assert empty_admin.json() == {
        "schema_version": manifest_service.LEDGER_SCHEMA,
        "entries": [],
        "total": 0,
        "page": 1,
        "limit": 20,
        "total_pages": 0,
        "latest": None,
    }
    assert (await client.get("/api/publication-manifests/ledger/latest")).status_code == 404
    assert (await client.get("/api/publication-manifests/ledger/1")).status_code == 404

    post = await _add_manifest_post(db_session, admin_user)
    first = (await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)).json()["manifest"]
    again = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert again.json()["reused"] is True
    update = await client.put(
        f"/api/admin/posts/{post.id}",
        headers=auth_headers,
        json={"content": "# Updated ledger content"},
    )
    assert update.status_code == 200
    second = (await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)).json()["manifest"]
    monkeypatch.setattr(settings, "publication_manifest_private_key", _private_key_b64())
    third = (await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)).json()["manifest"]

    keyring = (await client.get("/api/publication-manifests/keyring")).json()
    key_map = {item["key_id"]: item["public_key"] for item in keyring["keys"]}
    ledger_resp = await client.get("/api/publication-manifests/ledger")
    assert ledger_resp.status_code == 200, ledger_resp.text
    ledger = ledger_resp.json()
    assert ledger["schema_version"] == manifest_service.LEDGER_SCHEMA
    entries = ledger["entries"]
    assert [entry["entry"]["sequence"] for entry in entries] == [1, 2, 3]

    assert (await client.get("/api/admin/publication-manifests/ledger")).status_code == 401
    page_one = await client.get("/api/admin/publication-manifests/ledger?page=1&limit=2", headers=auth_headers)
    assert page_one.status_code == 200, page_one.text
    page_one_body = page_one.json()
    assert page_one_body["schema_version"] == manifest_service.LEDGER_SCHEMA
    assert page_one_body["total"] == 3
    assert page_one_body["page"] == 1
    assert page_one_body["limit"] == 2
    assert page_one_body["total_pages"] == 2
    assert page_one_body["latest"] == entries[-1]
    assert [entry["entry"]["sequence"] for entry in page_one_body["entries"]] == [1, 2]
    page_two = await client.get("/api/admin/publication-manifests/ledger?page=2&limit=2", headers=auth_headers)
    assert page_two.status_code == 200
    page_two_body = page_two.json()
    assert [entry["entry"]["sequence"] for entry in page_two_body["entries"]] == [3]
    assert page_two_body["total"] == 3
    assert page_two_body["total_pages"] == 2
    assert page_two_body["latest"] == entries[-1]
    default_page = await client.get("/api/admin/publication-manifests/ledger", headers=auth_headers)
    assert default_page.status_code == 200
    assert default_page.json()["limit"] == 20
    assert [entry["entry"]["sequence"] for entry in default_page.json()["entries"]] == [1, 2, 3]
    assert (await client.get("/api/admin/publication-manifests/ledger?page=0", headers=auth_headers)).status_code == 422
    assert (
        await client.get("/api/admin/publication-manifests/ledger?limit=101", headers=auth_headers)
    ).status_code == 422
    assert [entry["entry"]["post"]["manifest_version"] for entry in entries] == [1, 2, 3]
    assert [entry["entry"]["post"]["manifest_sha256"] for entry in entries] == [
        first["canonical_sha256"],
        second["canonical_sha256"],
        third["canonical_sha256"],
    ]
    assert entries[0]["entry"]["previous_entry_hash"] is None
    assert entries[1]["entry"]["previous_entry_hash"] == entries[0]["entry_hash"]
    assert entries[2]["entry"]["previous_entry_hash"] == entries[1]["entry_hash"]
    previous = None
    for entry in entries:
        payload = entry["entry"]
        canonical = manifest_service.canonical_json_bytes(payload)
        assert entry["entry_hash"] == hashlib.sha256(canonical).hexdigest()
        assert payload["schema"] == manifest_service.LEDGER_ENTRY_SCHEMA
        assert payload["canonicalization"] == manifest_service.CANONICALIZATION
        assert payload["event"] == "manifest.issued"
        assert payload["previous_entry_hash"] == previous
        signature = entry["signature"]
        assert signature["key_id"] == payload["key_id"]
        assert manifest_service.verify_signature(canonical, signature["value"], key_map[signature["key_id"]])
        previous = entry["entry_hash"]
    assert len(key_map) == 2

    latest = await client.get("/api/publication-manifests/ledger/latest")
    assert latest.status_code == 200
    assert latest.json() == entries[-1]
    second_entry = await client.get("/api/publication-manifests/ledger/2")
    assert second_entry.status_code == 200
    assert second_entry.json() == entries[1]
    assert (await client.get("/api/publication-manifests/ledger/99")).status_code == 404
    verified_ledger = await client.get("/api/publication-manifests/ledger/verify")
    assert verified_ledger.status_code == 200
    assert verified_ledger.json() == {
        "schema_version": manifest_service.LEDGER_VERIFICATION_SCHEMA,
        "valid": True,
        "entries": 3,
        "head_entry_hash": entries[2]["entry_hash"],
        "errors": [],
    }

    manifest_file = tmp_path / "manifest.json"
    keyring_file = tmp_path / "keyring.json"
    ledger_file = tmp_path / "ledger.json"
    manifest_file.write_text(json.dumps(third), encoding="utf-8")
    keyring_file.write_text(json.dumps(keyring), encoding="utf-8")
    ledger_file.write_text(json.dumps(ledger), encoding="utf-8")
    bundle_resp = await client.get("/api/publication-manifests/bundle")
    assert bundle_resp.status_code == 200, bundle_resp.text
    bundle = bundle_resp.json()
    assert bundle["schema_version"] == manifest_service.BUNDLE_SCHEMA
    assert isinstance(bundle["exported_at"], str) and bundle["exported_at"]
    assert bundle["keyring"] == keyring
    assert bundle["ledger"] == ledger
    assert [item["manifest"]["version"] for item in bundle["manifests"]] == [1, 2, 3]
    assert [item["canonical_sha256"] for item in bundle["manifests"]] == [
        first["canonical_sha256"],
        second["canonical_sha256"],
        third["canonical_sha256"],
    ]
    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(bundle), encoding="utf-8")
    script = Path(__file__).parents[2] / "scripts" / "verify_publication_manifest.py"
    verified_bundle = subprocess.run(
        [sys.executable, str(script), "--bundle", str(bundle_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified_bundle.returncode == 0, verified_bundle.stderr
    bundle_report = json.loads(verified_bundle.stdout)
    assert bundle_report["valid"] is True
    assert {
        "bundle_schema",
        "bundle_keyring",
        "manifest_envelopes",
        "manifest_chains",
        "ledger_chain",
        "ledger_inclusion",
    } <= set(bundle_report["checks"])
    checkpoint_file = tmp_path / "checkpoint.json"
    checkpoint_file.write_text(json.dumps(entries[-1]), encoding="utf-8")
    verified_checkpoint = subprocess.run(
        [
            sys.executable,
            str(script),
            "--bundle",
            str(bundle_file),
            "--checkpoint",
            str(checkpoint_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified_checkpoint.returncode == 0, verified_checkpoint.stderr
    checkpoint_report = json.loads(verified_checkpoint.stdout)
    assert checkpoint_report["valid"] is True
    assert "checkpoint_match" in checkpoint_report["checks"]
    rolled_back_bundle = json.loads(json.dumps(bundle))
    rolled_back_bundle["manifests"] = rolled_back_bundle["manifests"][:2]
    rolled_back_bundle["ledger"]["entries"] = rolled_back_bundle["ledger"]["entries"][:2]
    rolled_back_file = tmp_path / "rolled-back-bundle.json"
    rolled_back_file.write_text(json.dumps(rolled_back_bundle), encoding="utf-8")
    detected_rollback = subprocess.run(
        [
            sys.executable,
            str(script),
            "--bundle",
            str(rolled_back_file),
            "--checkpoint",
            str(checkpoint_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert detected_rollback.returncode == 1
    rollback_report = json.loads(detected_rollback.stdout)
    assert rollback_report["valid"] is False
    assert any("checkpoint sequence 3 is ahead of ledger (2 entries)" in error for error in rollback_report["errors"])
    tampered_bundle = json.loads(json.dumps(bundle))
    tampered_bundle["manifests"][2]["signature"]["value"] = "invalid"
    bundle_file.write_text(json.dumps(tampered_bundle), encoding="utf-8")
    bad_bundle = subprocess.run(
        [sys.executable, str(script), "--bundle", str(bundle_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_bundle.returncode == 1
    assert json.loads(bad_bundle.stdout)["valid"] is False
    verified = subprocess.run(
        [
            sys.executable,
            str(script),
            str(manifest_file),
            "--keyring",
            str(keyring_file),
            "--ledger",
            str(ledger_file),
            "--checkpoint",
            str(checkpoint_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified.returncode == 0, verified.stderr
    report = json.loads(verified.stdout)
    assert report["valid"] is True
    assert {"ledger_chain", "ledger_inclusion", "checkpoint_match"} <= set(report["checks"])

    tampered_ledger = json.loads(json.dumps(ledger))
    tampered_ledger["entries"][1]["entry"]["previous_entry_hash"] = "0" * 64
    ledger_file.write_text(json.dumps(tampered_ledger), encoding="utf-8")
    bad = subprocess.run(
        [
            sys.executable,
            str(script),
            str(manifest_file),
            "--keyring",
            str(keyring_file),
            "--ledger",
            str(ledger_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode == 1
    bad_report = json.loads(bad.stdout)
    assert bad_report["valid"] is False
    assert any("previous_entry_hash" in error for error in bad_report["errors"])

    deleted = await client.delete(f"/api/admin/posts/{post.id}", headers=auth_headers)
    assert deleted.status_code == 204
    after_delete = await client.get("/api/publication-manifests/ledger")
    assert after_delete.status_code == 200
    assert [entry["entry"]["sequence"] for entry in after_delete.json()["entries"]] == [1, 2, 3]
    assert (await client.get("/api/posts/manifest-post/manifests/latest")).status_code == 404
    keyring_after_delete = (await client.get("/api/publication-manifests/keyring")).json()
    assert {item["key_id"] for item in keyring_after_delete["keys"]} == set(key_map)


@pytest.mark.usefixtures("manifest_enabled")
async def test_ledger_backfill_endpoint_and_conflicts(client, db_session, auth_headers, admin_user):
    empty = await client.post("/api/admin/publication-manifests/ledger/backfill", headers=auth_headers)
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"appended": 0, "ledger_size": 0}

    post = await _add_manifest_post(db_session, admin_user)
    first = (await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)).json()["manifest"]
    update = await client.put(
        f"/api/admin/posts/{post.id}",
        headers=auth_headers,
        json={"content": "# Second backfill content"},
    )
    assert update.status_code == 200
    second = (await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)).json()["manifest"]

    await db_session.execute(delete(models.PublicationLedgerEntry))
    await db_session.commit()
    unauth = await client.post("/api/admin/publication-manifests/ledger/backfill")
    assert unauth.status_code == 401

    backfilled = await client.post("/api/admin/publication-manifests/ledger/backfill", headers=auth_headers)
    assert backfilled.status_code == 200, backfilled.text
    assert backfilled.json() == {"appended": 2, "ledger_size": 2}
    ledger = (await client.get("/api/publication-manifests/ledger")).json()
    entries = ledger["entries"]
    assert [item["entry"]["sequence"] for item in entries] == [1, 2]
    assert [item["entry"]["post"]["manifest_version"] for item in entries] == [1, 2]
    assert [item["entry"]["post"]["manifest_sha256"] for item in entries] == [
        first["canonical_sha256"],
        second["canonical_sha256"],
    ]
    assert entries[0]["entry"]["previous_entry_hash"] is None
    assert entries[1]["entry"]["previous_entry_hash"] == entries[0]["entry_hash"]
    keyring = (await client.get("/api/publication-manifests/keyring")).json()
    key_map = {item["key_id"]: item["public_key"] for item in keyring["keys"]}
    for item in entries:
        canonical = manifest_service.canonical_json_bytes(item["entry"])
        assert item["entry_hash"] == hashlib.sha256(canonical).hexdigest()
        signature = item["signature"]
        assert manifest_service.verify_signature(
            canonical,
            signature["value"],
            key_map[signature["key_id"]],
        )

    audits = (
        (
            await db_session.execute(
                select(models.AuditLog).where(models.AuditLog.action == "publication_manifest.ledger_backfill")
            )
        )
        .scalars()
        .all()
    )
    assert len(audits) == 1
    assert json.loads(audits[0].metadata_json) == {"appended": 2, "ledger_size": 2}

    again = await client.post("/api/admin/publication-manifests/ledger/backfill", headers=auth_headers)
    assert again.status_code == 200, again.text
    assert again.json() == {"appended": 0, "ledger_size": 2}
    assert (
        await db_session.execute(
            select(func.count())
            .select_from(models.AuditLog)
            .where(models.AuditLog.action == "publication_manifest.ledger_backfill")
        )
    ).scalar_one() == 1

    await db_session.execute(delete(models.PublicationLedgerEntry).where(models.PublicationLedgerEntry.sequence == 2))
    await db_session.commit()
    conflict = await client.post("/api/admin/publication-manifests/ledger/backfill", headers=auth_headers)
    assert conflict.status_code == 409
    assert "requires an empty ledger" in conflict.json()["error"]["message"]


@pytest.mark.usefixtures("manifest_enabled")
async def test_ledger_verify_reports_signature_and_manifest_tampering(client, db_session, auth_headers, admin_user):
    post = await _add_manifest_post(db_session, admin_user)
    issued = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert issued.status_code == 200, issued.text
    valid = await client.get("/api/publication-manifests/ledger/verify")
    assert valid.status_code == 200
    assert valid.json()["valid"] is True
    assert valid.json()["entries"] == 1

    row = (await db_session.execute(select(models.PublicationLedgerEntry))).scalars().one()
    original_signature = row.signature
    row.signature = ("A" if original_signature[0] != "A" else "B") + original_signature[1:]
    await db_session.commit()
    tampered = await client.get("/api/publication-manifests/ledger/verify")
    assert tampered.status_code == 200
    body = tampered.json()
    assert body["valid"] is False
    assert any(error["code"] == "signature" for error in body["errors"])

    row.signature = original_signature
    await db_session.commit()
    manifest_row = (await db_session.execute(select(models.PostManifest))).scalars().one()
    original_manifest_sha = manifest_row.manifest_sha256
    manifest_row.manifest_sha256 = "0" * 64
    await db_session.commit()
    mismatch = await client.get("/api/publication-manifests/ledger/verify")
    assert mismatch.status_code == 200
    mismatch_body = mismatch.json()
    assert mismatch_body["valid"] is False
    assert any(error["code"] == "manifest_mismatch" for error in mismatch_body["errors"])
    manifest_row.manifest_sha256 = original_manifest_sha
    await db_session.commit()
    restored = await client.get("/api/publication-manifests/ledger/verify")
    assert restored.json()["valid"] is True


@pytest.mark.usefixtures("manifest_enabled")
async def test_ledger_and_bundle_survive_post_slug_rename(client, db_session, auth_headers, admin_user, tmp_path: Path):
    post = await _add_manifest_post(db_session, admin_user, slug="manifest-old-slug")
    first = (await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)).json()["manifest"]
    assert first["manifest"]["publication"]["slug"] == "manifest-old-slug"

    renamed = await client.put(
        f"/api/admin/posts/{post.id}",
        headers=auth_headers,
        json={"slug": "manifest-new-slug", "content": "# Renamed body"},
    )
    assert renamed.status_code == 200, renamed.text
    second = (await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)).json()["manifest"]
    assert second["manifest"]["version"] == 2
    assert second["manifest"]["publication"]["slug"] == "manifest-new-slug"

    verified = await client.get("/api/publication-manifests/ledger/verify")
    assert verified.status_code == 200
    assert verified.json()["valid"] is True

    old_row = (
        (await db_session.execute(select(models.PostManifest).where(models.PostManifest.version == 1))).scalars().one()
    )
    original_sha = old_row.manifest_sha256
    old_row.manifest_sha256 = "0" * 64
    await db_session.commit()
    mismatch = await client.get("/api/publication-manifests/ledger/verify")
    assert mismatch.status_code == 200
    mismatch_body = mismatch.json()
    assert mismatch_body["valid"] is False
    assert [(error["sequence"], error["code"]) for error in mismatch_body["errors"]] == [(1, "manifest_mismatch")]
    old_row.manifest_sha256 = original_sha
    await db_session.commit()

    await db_session.execute(delete(models.PublicationLedgerEntry))
    await db_session.commit()
    backfilled = await client.post("/api/admin/publication-manifests/ledger/backfill", headers=auth_headers)
    assert backfilled.status_code == 200, backfilled.text
    assert backfilled.json() == {"appended": 2, "ledger_size": 2}
    entries = (await client.get("/api/publication-manifests/ledger")).json()["entries"]
    assert [entry["entry"]["post"]["slug"] for entry in entries] == ["manifest-old-slug", "manifest-new-slug"]
    restored = await client.get("/api/publication-manifests/ledger/verify")
    assert restored.status_code == 200
    assert restored.json()["valid"] is True

    bundle = (await client.get("/api/publication-manifests/bundle")).json()
    assert [item["manifest"]["publication"]["slug"] for item in bundle["manifests"]] == [
        "manifest-old-slug",
        "manifest-new-slug",
    ]
    bundle_file = tmp_path / "renamed-bundle.json"
    bundle_file.write_text(json.dumps(bundle), encoding="utf-8")
    script = Path(__file__).parents[2] / "scripts" / "verify_publication_manifest.py"
    verified_bundle = subprocess.run(
        [sys.executable, str(script), "--bundle", str(bundle_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified_bundle.returncode == 0, verified_bundle.stderr
    bundle_report = json.loads(verified_bundle.stdout)
    assert bundle_report["valid"] is True
    assert {"manifest_chains", "ledger_inclusion"} <= set(bundle_report["checks"])


@pytest.mark.usefixtures("manifest_enabled")
def test_canonicalization_and_signature_verification_helpers():
    key = manifest_service.load_signing_key()
    payload = {"b": "中文", "a": [1, 2], "c": None}
    canonical = manifest_service.canonical_json_bytes(payload)
    assert canonical == '{"a":[1,2],"b":"中文","c":null}'.encode()
    signature = manifest_service.b64url_encode(key.private_key.sign(canonical))
    assert manifest_service.verify_signature(canonical, signature, key.public_key) is True
    assert manifest_service.verify_signature(canonical + b"!", signature, key.public_key) is False
    assert manifest_service.verify_signature(canonical, signature, "invalid") is False


@pytest.mark.usefixtures("manifest_enabled")
async def test_offline_verifier_script(client, db_session, auth_headers, admin_user, tmp_path: Path):
    post = await _add_manifest_post(db_session, admin_user)
    envelope = (await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)).json()["manifest"]
    keyring = (await client.get("/api/publication-manifests/keyring")).json()
    manifest_file = tmp_path / "manifest.json"
    keyring_file = tmp_path / "keyring.json"
    markdown_file = tmp_path / "source.md"
    manifest_file.write_text(json.dumps(envelope), encoding="utf-8")
    keyring_file.write_text(json.dumps(keyring), encoding="utf-8")
    markdown_file.write_text(post.content, encoding="utf-8")
    script = Path(__file__).parents[2] / "scripts" / "verify_publication_manifest.py"

    valid = subprocess.run(
        [
            sys.executable,
            str(script),
            str(manifest_file),
            "--keyring",
            str(keyring_file),
            "--markdown",
            str(markdown_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert valid.returncode == 0, valid.stderr
    assert json.loads(valid.stdout)["valid"] is True

    markdown_file.write_text("tampered", encoding="utf-8")
    invalid = subprocess.run(
        [
            sys.executable,
            str(script),
            str(manifest_file),
            "--keyring",
            str(keyring_file),
            "--markdown",
            str(markdown_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert invalid.returncode == 1
    report = json.loads(invalid.stdout)
    assert report["valid"] is False
    assert any("content_sha256" in error for error in report["errors"])
