"""Walletless signed publication manifests (Ed25519, default-off experiment).

A manifest is a canonical JSON snapshot of a post's public publication state
plus an Ed25519 signature made with the server's configured key. The private
key never leaves the backend; verification uses the public keyring endpoint or
a saved keyring file. Manifests are append-only per post and chain to the
previous manifest hash; identical content signed with the same key is
idempotent.
"""

from __future__ import annotations

import binascii
import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.core.config import settings
from app.core.encoding import b64url_decode, b64url_encode
from app.repositories._base import (
    POST_EAGER_WITH_AUTHOR,
    effective_publish_ts,
    is_publicly_visible,
    public_post_clause,
    utc_now_naive,
)
from app.repositories.posts import get_post_by_slug

MANIFEST_SCHEMA = "xblog.publication-manifest.v1"
ENVELOPE_SCHEMA = "xblog.publication-manifest-envelope.v1"
LEDGER_ENTRY_SCHEMA = "xblog.publication-ledger-entry.v1"
LEDGER_ENTRY_ENVELOPE_SCHEMA = "xblog.publication-ledger-entry-envelope.v1"
LEDGER_SCHEMA = "xblog.publication-ledger.v1"
LEDGER_VERIFICATION_SCHEMA = "xblog.publication-ledger-verification.v1"
BUNDLE_SCHEMA = "xblog.publication-bundle.v1"
MANIFEST_STATUS_SCHEMA = "xblog.publication-manifest-status.v1"
MANIFEST_COVERAGE_SCHEMA = "xblog.publication-manifest-coverage.v1"
KEYRING_SCHEMA = "xblog.publication-keyring.v1"
CANONICALIZATION = "xblog-canonical-json-v1"
ALGORITHM = "Ed25519"
KEY_ID_PREFIX = "ed25519:"


class PublicationManifestError(Exception):
    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass(frozen=True)
class SigningKey:
    private_key: Ed25519PrivateKey
    public_key: str
    key_id: str


