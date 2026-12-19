"""Walletless publication manifest tests: signing, idempotency, chain, visibility."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from opentimestamps.core.notary import BitcoinBlockHeaderAttestation, PendingAttestation
from opentimestamps.core.op import OpSHA256
from opentimestamps.core.serialize import BytesDeserializationContext
from opentimestamps.core.timestamp import DetachedTimestampFile, Timestamp
from sqlalchemy import delete, func, select

from app import models
from app.config import settings
from app.services import publication_manifest as manifest_service
from app.services import publication_manifest_anchor as anchor_service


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
    script = Path(__file__).parent.parent / "scripts" / "verify_publication_manifest.py"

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


CALENDAR_URL = "https://calendar.example"


def _pending_calendar_timestamp(digest: bytes, uri: str = CALENDAR_URL) -> Timestamp:
    timestamp = Timestamp(digest)
    commitment = timestamp.ops.add(OpSHA256())
    commitment.attestations.add(PendingAttestation(uri))
    return timestamp


@pytest.fixture
def anchor_enabled(manifest_enabled, monkeypatch):
    monkeypatch.setattr(settings, "publication_manifest_anchor_enabled", True)
    monkeypatch.setattr(settings, "publication_manifest_ots_calendars", CALENDAR_URL)
    monkeypatch.setattr(settings, "publication_manifest_ots_timeout_seconds", 5)
    return manifest_enabled


@pytest.mark.usefixtures("anchor_enabled")
async def test_opentimestamps_anchor_stamp_public_refresh_and_verify(
    client, db_session, auth_headers, admin_user, monkeypatch, tmp_path: Path
):
    submit_calls: list[tuple[str, bytes, int]] = []

    def fake_submit(url: str, digest: bytes, timeout: int) -> Timestamp:
        submit_calls.append((url, digest, timeout))
        return _pending_calendar_timestamp(digest, url)

    monkeypatch.setattr(anchor_service, "_submit_digest_to_calendar", fake_submit)

    post = await _add_manifest_post(db_session, admin_user)
    issued = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert issued.status_code == 200, issued.text
    envelope = issued.json()["manifest"]
    canonical_sha = envelope["canonical_sha256"]
    version = envelope["manifest"]["version"]

    missing_public = await client.get(f"/api/posts/manifest-post/manifests/{version}/anchor")
    assert missing_public.status_code == 404
    unauth = await client.post(f"/api/admin/posts/{post.id}/manifests/{version}/anchor")
    assert unauth.status_code == 401

    stamped = await client.post(
        f"/api/admin/posts/{post.id}/manifests/{version}/anchor",
        headers=auth_headers,
    )
    assert stamped.status_code == 200, stamped.text
    stamped_body = stamped.json()
    assert stamped_body["reused"] is False
    anchor = stamped_body["anchor"]
    assert anchor["schema_version"] == anchor_service.ANCHOR_SCHEMA
    assert anchor["provider"] == anchor_service.ANCHOR_PROVIDER
    assert anchor["manifest_sha256"] == canonical_sha
    assert anchor["status"] == "pending"
    assert anchor["block_heights"] == []
    assert anchor["confirmed_at"] is None
    assert anchor["attestations"] == [{"type": "pending", "uri": CALENDAR_URL, "height": None}]
    assert len(anchor["proof_sha256"]) == 64
    assert submit_calls == [(CALENDAR_URL, bytes.fromhex(canonical_sha), 5)]

    raw_proof = manifest_service.b64url_decode(anchor["proof"])
    ctx = BytesDeserializationContext(raw_proof)
    detached = DetachedTimestampFile.deserialize(ctx)
    ctx.assert_eof()
    assert detached.file_digest.hex() == canonical_sha

    public = await client.get(f"/api/posts/manifest-post/manifests/{version}/anchor")
    assert public.status_code == 200, public.text
    assert public.json() == anchor

    reused = await client.post(
        f"/api/admin/posts/{post.id}/manifests/{version}/anchor",
        headers=auth_headers,
    )
    assert reused.status_code == 200, reused.text
    assert reused.json()["reused"] is True
    assert reused.json()["anchor"]["proof"] == anchor["proof"]
    assert len(submit_calls) == 1

    fetch_calls: list[tuple[str, bytes, int]] = []

    def fake_fetch(url: str, commitment: bytes, timeout: int) -> Timestamp:
        fetch_calls.append((url, commitment, timeout))
        unlocked = Timestamp(commitment)
        unlocked.attestations.add(BitcoinBlockHeaderAttestation(900123))
        return unlocked

    monkeypatch.setattr(anchor_service, "_fetch_timestamp_from_calendar", fake_fetch)
    refreshed = await client.post(
        f"/api/admin/posts/{post.id}/manifests/{version}/anchor/refresh",
        headers=auth_headers,
    )
    assert refreshed.status_code == 200, refreshed.text
    refreshed_body = refreshed.json()
    assert refreshed_body["upgraded"] is True
    upgraded = refreshed_body["anchor"]
    assert upgraded["status"] == "bitcoin"
    assert upgraded["block_heights"] == [900123]
    assert upgraded["confirmed_at"] is not None
    assert {"type": "bitcoin", "uri": None, "height": 900123} in upgraded["attestations"]
    assert len(fetch_calls) == 1 and fetch_calls[0][0] == CALENDAR_URL
    assert fetch_calls[0][2] == 5

    fetch_calls.clear()
    refreshed_again = await client.post(
        f"/api/admin/posts/{post.id}/manifests/{version}/anchor/refresh",
        headers=auth_headers,
    )
    assert refreshed_again.status_code == 200
    assert refreshed_again.json()["upgraded"] is False
    assert fetch_calls == []

    audits = list(
        (
            await db_session.execute(
                select(models.AuditLog)
                .where(models.AuditLog.action == "publication_manifest.anchor")
                .order_by(models.AuditLog.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(audits) == 2
    metadata = json.loads(audits[0].metadata_json)
    assert metadata["post_id"] == post.id
    assert metadata["version"] == version
    assert metadata["manifest_sha256"] == canonical_sha
    assert metadata["status"] == "pending"
    assert json.loads(audits[1].metadata_json)["status"] == "bitcoin"

    keyring = (await client.get("/api/publication-manifests/keyring")).json()
    manifest_file = tmp_path / "manifest.json"
    keyring_file = tmp_path / "keyring.json"
    anchor_file = tmp_path / "anchor.json"
    manifest_file.write_text(json.dumps(envelope), encoding="utf-8")
    keyring_file.write_text(json.dumps(keyring), encoding="utf-8")
    anchor_file.write_text(json.dumps(upgraded), encoding="utf-8")
    script = Path(__file__).parent.parent / "scripts" / "verify_publication_manifest.py"
    verified = subprocess.run(
        [
            sys.executable,
            str(script),
            str(manifest_file),
            "--keyring",
            str(keyring_file),
            "--anchor",
            str(anchor_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified.returncode == 0, verified.stderr
    report = json.loads(verified.stdout)
    assert report["valid"] is True
    assert {"ots_proof_sha256", "ots_digest", "ots_attestation", "ots_bitcoin_attestation"} <= set(report["checks"])

    tampered_proof = ("B" if upgraded["proof"][0] != "B" else "C") + upgraded["proof"][1:]
    anchor_file.write_text(
        json.dumps({**upgraded, "proof": tampered_proof}),
        encoding="utf-8",
    )
    tampered = subprocess.run(
        [
            sys.executable,
            str(script),
            str(manifest_file),
            "--keyring",
            str(keyring_file),
            "--anchor",
            str(anchor_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert tampered.returncode == 1
    assert json.loads(tampered.stdout)["valid"] is False

    anchor_file.write_text(json.dumps(upgraded), encoding="utf-8")
    upgraded_ctx = BytesDeserializationContext(manifest_service.b64url_decode(upgraded["proof"]))
    upgraded_detached = DetachedTimestampFile.deserialize(upgraded_ctx)
    upgraded_ctx.assert_eof()
    attested_messages = [
        msg
        for msg, attestation in upgraded_detached.timestamp.all_attestations()
        if isinstance(attestation, BitcoinBlockHeaderAttestation)
    ]
    assert attested_messages
    header_bytes = struct.pack("<i", 2) + b"\x00" * 32 + attested_messages[0] + struct.pack("<III", 1700000000, 0, 0)
    assert len(header_bytes) == 80
    header_file = tmp_path / "header.txt"
    header_file.write_text(header_bytes.hex(), encoding="utf-8")
    verified_header = subprocess.run(
        [
            sys.executable,
            str(script),
            str(manifest_file),
            "--keyring",
            str(keyring_file),
            "--anchor",
            str(anchor_file),
            "--bitcoin-header",
            str(header_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified_header.returncode == 0, verified_header.stderr
    header_report = json.loads(verified_header.stdout)
    assert header_report["valid"] is True
    assert "ots_bitcoin_header" in header_report["checks"]

    header_json_file = tmp_path / "header.json"
    header_json_file.write_text(
        json.dumps({"header": header_bytes.hex(), "height": 900123}),
        encoding="utf-8",
    )
    verified_header_json = subprocess.run(
        [
            sys.executable,
            str(script),
            str(manifest_file),
            "--keyring",
            str(keyring_file),
            "--anchor",
            str(anchor_file),
            "--bitcoin-header",
            str(header_json_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verified_header_json.returncode == 0, verified_header_json.stderr
    assert "ots_bitcoin_header" in json.loads(verified_header_json.stdout)["checks"]

    wrong_height_file = tmp_path / "wrong-height.json"
    wrong_height_file.write_text(
        json.dumps({"header": header_bytes.hex(), "height": 900124}),
        encoding="utf-8",
    )
    wrong_height = subprocess.run(
        [
            sys.executable,
            str(script),
            str(manifest_file),
            "--keyring",
            str(keyring_file),
            "--anchor",
            str(anchor_file),
            "--bitcoin-header",
            str(wrong_height_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert wrong_height.returncode == 1
    assert json.loads(wrong_height.stdout)["valid"] is False

    bad_header_file = tmp_path / "bad-header.txt"
    bad_header_bytes = struct.pack("<i", 2) + b"\x00" * 32 + b"\xff" * 32 + struct.pack("<III", 1700000000, 0, 0)
    bad_header_file.write_text(bad_header_bytes.hex(), encoding="utf-8")
    bad_header = subprocess.run(
        [
            sys.executable,
            str(script),
            str(manifest_file),
            "--keyring",
            str(keyring_file),
            "--anchor",
            str(anchor_file),
            "--bitcoin-header",
            str(bad_header_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_header.returncode == 1
    assert json.loads(bad_header.stdout)["valid"] is False

    snapshot_response = await client.get("/api/admin/backup", headers=auth_headers)
    assert snapshot_response.status_code == 200, snapshot_response.text
    snapshot = snapshot_response.json()
    assert len(snapshot["post_manifest_anchors"]) == 1
    entry = snapshot["post_manifest_anchors"][0]
    assert entry["post"] == "manifest-post"
    assert entry["manifest_version"] == version
    assert entry["provider"] == "opentimestamps"
    assert entry["manifest_sha256"] == canonical_sha
    assert entry["proof"] == upgraded["proof"]
    assert entry["status"] == "bitcoin"
    assert entry["block_heights"] == [900123]
    assert entry["confirmed_at"] is not None

    await db_session.execute(delete(models.PostManifestAnchor))
    await db_session.flush()
    assert (await client.get("/api/posts/manifest-post/manifests/1/anchor")).status_code == 404
    preview = await client.post("/api/admin/backup/preview", json=snapshot, headers=auth_headers)
    assert preview.status_code == 200, preview.text
    assert preview.json()["manifest_anchors_restored"] == 1
    restored = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
    assert restored.status_code == 200, restored.text
    assert restored.json()["manifest_anchors_restored"] == 1
    restored_anchor = await client.get("/api/posts/manifest-post/manifests/1/anchor")
    assert restored_anchor.status_code == 200
    assert restored_anchor.json()["proof"] == upgraded["proof"]
    assert restored_anchor.json()["status"] == "bitcoin"
    assert restored_anchor.json()["block_heights"] == [900123]

    pending_entry = {
        **entry,
        "proof": anchor["proof"],
        "status": "pending",
        "block_heights": [],
        "confirmed_at": None,
        "updated_at": anchor["updated_at"],
    }
    pending_snapshot = {**snapshot, "post_manifest_anchors": [pending_entry]}
    pending_preview = await client.post("/api/admin/backup/preview", json=pending_snapshot, headers=auth_headers)
    pending_restore = await client.post("/api/admin/backup/restore", json=pending_snapshot, headers=auth_headers)
    assert pending_preview.status_code == pending_restore.status_code == 200
    still_upgraded = await client.get("/api/posts/manifest-post/manifests/1/anchor")
    assert still_upgraded.json()["proof"] == upgraded["proof"]
    assert still_upgraded.json()["status"] == "bitcoin"

    bad_proof = ("B" if entry["proof"][0] != "B" else "C") + entry["proof"][1:]
    bad_anchor_snapshot = {
        **snapshot,
        "post_manifest_anchors": [{**entry, "proof": bad_proof}],
    }
    bad_anchor_preview = await client.post("/api/admin/backup/preview", json=bad_anchor_snapshot, headers=auth_headers)
    bad_anchor_restore = await client.post("/api/admin/backup/restore", json=bad_anchor_snapshot, headers=auth_headers)
    assert bad_anchor_preview.status_code == bad_anchor_restore.status_code == 422
    assert bad_anchor_preview.json() == bad_anchor_restore.json()
    assert "post_manifest_anchors[0].proof is invalid" in bad_anchor_preview.json()["error"]["message"]


@pytest.mark.usefixtures("manifest_enabled")
async def test_anchor_disabled_config_errors_visibility_and_refresh_missing(
    client,
    db_session,
    auth_headers,
    admin_user,
    monkeypatch,
):
    post = await _add_manifest_post(db_session, admin_user)
    issued = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert issued.status_code == 200, issued.text
    assert (await client.get("/api/posts/manifest-post/manifests/1/anchor")).status_code == 404
    assert (
        await client.post(f"/api/admin/posts/{post.id}/manifests/1/anchor", headers=auth_headers)
    ).status_code == 404
    assert (
        await client.post(f"/api/admin/posts/{post.id}/manifests/1/anchor/refresh", headers=auth_headers)
    ).status_code == 404

    monkeypatch.setattr(settings, "publication_manifest_anchor_enabled", True)
    invalid_cases = [
        ("http://calendar.example", 5, "HTTPS origin"),
        ("https://calendar.example/path", 5, "HTTPS origin"),
        ("", 5, "No OpenTimestamps calendars"),
        (CALENDAR_URL, 0, "TIMEOUT_SECONDS"),
        (CALENDAR_URL, 31, "TIMEOUT_SECONDS"),
    ]
    for calendars, timeout, message in invalid_cases:
        monkeypatch.setattr(settings, "publication_manifest_ots_calendars", calendars)
        monkeypatch.setattr(settings, "publication_manifest_ots_timeout_seconds", timeout)
        response = await client.post(
            f"/api/admin/posts/{post.id}/manifests/1/anchor",
            headers=auth_headers,
        )
        assert response.status_code == 503, response.text
        assert message in response.json()["error"]["message"]

    monkeypatch.setattr(settings, "publication_manifest_ots_calendars", CALENDAR_URL)
    monkeypatch.setattr(settings, "publication_manifest_ots_timeout_seconds", 5)

    def unavailable(_url: str, _digest: bytes, _timeout: int) -> Timestamp:
        raise RuntimeError("calendar down")

    monkeypatch.setattr(anchor_service, "_submit_digest_to_calendar", unavailable)
    failed = await client.post(
        f"/api/admin/posts/{post.id}/manifests/1/anchor",
        headers=auth_headers,
    )
    assert failed.status_code == 502, failed.text
    assert "calendars unavailable" in failed.json()["error"]["message"]
    assert (await db_session.execute(select(func.count()).select_from(models.PostManifestAnchor))).scalar() == 0

    missing_refresh = await client.post(
        f"/api/admin/posts/{post.id}/manifests/1/anchor/refresh",
        headers=auth_headers,
    )
    assert missing_refresh.status_code == 404
    assert "not anchored" in missing_refresh.json()["error"]["message"]
    assert (
        await client.post(
            "/api/admin/posts/999999/manifests/1/anchor",
            headers=auth_headers,
        )
    ).status_code == 404

    monkeypatch.setattr(
        anchor_service,
        "_submit_digest_to_calendar",
        lambda url, digest, timeout: _pending_calendar_timestamp(digest, url),
    )
    stamped = await client.post(
        f"/api/admin/posts/{post.id}/manifests/1/anchor",
        headers=auth_headers,
    )
    assert stamped.status_code == 200, stamped.text
    post.published = False
    await db_session.commit()
    assert (await client.get("/api/posts/manifest-post/manifests/1/anchor")).status_code == 404


@pytest.mark.usefixtures("anchor_enabled")
async def test_post_delete_purges_manifest_anchors(client, db_session, auth_headers, admin_user, monkeypatch):
    monkeypatch.setattr(
        anchor_service,
        "_submit_digest_to_calendar",
        lambda url, digest, timeout: _pending_calendar_timestamp(digest, url),
    )
    post = await _add_manifest_post(db_session, admin_user)
    issued = await client.post(f"/api/admin/posts/{post.id}/manifests", headers=auth_headers)
    assert issued.status_code == 200, issued.text
    anchored = await client.post(
        f"/api/admin/posts/{post.id}/manifests/1/anchor",
        headers=auth_headers,
    )
    assert anchored.status_code == 200, anchored.text
    assert (
        await db_session.execute(
            select(func.count())
            .select_from(models.PostManifestAnchor)
            .where(models.PostManifestAnchor.post_id == post.id)
        )
    ).scalar() == 1
    deleted = await client.delete(f"/api/admin/posts/{post.id}", headers=auth_headers)
    assert deleted.status_code == 204
    assert (
        await db_session.execute(
            select(func.count())
            .select_from(models.PostManifestAnchor)
            .where(models.PostManifestAnchor.post_id == post.id)
        )
    ).scalar() == 0
    assert (await client.get("/api/posts/manifest-post/manifests/1/anchor")).status_code == 404
