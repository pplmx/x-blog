"""Optional OpenTimestamps anchor sidecar for signed publication manifests.

An anchor submits a manifest's canonical SHA-256 digest to configured
OpenTimestamps calendars and stores the resulting detached ``.ots`` proof.
Proofs start as ``pending`` calendar attestations; an explicit refresh asks the
same allowlisted calendars for upgrades and records Bitcoin block-header
attestations (block heights) once available.

The server never calls arbitrary URLs from a stored proof: only the configured
HTTPS calendar origins are queried. No manifest content or private key leaves
the server; calendars receive only the public manifest digest.
"""

from __future__ import annotations

import binascii
import hashlib
import json
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

from fastapi.concurrency import run_in_threadpool
from opentimestamps.calendar import CommitmentNotFoundError, RemoteCalendar
from opentimestamps.core.notary import BitcoinBlockHeaderAttestation, PendingAttestation
from opentimestamps.core.op import OpSHA256
from opentimestamps.core.serialize import (
    BytesDeserializationContext,
    BytesSerializationContext,
    DeserializationError,
)
from opentimestamps.core.timestamp import DetachedTimestampFile, Timestamp
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.config import settings
from app.repositories._base import is_publicly_visible, utc_now_naive
from app.services import publication_manifest as manifest_service

ANCHOR_SCHEMA = "xblog.publication-manifest-anchor.v1"
ANCHOR_PROVIDER = "opentimestamps"
ANCHOR_USER_AGENT = "x-blog-publication-manifest-anchor/1"
_ANCHOR_STATUSES = frozenset({"pending", "bitcoin"})


def _ensure_enabled() -> None:
    if not settings.publication_manifest_enabled:
        raise manifest_service.PublicationManifestError("Publication manifests are disabled", 404)
    if not settings.publication_manifest_anchor_enabled:
        raise manifest_service.PublicationManifestError("Publication manifest anchoring is disabled", 404)


def _configured_calendars() -> list[str]:
    raw = (settings.publication_manifest_ots_calendars or "").strip()
    if not raw:
        raise manifest_service.PublicationManifestError("No OpenTimestamps calendars configured", 503)
    calendars: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        value = part.strip().rstrip("/")
        if not value:
            continue
        parsed = urlsplit(value)
        try:
            _ = parsed.port
        except ValueError as exc:
            raise manifest_service.PublicationManifestError(
                "PUBLICATION_MANIFEST_OTS_CALENDARS must contain HTTPS origin URLs",
                503,
            ) from exc
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
            or any(char.isspace() for char in value)
        ):
            raise manifest_service.PublicationManifestError(
                "PUBLICATION_MANIFEST_OTS_CALENDARS must contain HTTPS origin URLs",
                503,
            )
        if value not in seen:
            seen.add(value)
            calendars.append(value)
    if not calendars:
        raise manifest_service.PublicationManifestError("No OpenTimestamps calendars configured", 503)
    return calendars


def _configured_timeout() -> int:
    try:
        timeout = int(settings.publication_manifest_ots_timeout_seconds)
    except (TypeError, ValueError) as exc:
        raise manifest_service.PublicationManifestError(
            "PUBLICATION_MANIFEST_OTS_TIMEOUT_SECONDS must be between 1 and 30",
            503,
        ) from exc
    if not 1 <= timeout <= 30:
        raise manifest_service.PublicationManifestError(
            "PUBLICATION_MANIFEST_OTS_TIMEOUT_SECONDS must be between 1 and 30",
            503,
        )
    return timeout


def _serialize_detached(detached: DetachedTimestampFile) -> bytes:
    ctx = BytesSerializationContext()
    detached.serialize(ctx)
    return ctx.getbytes()


def _deserialize_detached(raw: bytes, expected_digest: bytes) -> DetachedTimestampFile:
    try:
        ctx = BytesDeserializationContext(raw)
        detached = DetachedTimestampFile.deserialize(ctx)
        ctx.assert_eof()
    except (DeserializationError, ValueError, TypeError) as exc:
        raise ValueError("Invalid OpenTimestamps proof") from exc
    if not isinstance(detached.file_hash_op, OpSHA256):
        raise ValueError("OpenTimestamps proof must use SHA-256")
    if detached.file_digest != expected_digest:
        raise ValueError("OpenTimestamps proof digest does not match manifest hash")
    return detached


def _walk_timestamps(timestamp: Timestamp) -> Iterator[Timestamp]:
    yield timestamp
    for child in list(timestamp.ops.values()):
        yield from _walk_timestamps(child)


