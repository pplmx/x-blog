"""Public and admin routes for walletless signed publication manifests."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.auth import get_current_admin
from app.database import get_db
from app.limiter import RATE_LIMIT_READ, RATE_LIMIT_WRITE, limiter
from app.schemas import IdInt, PageInt
from app.services import audit as audit_service
from app.services import publication_manifest as manifest_service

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


class PublicationManifestVersionSummary(BaseModel):
    version: int
    signed_at: str
    key_id: str
    canonical_sha256: str
    publication_sha256: str


class PublicationManifestStatusResponse(BaseModel):
    schema_version: str = manifest_service.MANIFEST_STATUS_SCHEMA
    eligible: bool
    status: Literal["ineligible", "unsigned", "current", "changed", "key_changed"]
    current_publication_sha256: str | None = None
    signing_key_id: str | None = None
    changed_fields: list[str] = Field(default_factory=list)
    latest: PublicationManifestEnvelope | None = None
    versions: list[PublicationManifestVersionSummary] = Field(default_factory=list)


class PublicationManifestCoverageCounts(BaseModel):
    unsigned: int
    current: int
    changed: int
    key_changed: int


class PublicationManifestCoverageItem(BaseModel):
    post_id: int
    slug: str
    title: str
    status: Literal["unsigned", "changed", "key_changed"]
    latest_version: int | None = None


class PublicationManifestCoverageResponse(BaseModel):
    schema_version: str = manifest_service.MANIFEST_COVERAGE_SCHEMA
    total_published: int
    counts: PublicationManifestCoverageCounts
    signing_key_id: str | None = None
    attention: list[PublicationManifestCoverageItem] = Field(default_factory=list)


class PublicationKey(BaseModel):
    key_id: str
    algorithm: Literal["Ed25519"] = "Ed25519"
    public_key: str


class PublicationKeyringResponse(BaseModel):
    schema_version: str = manifest_service.KEYRING_SCHEMA
    keys: list[PublicationKey]


class PublicationLedgerEntryEnvelope(BaseModel):
    schema_version: str = manifest_service.LEDGER_ENTRY_ENVELOPE_SCHEMA
    entry: dict[str, Any]
    entry_hash: str
    signature: PublicationManifestSignature


class PublicationLedgerResponse(BaseModel):
    schema_version: str = manifest_service.LEDGER_SCHEMA
    entries: list[PublicationLedgerEntryEnvelope]


class PublicationLedgerPageResponse(PublicationLedgerResponse):
    total: int
    page: int
    limit: int
    total_pages: int
    latest: PublicationLedgerEntryEnvelope | None = None


class PublicationLedgerBackfillResponse(BaseModel):
    appended: int
    ledger_size: int


class PublicationLedgerVerificationError(BaseModel):
    sequence: int | None = None
    code: str
    message: str


class PublicationLedgerVerificationResponse(BaseModel):
    schema_version: str = manifest_service.LEDGER_VERIFICATION_SCHEMA
    valid: bool
    entries: int
    head_entry_hash: str | None = None
    errors: list[PublicationLedgerVerificationError]


class PublicationBundleResponse(BaseModel):
    schema_version: str = manifest_service.BUNDLE_SCHEMA
    exported_at: str
    keyring: PublicationKeyringResponse
    ledger: PublicationLedgerResponse
    manifests: list[PublicationManifestEnvelope]


def _http_error(exc: manifest_service.PublicationManifestError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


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


@router.get("/publication-manifests/ledger", response_model=PublicationLedgerResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def list_publication_ledger(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List all local signed publication ledger entries, oldest first."""
    try:
        entries = await manifest_service.list_ledger_entries(db)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc
    return {"schema_version": manifest_service.LEDGER_SCHEMA, "entries": entries}


@router.get("/publication-manifests/bundle", response_model=PublicationBundleResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_publication_manifest_bundle(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Download a self-contained proof bundle for offline verification."""
    try:
        return await manifest_service.get_publication_bundle(db)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc


@router.get(
    "/publication-manifests/ledger/verify",
    response_model=PublicationLedgerVerificationResponse,
)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def verify_publication_ledger(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Verify the local ledger hash chain, signatures, and stored manifest links."""
    try:
        return await manifest_service.verify_ledger(db)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc


@router.get("/publication-manifests/ledger/latest", response_model=PublicationLedgerEntryEnvelope)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_latest_publication_ledger_entry(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get the latest local publication ledger entry."""
    try:
        return await manifest_service.get_latest_ledger_entry(db)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc


@router.get("/publication-manifests/ledger/{sequence}", response_model=PublicationLedgerEntryEnvelope)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_publication_ledger_entry(
    request: Request,  # noqa: ARG001
    sequence: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get one local publication ledger entry by sequence."""
    try:
        return await manifest_service.get_ledger_entry(db, sequence)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc


@router.get(
    "/admin/publication-manifests/coverage",
    response_model=PublicationManifestCoverageResponse,
)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_get_publication_manifest_coverage(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],  # noqa: ARG001
):
    """Summarize whether published posts match their latest signed manifest."""
    try:
        return await manifest_service.get_manifest_coverage(db)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc


@router.get("/admin/publication-manifests/ledger", response_model=PublicationLedgerPageResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_list_publication_ledger(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """Paginated oldest-first admin view of the local signed ledger."""
    try:
        entries, total, latest = await manifest_service.list_ledger_entries_page(db, page=page, limit=limit)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc
    total_pages = (total + limit - 1) // limit if total > 0 else 0
    return {
        "schema_version": manifest_service.LEDGER_SCHEMA,
        "entries": entries,
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "latest": latest,
    }


@router.post(
    "/admin/publication-manifests/ledger/backfill",
    response_model=PublicationLedgerBackfillResponse,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_backfill_publication_ledger(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Backfill existing manifests into an empty local publication ledger."""
    try:
        appended, ledger_size = await manifest_service.backfill_ledger(db)
    except manifest_service.PublicationManifestError as exc:
        raise _http_error(exc) from exc
    if appended:
        await audit_service.record_audit_event(
            db,
            current_user,
            audit_service.ACTION_PUBLICATION_MANIFEST_LEDGER_BACKFILL,
            "publication ledger",
            {"appended": appended, "ledger_size": ledger_size},
        )
    return {"appended": appended, "ledger_size": ledger_size}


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


@router.get("/admin/posts/{post_id}/manifest-status", response_model=PublicationManifestStatusResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_get_publication_manifest_status(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],  # noqa: ARG001
):
    """Get whether the current post state matches its latest signed manifest."""
    try:
        return await manifest_service.get_manifest_status(db, post_id)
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