def canonical_json_bytes(payload: dict[str, Any]) -> bytes:
    """Deterministic UTF-8 JSON: sorted keys, compact separators, no NaN."""
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _rfc3339_z(value: datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _key_id(public_raw: bytes) -> str:
    return KEY_ID_PREFIX + hashlib.sha256(public_raw).hexdigest()[:16]


def load_signing_key() -> SigningKey:
    raw_b64 = (settings.publication_manifest_private_key or "").strip()
    if not raw_b64:
        raise PublicationManifestError("Publication manifest signing key is not configured", 503)
    try:
        raw = b64url_decode(raw_b64)
        if len(raw) != 32:
            raise ValueError("wrong key length")
        private = Ed25519PrivateKey.from_private_bytes(raw)
    except Exception as exc:  # any decode/key error is a config error
        raise PublicationManifestError("Publication manifest signing key is invalid", 503) from exc
    public_raw = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return SigningKey(
        private_key=private,
        public_key=b64url_encode(public_raw),
        key_id=_key_id(public_raw),
    )


def _ensure_enabled() -> None:
    if not settings.publication_manifest_enabled:
        raise PublicationManifestError("Publication manifests are disabled", 404)


def build_publication(post: models.Post) -> dict[str, Any]:
    """Public, deterministic post fields covered by a manifest."""
    content = post.content or ""
    content_bytes = content.encode("utf-8")
    author = post.author.display_name if post.author and post.author.display_name else None
    return {
        "slug": post.slug,
        "url": f"{settings.site_url.rstrip('/')}/posts/{post.slug}",
        "language": post.language,
        "title": post.title,
        "excerpt": post.excerpt or None,
        "cover_image": post.cover_image or None,
        "author": author,
        "category": post.category.name if post.category else None,
        "series": post.series.slug if post.series else None,
        "series_order": post.series_order if post.series else None,
        "tags": sorted(tag.name for tag in (post.tags or [])),
        "published_at": _rfc3339_z(effective_publish_ts(post)),
        "content_format": "text/markdown; charset=utf-8",
        "content_bytes": len(content_bytes),
        "content_sha256": hashlib.sha256(content_bytes).hexdigest(),
    }


def build_manifest_payload(
    publication: dict[str, Any],
    *,
    version: int,
    previous_manifest_sha256: str | None,
    signed_at: datetime,
    key_id: str,
) -> dict[str, Any]:
    publication_digest = hashlib.sha256(canonical_json_bytes(publication)).hexdigest()
    return {
        "schema": MANIFEST_SCHEMA,
        "canonicalization": CANONICALIZATION,
        "version": version,
        "signed_at": _rfc3339_z(signed_at),
        "previous_manifest_sha256": previous_manifest_sha256,
        "key_id": key_id,
        "site_url": settings.site_url.rstrip("/"),
        "publication": publication,
        "publication_sha256": publication_digest,
    }


def envelope_from_row(row: models.PostManifest) -> dict[str, Any]:
    return {
        "schema_version": ENVELOPE_SCHEMA,
        "manifest": json.loads(row.canonical_json),
        "canonical_sha256": row.manifest_sha256,
        "signature": {
            "algorithm": ALGORITHM,
            "key_id": row.key_id,
            "value": row.signature,
        },
    }


def _manifest_publication_slug(payload: object) -> str | None:
    """Extract the publication slug frozen into a stored manifest payload."""
    if not isinstance(payload, dict):
        return None
    publication = payload.get("publication")
    if not isinstance(publication, dict):
        return None
    slug = publication.get("slug")
    return slug if isinstance(slug, str) and slug else None


def build_ledger_entry_payload(
    *,
    sequence: int,
    recorded_at: datetime,
    post_slug: str,
    manifest_version: int,
    manifest_sha256: str,
    previous_entry_hash: str | None,
    key_id: str,
) -> dict[str, Any]:
    return {
        "schema": LEDGER_ENTRY_SCHEMA,
        "canonicalization": CANONICALIZATION,
        "sequence": sequence,
        "recorded_at": _rfc3339_z(recorded_at),
        "event": "manifest.issued",
        "post": {
            "slug": post_slug,
            "manifest_version": manifest_version,
            "manifest_sha256": manifest_sha256,
        },
        "previous_entry_hash": previous_entry_hash,
        "key_id": key_id,
    }


def ledger_envelope_from_row(row: models.PublicationLedgerEntry) -> dict[str, Any]:
    return {
        "schema_version": LEDGER_ENTRY_ENVELOPE_SCHEMA,
        "entry": json.loads(row.canonical_json),
        "entry_hash": row.entry_hash,
        "signature": {
            "algorithm": ALGORITHM,
            "key_id": row.key_id,
            "value": row.signature,
        },
    }


def verify_signature(canonical_json: bytes, signature_b64: str, public_key_b64: str) -> bool:
    try:
        public_raw = b64url_decode(public_key_b64)
        key = Ed25519PublicKey.from_public_bytes(public_raw)
        key.verify(b64url_decode(signature_b64), canonical_json)
        return True
    except InvalidSignature, ValueError, TypeError:
        return False


async def issue_manifest(db: AsyncSession, post_id: int) -> tuple[dict[str, Any], bool]:
    _ensure_enabled()
    key = load_signing_key()
    post = (
        (await db.execute(select(models.Post).options(*POST_EAGER_WITH_AUTHOR).where(models.Post.id == post_id)))
        .unique()
        .scalar_one_or_none()
    )
    if not post:
        raise PublicationManifestError("Post not found", 404)
    if not is_publicly_visible(post):
        raise PublicationManifestError("Post must be published and visible to sign a publication manifest", 422)

    publication = build_publication(post)
    publication_digest = hashlib.sha256(canonical_json_bytes(publication)).hexdigest()
    latest = (
        (
            await db.execute(
                select(models.PostManifest)
                .where(models.PostManifest.post_id == post.id)
                .order_by(models.PostManifest.version.desc(), models.PostManifest.id.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if latest is not None and latest.publication_sha256 == publication_digest and latest.key_id == key.key_id:
        return envelope_from_row(latest), True

    signed_at = utc_now_naive()
    payload = build_manifest_payload(
        publication,
        version=(latest.version + 1) if latest is not None else 1,
        previous_manifest_sha256=latest.manifest_sha256 if latest is not None else None,
        signed_at=signed_at,
        key_id=key.key_id,
    )
    canonical = canonical_json_bytes(payload)
    manifest_sha256 = hashlib.sha256(canonical).hexdigest()
    signature = b64url_encode(key.private_key.sign(canonical))
    row = models.PostManifest(
        post_id=post.id,
        version=int(payload["version"]),
        publication_sha256=publication_digest,
        manifest_sha256=manifest_sha256,
        canonical_json=canonical.decode("utf-8"),
        signature=signature,
        key_id=key.key_id,
        public_key=key.public_key,
        signed_at=signed_at,
    )
    try:
        db.add(row)
        await _append_ledger_entry(
            db,
            post_slug=post.slug,
            manifest_version=int(payload["version"]),
            manifest_sha256=manifest_sha256,
            key=key,
            recorded_at=signed_at,
        )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise PublicationManifestError("Concurrent publication manifest issuance; retry", 409) from exc
    await db.refresh(row)
    return envelope_from_row(row), False


async def get_manifest_status(db: AsyncSession, post_id: int) -> dict[str, Any]:
    _ensure_enabled()
    post = (
        (await db.execute(select(models.Post).options(*POST_EAGER_WITH_AUTHOR).where(models.Post.id == post_id)))
        .unique()
        .scalar_one_or_none()
    )
    if not post:
        raise PublicationManifestError("Post not found", 404)
    manifest_rows = (
        (
            await db.execute(
                select(models.PostManifest)
                .where(models.PostManifest.post_id == post.id)
                .order_by(models.PostManifest.version.desc(), models.PostManifest.id.desc())
            )
        )
        .scalars()
        .all()
    )
    latest = manifest_rows[0] if manifest_rows else None
    try:
        signing_key_id: str | None = load_signing_key().key_id
    except PublicationManifestError:
        signing_key_id = None
    eligible = is_publicly_visible(post)
    current_publication_sha256: str | None = None
    publication: dict[str, Any] | None = None
    if eligible:
        publication = build_publication(post)
        current_publication_sha256 = hashlib.sha256(canonical_json_bytes(publication)).hexdigest()
    changed_fields: list[str] = []
    if not eligible:
        status = "ineligible"
    elif latest is None:
        status = "unsigned"
    elif current_publication_sha256 != latest.publication_sha256:
        status = "changed"
        latest_payload = json.loads(latest.canonical_json)
        latest_publication = latest_payload.get("publication")
        if isinstance(latest_publication, dict) and publication is not None:
            for field in (
                "title",
                "excerpt",
                "cover_image",
                "language",
                "author",
                "category",
                "series",
                "series_order",
                "tags",
                "published_at",
                "url",
            ):
                if publication.get(field) != latest_publication.get(field):
                    changed_fields.append(field)
            if publication.get("slug") != latest_publication.get("slug"):
                changed_fields.append("slug")
            if publication.get("content_sha256") != latest_publication.get("content_sha256") or publication.get(
                "content_bytes"
            ) != latest_publication.get("content_bytes"):
                changed_fields.append("content")
    elif signing_key_id is not None and signing_key_id != latest.key_id:
        status = "key_changed"
    else:
        status = "current"
    return {
        "schema_version": MANIFEST_STATUS_SCHEMA,
        "eligible": eligible,
        "status": status,
        "current_publication_sha256": current_publication_sha256,
        "signing_key_id": signing_key_id,
        "changed_fields": changed_fields,
        "latest": envelope_from_row(latest) if latest is not None else None,
        "versions": [
            {
                "version": row.version,
                "signed_at": _rfc3339_z(row.signed_at),
                "key_id": row.key_id,
                "canonical_sha256": row.manifest_sha256,
                "publication_sha256": row.publication_sha256,
            }
            for row in manifest_rows
        ],
    }


async def get_manifest_coverage(db: AsyncSession) -> dict[str, Any]:
    _ensure_enabled()
    posts = (
        (
            await db.execute(
                select(models.Post)
                .options(*POST_EAGER_WITH_AUTHOR)
                .where(models.Post.published.is_(True))
                .order_by(models.Post.id.asc())
            )
        )
        .unique()
        .scalars()
        .all()
    )
    visible_posts = [post for post in posts if is_publicly_visible(post)]
    latest_by_post: dict[int, models.PostManifest] = {}
    if visible_posts:
        rows = (
            (
                await db.execute(
                    select(models.PostManifest)
                    .where(models.PostManifest.post_id.in_([post.id for post in visible_posts]))
                    .order_by(
                        models.PostManifest.post_id.asc(),
                        models.PostManifest.version.desc(),
                        models.PostManifest.id.desc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            latest_by_post.setdefault(row.post_id, row)
    try:
        signing_key_id: str | None = load_signing_key().key_id
    except PublicationManifestError:
        signing_key_id = None
    counts = {"unsigned": 0, "current": 0, "changed": 0, "key_changed": 0}
    attention: list[dict[str, Any]] = []
    for post in visible_posts:
        publication = build_publication(post)
        publication_sha256 = hashlib.sha256(canonical_json_bytes(publication)).hexdigest()
        latest = latest_by_post.get(post.id)
        if latest is None:
            status = "unsigned"
        elif publication_sha256 != latest.publication_sha256:
            status = "changed"
        elif signing_key_id is not None and signing_key_id != latest.key_id:
            status = "key_changed"
        else:
            status = "current"
        counts[status] += 1
        if status != "current":
            attention.append(
                {
                    "post_id": post.id,
                    "slug": post.slug,
                    "title": post.title,
                    "status": status,
                    "latest_version": latest.version if latest is not None else None,
                }
            )
    return {
        "schema_version": MANIFEST_COVERAGE_SCHEMA,
        "total_published": len(visible_posts),
        "counts": counts,
        "signing_key_id": signing_key_id,
        "attention": attention,
    }


async def _append_ledger_entry(
    db: AsyncSession,
    *,
    post_slug: str,
    manifest_version: int,
    manifest_sha256: str,
    key: SigningKey,
    recorded_at: datetime,
) -> models.PublicationLedgerEntry:
    latest = (
        (
            await db.execute(
                select(models.PublicationLedgerEntry).order_by(models.PublicationLedgerEntry.sequence.desc()).limit(1)
            )
        )
        .scalars()
        .first()
    )
    sequence = latest.sequence + 1 if latest is not None else 1
    previous_hash = latest.entry_hash if latest is not None else None
    entry_payload = build_ledger_entry_payload(
        sequence=sequence,
        recorded_at=recorded_at,
        post_slug=post_slug,
        manifest_version=manifest_version,
        manifest_sha256=manifest_sha256,
        previous_entry_hash=previous_hash,
        key_id=key.key_id,
    )
    canonical = canonical_json_bytes(entry_payload)
    entry_hash = hashlib.sha256(canonical).hexdigest()
    row = models.PublicationLedgerEntry(
        sequence=sequence,
        entry_hash=entry_hash,
        canonical_json=canonical.decode("utf-8"),
        signature=b64url_encode(key.private_key.sign(canonical)),
        key_id=key.key_id,
        public_key=key.public_key,
        recorded_at=recorded_at,
    )
    db.add(row)
    return row


async def list_ledger_entries(db: AsyncSession) -> list[dict[str, Any]]:
    _ensure_enabled()
    rows = (
        (await db.execute(select(models.PublicationLedgerEntry).order_by(models.PublicationLedgerEntry.sequence.asc())))
        .scalars()
        .all()
    )
    return [ledger_envelope_from_row(row) for row in rows]


async def list_ledger_entries_page(
    db: AsyncSession,
    *,
    page: int,
    limit: int,
) -> tuple[list[dict[str, Any]], int, dict[str, Any] | None]:
    """Return one oldest-first ledger page with total count and latest entry."""
    _ensure_enabled()
    total = int((await db.execute(select(func.count()).select_from(models.PublicationLedgerEntry))).scalar() or 0)
    rows = (
        (
            await db.execute(
                select(models.PublicationLedgerEntry)
                .order_by(models.PublicationLedgerEntry.sequence.asc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    latest = (
        (
            await db.execute(
                select(models.PublicationLedgerEntry).order_by(models.PublicationLedgerEntry.sequence.desc()).limit(1)
            )
        )
        .scalars()
        .first()
    )
    return (
        [ledger_envelope_from_row(row) for row in rows],
        total,
        ledger_envelope_from_row(latest) if latest is not None else None,
    )


async def get_latest_ledger_entry(db: AsyncSession) -> dict[str, Any]:
    _ensure_enabled()
    row = (
        (
            await db.execute(
                select(models.PublicationLedgerEntry).order_by(models.PublicationLedgerEntry.sequence.desc()).limit(1)
            )
        )
        .scalars()
        .first()
    )
    if row is None:
        raise PublicationManifestError("Publication ledger is empty", 404)
    return ledger_envelope_from_row(row)


async def backfill_ledger(db: AsyncSession) -> tuple[int, int]:
    """Append existing manifests to an empty ledger in signed-at order.

    Returns ``(appended_count, ledger_size)``. If the ledger is already
    non-empty, entries are not rewritten or reordered: the call is a no-op
    when every existing manifest is already represented, and rejects with 409
    when unlogged manifests remain.
    """
    _ensure_enabled()
    key = load_signing_key()
    existing_rows = list((await db.execute(select(models.PublicationLedgerEntry))).scalars())
    manifest_rows = list((await db.execute(select(models.PostManifest))).scalars())
    manifests: list[tuple[str, models.PostManifest]] = []
    for manifest in manifest_rows:
        try:
            payload = json.loads(manifest.canonical_json)
        except json.JSONDecodeError as exc:
            raise PublicationManifestError("Stored publication manifest is invalid", 500) from exc
        post_slug = _manifest_publication_slug(payload)
        if post_slug is None:
            raise PublicationManifestError("Stored publication manifest is invalid", 500)
        manifests.append((post_slug, manifest))
    # Historical manifests keep the slug they were issued under even after a
    # post rename, so ordering/entries use the frozen publication slug rather
    # than Post.slug (which also prevents collisions when an old slug is reused).
    manifests.sort(key=lambda item: (item[1].signed_at, item[0], item[1].version, item[1].id))
    if existing_rows:
        logged_hashes: set[str] = set()
        for row in existing_rows:
            try:
                payload = json.loads(row.canonical_json)
            except json.JSONDecodeError:
                continue
            post = payload.get("post") if isinstance(payload, dict) else None
            if isinstance(post, dict) and isinstance(post.get("manifest_sha256"), str):
                logged_hashes.add(post["manifest_sha256"])
        if any(manifest.manifest_sha256 not in logged_hashes for _slug, manifest in manifests):
            raise PublicationManifestError("Publication ledger backfill requires an empty ledger", 409)
        return 0, len(existing_rows)
    if not manifests:
        return 0, 0
    previous_hash: str | None = None
    for sequence, (post_slug, manifest) in enumerate(manifests, start=1):
        payload = build_ledger_entry_payload(
            sequence=sequence,
            recorded_at=manifest.signed_at,
            post_slug=post_slug,
            manifest_version=manifest.version,
            manifest_sha256=manifest.manifest_sha256,
            previous_entry_hash=previous_hash,
            key_id=key.key_id,
        )
        canonical = canonical_json_bytes(payload)
        entry_hash = hashlib.sha256(canonical).hexdigest()
        db.add(
            models.PublicationLedgerEntry(
                sequence=sequence,
                entry_hash=entry_hash,
                canonical_json=canonical.decode("utf-8"),
                signature=b64url_encode(key.private_key.sign(canonical)),
                key_id=key.key_id,
                public_key=key.public_key,
                recorded_at=manifest.signed_at,
            )
        )
        previous_hash = entry_hash
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise PublicationManifestError("Concurrent publication manifest ledger update; retry", 409) from exc
    return len(manifests), len(manifests)


async def get_ledger_entry(db: AsyncSession, sequence: int) -> dict[str, Any]:
    _ensure_enabled()
    row = (
        (
            await db.execute(
                select(models.PublicationLedgerEntry).where(models.PublicationLedgerEntry.sequence == sequence)
            )
        )
        .scalars()
        .first()
    )
    if row is None:
        raise PublicationManifestError("Publication ledger entry not found", 404)
    return ledger_envelope_from_row(row)


async def get_publication_bundle(db: AsyncSession) -> dict[str, Any]:
    """Self-contained public proof bundle: keyring, ledger, and public manifests.

    Ledger entries are retained historically (including posts later unpublished
    or deleted), but manifest envelopes cover only posts that are publicly
    visible right now — matching the per-post public manifest guards.
    """
    _ensure_enabled()
    keyring = await get_keyring(db)
    ledger_entries = await list_ledger_entries(db)
    rows = list(
        (
            await db.execute(
                select(models.PostManifest)
                .join(models.Post, models.Post.id == models.PostManifest.post_id)
                .where(public_post_clause(utc_now_naive()))
                .order_by(models.Post.slug, models.PostManifest.version)
            )
        )
        .scalars()
        .all()
    )
    return {
        "schema_version": BUNDLE_SCHEMA,
        "exported_at": utc_now_naive().isoformat(),
        "keyring": keyring,
        "ledger": {"schema_version": LEDGER_SCHEMA, "entries": ledger_entries},
        "manifests": [envelope_from_row(row) for row in rows],
    }


async def verify_ledger(db: AsyncSession) -> dict[str, Any]:
    """Verify the local ledger chain, signatures, and current manifest links."""
    _ensure_enabled()
    rows = list(
        (await db.execute(select(models.PublicationLedgerEntry).order_by(models.PublicationLedgerEntry.sequence.asc())))
        .scalars()
        .all()
    )
    # Index stored manifests by the slug frozen into each manifest, not the
    # post's current slug: a rename leaves old versions attached to the post
    # while their ledger entries still name the historical slug, and reusing an
    # old slug for a different post can make the same (slug, version) key map
    # to multiple historical manifests.
    manifest_hashes: dict[tuple[str, int], set[str]] = {}
    manifest_rows = (
        await db.execute(
            select(
                models.PostManifest.version,
                models.PostManifest.manifest_sha256,
                models.PostManifest.canonical_json,
            )
        )
    ).all()
    for version, manifest_sha256, canonical_json in manifest_rows:
        try:
            payload = json.loads(canonical_json)
        except json.JSONDecodeError:
            continue
        slug = _manifest_publication_slug(payload)
        if slug is not None:
            manifest_hashes.setdefault((slug, version), set()).add(manifest_sha256)
    errors: list[dict[str, Any]] = []
    previous_hash: str | None = None

    def add_error(sequence: int, code: str, message: str) -> None:
        errors.append({"sequence": sequence, "code": code, "message": message})

    for index, row in enumerate(rows):
        sequence = row.sequence
        if sequence != index + 1:
            add_error(sequence, "sequence", f"expected sequence {index + 1}")
        payload: dict[str, Any] | None = None
        canonical: bytes | None = None
        try:
            parsed = json.loads(row.canonical_json)
        except json.JSONDecodeError:
            add_error(sequence, "canonical_json", "canonical_json is not valid JSON")
        else:
            if not isinstance(parsed, dict):
                add_error(sequence, "canonical_json", "canonical_json must be a JSON object")
            else:
                payload = parsed
                canonical = canonical_json_bytes(parsed)
                if canonical != row.canonical_json.encode("utf-8"):
                    add_error(sequence, "canonical_json", "canonical_json is not canonical JSON")
                if hashlib.sha256(canonical).hexdigest() != row.entry_hash:
                    add_error(sequence, "entry_hash", "entry_hash does not match canonical_json")
        if payload is not None and canonical is not None:
            if payload.get("schema") != LEDGER_ENTRY_SCHEMA:
                add_error(sequence, "schema", "unsupported ledger entry schema")
            if payload.get("canonicalization") != CANONICALIZATION:
                add_error(sequence, "canonicalization", "unsupported canonicalization")
            if payload.get("event") != "manifest.issued":
                add_error(sequence, "event", "unsupported ledger event")
            if payload.get("sequence") != sequence:
                add_error(sequence, "sequence_mismatch", "payload sequence does not match row sequence")
            if payload.get("key_id") != row.key_id:
                add_error(sequence, "key_id", "payload key_id does not match row key_id")
            recorded_raw = payload.get("recorded_at")
            if not isinstance(recorded_raw, str):
                add_error(sequence, "recorded_at", "recorded_at must be an ISO 8601 string")
            else:
                try:
                    recorded_payload = datetime.fromisoformat(recorded_raw)
                except ValueError:
                    add_error(sequence, "recorded_at", "recorded_at is not a valid ISO 8601 datetime")
                else:
                    if recorded_payload.tzinfo is not None:
                        recorded_payload = recorded_payload.astimezone(UTC).replace(tzinfo=None)
                    if recorded_payload.replace(microsecond=0) != row.recorded_at.replace(microsecond=0):
                        add_error(sequence, "recorded_at", "recorded_at does not match row recorded_at")
            expected_previous = None if index == 0 else previous_hash
            if payload.get("previous_entry_hash") != expected_previous:
                add_error(sequence, "chain", "previous_entry_hash does not match prior entry")
            posted = payload.get("post")
            if not isinstance(posted, dict):
                add_error(sequence, "post", "post must be an object")
            else:
                post_slug = posted.get("slug")
                post_version = posted.get("manifest_version")
                post_sha = posted.get("manifest_sha256")
                post_valid = True
                if not isinstance(post_slug, str) or not post_slug or len(post_slug) > 200:
                    add_error(sequence, "post", "post.slug is invalid")
                    post_valid = False
                if isinstance(post_version, bool) or not isinstance(post_version, int) or post_version < 1:
                    add_error(sequence, "post", "post.manifest_version is invalid")
                    post_valid = False
                if (
                    not isinstance(post_sha, str)
                    or len(post_sha) != 64
                    or any(ch not in "0123456789abcdef" for ch in post_sha)
                ):
                    add_error(sequence, "post", "post.manifest_sha256 is invalid")
                    post_valid = False
                if post_valid:
                    existing_hashes = manifest_hashes.get((post_slug, post_version))
                    if existing_hashes is not None and post_sha not in existing_hashes:
                        add_error(sequence, "manifest_mismatch", "manifest hash does not match stored manifest")
            try:
                public_raw = b64url_decode(row.public_key)
            except ValueError, TypeError, binascii.Error:
                public_raw = b""
            if len(public_raw) != 32 or _key_id(public_raw) != row.key_id:
                add_error(sequence, "public_key", "public_key does not match key_id")
            if not verify_signature(canonical, row.signature, row.public_key):
                add_error(sequence, "signature", "Ed25519 signature verification failed")
        previous_hash = row.entry_hash
    return {
        "schema_version": LEDGER_VERIFICATION_SCHEMA,
        "valid": not errors,
        "entries": len(rows),
        "head_entry_hash": rows[-1].entry_hash if rows else None,
        "errors": errors,
    }


async def _require_public_post(db: AsyncSession, slug: str) -> models.Post:
    post = await get_post_by_slug(db, slug)
    if not post or not is_publicly_visible(post):
        raise PublicationManifestError("Post not found", 404)
    return post


async def list_public_manifests(db: AsyncSession, slug: str) -> tuple[str, list[dict[str, Any]]]:
    _ensure_enabled()
    post = await _require_public_post(db, slug)
    rows = (
        (
            await db.execute(
                select(models.PostManifest)
                .where(models.PostManifest.post_id == post.id)
                .order_by(models.PostManifest.version.desc(), models.PostManifest.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return post.slug, [envelope_from_row(row) for row in rows]


async def get_public_manifest(db: AsyncSession, slug: str, version: int | None) -> dict[str, Any]:
    _ensure_enabled()
    post = await _require_public_post(db, slug)
    stmt = select(models.PostManifest).where(models.PostManifest.post_id == post.id)
    if version is None:
        stmt = stmt.order_by(models.PostManifest.version.desc(), models.PostManifest.id.desc()).limit(1)
    else:
        stmt = stmt.where(models.PostManifest.version == version)
    row = (await db.execute(stmt)).scalars().first()
    if row is None:
        raise PublicationManifestError("Publication manifest not found", 404)
    return envelope_from_row(row)


async def get_keyring(db: AsyncSession) -> dict[str, Any]:
    _ensure_enabled()
    rows = (await db.execute(select(models.PostManifest.key_id, models.PostManifest.public_key).distinct())).all()
    keys = dict(rows)
    ledger_rows = (
        await db.execute(
            select(models.PublicationLedgerEntry.key_id, models.PublicationLedgerEntry.public_key).distinct()
        )
    ).all()
    keys.update(dict(ledger_rows))
    try:
        current = load_signing_key()
    except PublicationManifestError:
        pass
    else:
        keys[current.key_id] = current.public_key
    return {
        "schema_version": KEYRING_SCHEMA,
        "keys": [
            {"key_id": key_id, "algorithm": ALGORITHM, "public_key": public_key}
            for key_id, public_key in sorted(keys.items())
        ],
    }