def _describe_attestations(
    detached: DetachedTimestampFile,
) -> tuple[list[dict[str, Any]], str, list[int]]:
    attestations: list[dict[str, Any]] = []
    heights: set[int] = set()
    for _msg, attestation in detached.timestamp.all_attestations():
        if isinstance(attestation, PendingAttestation):
            attestations.append({"type": "pending", "uri": attestation.uri, "height": None})
        elif isinstance(attestation, BitcoinBlockHeaderAttestation):
            height = int(attestation.height)
            heights.add(height)
            attestations.append({"type": "bitcoin", "uri": None, "height": height})
        else:
            attestations.append({"type": "unknown", "uri": None, "height": None})
    attestations.sort(
        key=lambda item: (
            str(item["type"]),
            int(item["height"]) if isinstance(item["height"], int) else -1,
            str(item["uri"] or ""),
        )
    )
    if heights:
        status = "bitcoin"
    elif any(item["type"] == "pending" for item in attestations):
        status = "pending"
    else:
        status = "unknown"
    return attestations, status, sorted(heights)


def _submit_digest_to_calendar(url: str, digest: bytes, timeout: int) -> Timestamp:
    return RemoteCalendar(url, user_agent=ANCHOR_USER_AGENT).submit(digest, timeout=timeout)


def _fetch_timestamp_from_calendar(url: str, commitment: bytes, timeout: int) -> Timestamp:
    return RemoteCalendar(url, user_agent=ANCHOR_USER_AGENT).get_timestamp(commitment, timeout=timeout)


def _stamp_proof(digest_hex: str, calendars: list[str], timeout: int) -> tuple[bytes, str, list[int]]:
    digest = bytes.fromhex(digest_hex)
    root = Timestamp(digest)
    merged = 0
    for url in calendars:
        try:
            calendar_timestamp = _submit_digest_to_calendar(url, digest, timeout)
        except Exception:  # noqa: BLE001 - calendar/urllib errors vary by failure mode
            continue
        if not isinstance(calendar_timestamp, Timestamp) or calendar_timestamp.msg != digest:
            continue
        root.merge(calendar_timestamp)
        merged += 1
    if merged == 0:
        raise manifest_service.PublicationManifestError("OpenTimestamps calendars unavailable", 502)
    detached = DetachedTimestampFile(OpSHA256(), root)
    raw = _serialize_detached(detached)
    _attestations, status, heights = _describe_attestations(detached)
    if status not in _ANCHOR_STATUSES:
        raise manifest_service.PublicationManifestError(
            "OpenTimestamps calendar returned no supported attestation",
            502,
        )
    return raw, status, heights


def _upgrade_proof(
    raw: bytes,
    digest_hex: str,
    calendars: list[str],
    timeout: int,
) -> tuple[bytes, bool, str, list[int]]:
    detached = _deserialize_detached(raw, bytes.fromhex(digest_hex))
    _attestations, current_status, current_heights = _describe_attestations(detached)
    if current_status == "bitcoin":
        return raw, False, current_status, current_heights
    allowed = {url.rstrip("/") for url in calendars}
    attempts = 0
    successes = 0
    for node in list(_walk_timestamps(detached.timestamp)):
        pending_uris = sorted(
            {
                attestation.uri.rstrip("/")
                for attestation in node.attestations
                if isinstance(attestation, PendingAttestation)
            }
        )
        for uri in pending_uris:
            if uri not in allowed:
                continue
            attempts += 1
            try:
                upgraded = _fetch_timestamp_from_calendar(uri, node.msg, timeout)
            except CommitmentNotFoundError:
                successes += 1
                continue
            except Exception:  # noqa: BLE001 - calendar/urllib errors vary by failure mode
                continue
            if not isinstance(upgraded, Timestamp) or upgraded.msg != node.msg:
                continue
            node.merge(upgraded)
            successes += 1
    if attempts > 0 and successes == 0:
        raise manifest_service.PublicationManifestError("OpenTimestamps calendars unavailable", 502)
    upgraded_raw = _serialize_detached(detached)
    _attestations, new_status, new_heights = _describe_attestations(detached)
    if new_status not in _ANCHOR_STATUSES:
        raise manifest_service.PublicationManifestError(
            "OpenTimestamps proof has no supported attestation",
            502,
        )
    return upgraded_raw, upgraded_raw != raw, new_status, new_heights


def validate_anchor_proof(proof: str, manifest_sha256: str) -> tuple[str, list[int], str]:
    """Validate a stored/base64url OTS proof against a manifest digest.

    Returns ``(status, sorted_block_heights, proof_sha256)`` or raises
    ``ValueError`` when the proof bytes, digest, or attestations are invalid.
    """
    try:
        raw = manifest_service.b64url_decode(proof)
        detached = _deserialize_detached(raw, bytes.fromhex(manifest_sha256))
    except (ValueError, TypeError, binascii.Error) as exc:
        raise ValueError("Invalid OpenTimestamps proof") from exc
    _attestations, status, heights = _describe_attestations(detached)
    if status not in _ANCHOR_STATUSES:
        raise ValueError("OpenTimestamps proof has no supported attestation")
    return status, heights, hashlib.sha256(raw).hexdigest()


