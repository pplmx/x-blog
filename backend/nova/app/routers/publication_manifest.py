"""Public and admin routes for walletless signed publication manifests."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.auth import get_current_admin
from app.database import get_db
from app.limiter import RATE_LIMIT_READ, RATE_LIMIT_WRITE, limiter
from app.schemas import IdInt
from app.services import audit as audit_service
from app.services import publication_manifest as manifest_service
from app.services import publication_manifest_anchor as anchor_service

router = APIRouter(prefix="/api", tags=["publication-manifests"])


class PublicationManifestSignature(BaseModel):
    algorithm: Literal["Ed25519"] = "Ed25519"
    key_id: str
    value: str


class PublicationManifestEnvelope(BaseModel):
    schema_version: str = manifest_service.ENVELOPE_SCHEMA
    manifest: dict[str, Any]
    canonical_sha256: str
    signature: PublicationManifestSignature


class PublicationManifestIssueResponse(BaseModel):
    manifest: PublicationManifestEnvelope
    reused: bool


class PublicationManifestListResponse(BaseModel):
    post_slug: str
    manifests: list[PublicationManifestEnvelope]


class PublicationKey(BaseModel):
    key_id: str
    algorithm: Literal["Ed25519"] = "Ed25519"
    public_key: str


class PublicationKeyringResponse(BaseModel):
    schema_version: str = manifest_service.KEYRING_SCHEMA
    keys: list[PublicationKey]


class PublicationManifestAnchorAttestation(BaseModel):
    type: Literal["pending", "bitcoin", "unknown"]
    uri: str | None = None
    height: int | None = None


class PublicationManifestAnchorEnvelope(BaseModel):
    schema_version: str = anchor_service.ANCHOR_SCHEMA
    provider: Literal["opentimestamps"] = anchor_service.ANCHOR_PROVIDER
    manifest_sha256: str
    status: Literal["pending", "bitcoin", "unknown"]
    proof: str
    proof_sha256: str
    attestations: list[PublicationManifestAnchorAttestation]
    block_heights: list[int]
    created_at: datetime
    updated_at: datetime
    confirmed_at: datetime | None = None


class PublicationManifestAnchorResponse(BaseModel):
    anchor: PublicationManifestAnchorEnvelope
    reused: bool = False
    upgraded: bool = False


def _http_error(exc: manifest_service.PublicationManifestError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


async def _record_anchor_audit(
    db: AsyncSession,
    current_user: auth.User,
    post_id: int,
    version: int,
    anchor: dict[str, Any],
) -> None:
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PUBLICATION_MANIFEST_ANCHOR,
        f"post #{post_id} manifest v{version}",
        {
            "post_id": post_id,
            "version": version,
            "manifest_sha256": anchor.get("manifest_sha256"),
            "provider": anchor.get("provider"),
            "status": anchor.get("status"),
            "block_heights": anchor.get("block_heights"),
        },
    )


@router.get("/publication-manifests/keyring", response_model=PublicationKeyringResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_publication_manifest_keyring(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Return the current and historical Ed25519 public keys for verification."""
    try:
        return await manifest_service.get_keyring(db)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc


@router.get("/posts/{slug}/manifests", response_model=PublicationManifestListResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def list_publication_manifests(
    request: Request,  # noqa: ARG001
    slug: str,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List signed publication manifests for a public post, newest first."""
    try:
        post_slug, manifests = await manifest_service.list_public_manifests(db, slug)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc
    return {"post_slug": post_slug, "manifests": manifests}


@router.get("/posts/{slug}/manifests/latest", response_model=PublicationManifestEnvelope)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_latest_publication_manifest(
    request: Request,  # noqa: ARG001
    slug: str,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get the latest signed publication manifest for a public post."""
    try:
        return await manifest_service.get_public_manifest(db, slug, None)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc


@router.get("/posts/{slug}/manifests/{version}/anchor", response_model=PublicationManifestAnchorEnvelope)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_publication_manifest_anchor(
    request: Request,  # noqa: ARG001
    slug: str,
    version: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get the optional OpenTimestamps anchor proof for a public manifest."""
    try:
        return await anchor_service.get_public_anchor(db, slug, version)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc


@router.get("/posts/{slug}/manifests/{version}", response_model=PublicationManifestEnvelope)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_publication_manifest_version(
    request: Request,  # noqa: ARG001
    slug: str,
    version: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get one signed publication manifest version for a public post."""
    try:
        return await manifest_service.get_public_manifest(db, slug, version)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc


@router.post("/admin/posts/{post_id}/manifests", response_model=PublicationManifestIssueResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_issue_publication_manifest(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Sign and store a new manifest for the current published post state."""
    try:
        envelope, reused = await manifest_service.issue_manifest(db, post_id)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc
    if not reused:
        manifest = envelope["manifest"]
        publication = manifest.get("publication", {})
        if not isinstance(publication, dict):
            publication = {}
        await audit_service.record_audit_event(
            db,
            current_user,
            audit_service.ACTION_PUBLICATION_MANIFEST_ISSUE,
            f"post {publication.get('slug', '?')} (#{post_id})",
            {
                "post_id": post_id,
                "slug": publication.get("slug"),
                "version": manifest.get("version"),
                "manifest_sha256": envelope["canonical_sha256"],
                "key_id": manifest.get("key_id"),
            },
        )
    return {"manifest": envelope, "reused": reused}


@router.post(
    "/admin/posts/{post_id}/manifests/{version}/anchor",
    response_model=PublicationManifestAnchorResponse,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_anchor_publication_manifest(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    version: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Submit a manifest hash to configured OpenTimestamps calendars."""
    try:
        anchor, reused = await anchor_service.anchor_manifest(db, post_id, version)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc
    if not reused:
        await _record_anchor_audit(db, current_user, post_id, version, anchor)
    return {"anchor": anchor, "reused": reused}


@router.post(
    "/admin/posts/{post_id}/manifests/{version}/anchor/refresh",
    response_model=PublicationManifestAnchorResponse,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_refresh_publication_manifest_anchor(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    version: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Ask configured OpenTimestamps calendars for a Bitcoin upgrade."""
    try:
        anchor, upgraded = await anchor_service.refresh_manifest_anchor(db, post_id, version)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc
    if upgraded:
        await _record_anchor_audit(db, current_user, post_id, version, anchor)
    return {"anchor": anchor, "upgraded": upgraded}