def _proof_state(
    row: models.PostManifestAnchor,
) -> tuple[bytes, DetachedTimestampFile, list[dict[str, Any]], str, list[int]]:
    try:
        raw = manifest_service.b64url_decode(row.proof)
        detached = _deserialize_detached(raw, bytes.fromhex(row.manifest_sha256))
    except (ValueError, TypeError, binascii.Error) as exc:
        raise manifest_service.PublicationManifestError("Stored OpenTimestamps proof is invalid", 500) from exc
    attestations, status, heights = _describe_attestations(detached)
    return raw, detached, attestations, status, heights


def _anchor_envelope(row: models.PostManifestAnchor) -> dict[str, Any]:
    raw, _detached, attestations, status, heights = _proof_state(row)
    return {
        "schema_version": ANCHOR_SCHEMA,
        "provider": row.provider,
        "manifest_sha256": row.manifest_sha256,
        "status": status if status in _ANCHOR_STATUSES else "unknown",
        "proof": row.proof,
        "proof_sha256": hashlib.sha256(raw).hexdigest(),
        "attestations": attestations,
        "block_heights": heights,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "confirmed_at": row.confirmed_at,
    }


async def _load_manifest(db: AsyncSession, post_id: int, version: int) -> models.PostManifest:
    manifest = (
        (
            await db.execute(
                select(models.PostManifest).where(
                    models.PostManifest.post_id == post_id,
                    models.PostManifest.version == version,
                )
            )
        )
        .scalars()
        .first()
    )
    if manifest is None:
        raise manifest_service.PublicationManifestError("Publication manifest not found", 404)
    return manifest


async def _load_anchor(db: AsyncSession, manifest_id: int) -> models.PostManifestAnchor | None:
    return (
        (
            await db.execute(
                select(models.PostManifestAnchor).where(
                    models.PostManifestAnchor.manifest_id == manifest_id,
                    models.PostManifestAnchor.provider == ANCHOR_PROVIDER,
                )
            )
        )
        .scalars()
        .first()
    )


async def get_public_anchor(db: AsyncSession, slug: str, version: int) -> dict[str, Any]:
    _ensure_enabled()
    post = (await db.execute(select(models.Post).where(models.Post.slug == slug))).scalars().first()
    if post is None or not is_publicly_visible(post):
        raise manifest_service.PublicationManifestError("Post not found", 404)
    manifest = await _load_manifest(db, post.id, version)
    anchor = await _load_anchor(db, manifest.id)
    if anchor is None:
        raise manifest_service.PublicationManifestError("Publication manifest anchor not found", 404)
    return _anchor_envelope(anchor)


async def anchor_manifest(
    db: AsyncSession,
    post_id: int,
    version: int,
) -> tuple[dict[str, Any], bool]:
    _ensure_enabled()
    calendars = _configured_calendars()
    timeout = _configured_timeout()
    manifest = await _load_manifest(db, post_id, version)
    existing = await _load_anchor(db, manifest.id)
    if existing is not None:
        return _anchor_envelope(existing), True
    raw, status, heights = await run_in_threadpool(
        _stamp_proof,
        manifest.manifest_sha256,
        calendars,
        timeout,
    )
    now = utc_now_naive()
    row = models.PostManifestAnchor(
        post_id=manifest.post_id,
        manifest_id=manifest.id,
        manifest_sha256=manifest.manifest_sha256,
        provider=ANCHOR_PROVIDER,
        proof=manifest_service.b64url_encode(raw),
        status=status,
        block_heights_json=json.dumps(heights),
        created_at=now,
        updated_at=now,
        confirmed_at=now if status == "bitcoin" else None,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        existing = await _load_anchor(db, manifest.id)
        if existing is not None:
            return _anchor_envelope(existing), True
        raise manifest_service.PublicationManifestError(
            "Concurrent publication manifest anchor creation; retry",
            409,
        ) from exc
    await db.refresh(row)
    return _anchor_envelope(row), False


async def refresh_manifest_anchor(
    db: AsyncSession,
    post_id: int,
    version: int,
) -> tuple[dict[str, Any], bool]:
    _ensure_enabled()
    calendars = _configured_calendars()
    timeout = _configured_timeout()
    manifest = await _load_manifest(db, post_id, version)
    row = await _load_anchor(db, manifest.id)
    if row is None:
        raise manifest_service.PublicationManifestError("Publication manifest is not anchored", 404)
    raw, _detached, _attestations, status, _heights = _proof_state(row)
    if status == "bitcoin":
        return _anchor_envelope(row), False
    upgraded_raw, changed, status, heights = await run_in_threadpool(
        _upgrade_proof,
        raw,
        manifest.manifest_sha256,
        calendars,
        timeout,
    )
    if changed:
        now = utc_now_naive()
        row.proof = manifest_service.b64url_encode(upgraded_raw)
        row.status = status
        row.block_heights_json = json.dumps(heights)
        row.updated_at = now
        if status == "bitcoin" and row.confirmed_at is None:
            row.confirmed_at = now
        await db.commit()
        await db.refresh(row)
    return _anchor_envelope(row), changed
