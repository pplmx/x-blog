from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app import auth, models
from app.auth import get_current_admin, get_current_superuser
from app.comment_blocklist import normalize_block_rule_value
from app.config import ContentLanguage, default_content_language, settings
from app.database import get_db
from app.exceptions import AppException
from app.image_validation import MAX_SIZE
from app.limiter import (
    RATE_LIMIT_AI,
    RATE_LIMIT_AUTH,
    RATE_LIMIT_EXPORT,
    RATE_LIMIT_PREVIEW_MINT,
    RATE_LIMIT_WRITE,
    admin_preview_mint_rate_key,
    client_rate_key,
    limiter,
)
from app.repositories.settings import KNOWN_BOOLEAN_SETTINGS, canonical_boolean_setting
from app.routers import upload as upload_module
from app.routers.comments import AUTO_APPROVE_READER_COMMENTS
from app.schemas import (
    AuthorBrief,
    Comment,
    IdInt,
    NonNulStr,
    PageInt,
    PaginationMeta,
    Post,
    PostCreate,
    PostImportPreview,
    PostPreviewLinkListResponse,
    PostPreviewLinkResponse,
    PostPreviewLinkRevokeAllResponse,
    PostPreviewLinkSummary,
    PostRevisionDetail,
    PostRevisionDiff,
    PostRevisionSummary,
    PostUpdate,
    TaxonomyMergeSummary,
    UploadImageMetadata,
)
from app.services import admin as admin_service
from app.services import ai_translation as ai_translation_service
from app.services import audit as audit_service
from app.services import comment_blocklist as comment_blocklist_service
from app.services import markdown_export, markdown_import
from app.services import post_preview as post_preview_service
from app.services import posts as posts_service
from app.services import revision_diff as revision_diff_service
from app.services import translations as translations_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["admin"])


class LoginResponse(BaseModel):
    """Admin login result.

    Password-only accounts get ``access_token``. A 2FA-enabled admin gets
    ``two_factor_required`` plus a short-lived ``mfa_token`` instead; the code
    step exchanges it for the real token.
    """

    access_token: str | None = None
    token_type: str | None = None
    two_factor_required: bool = False
    mfa_token: str | None = None


class AdminLogin2FA(BaseModel):
    mfa_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)]
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)]


class AdminTwoFactorSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class AdminTwoFactorEnable(BaseModel):
    current_password: str = Field(min_length=1, max_length=72)
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)]


class AdminTwoFactorDisable(BaseModel):
    current_password: str = Field(min_length=1, max_length=72)
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)]


class UserCreate(BaseModel):
    # max_length 50 matches the User.username VARCHAR(50) column (issue #20).
    username: str = Field(
        min_length=3,
        max_length=50,
        pattern=r"^[a-zA-Z0-9_.-]+$",
        description="3-50 chars: letters, digits, underscore, dot, hyphen",
    )
    password: str = Field(min_length=8, description="Password must be at least 8 characters")
    # Public pen name: the byline shown on published posts.
    # NULL means no public identity — the username stays private (admin login
    # is no-oracle) but the author gets no byline/archive until one is chosen.
    display_name: Annotated[NonNulStr | None, Field(default=None, min_length=1, max_length=50)] = None
    # Public "about this writer": short plain-text bio rendered on
    # the writer's /authors/{id} archive header. Same 500-char cap as the
    # reader bio so one request cannot bloat the row unbounded.
    bio: Annotated[NonNulStr | None, Field(default=None, max_length=500)] = None

    @field_validator("display_name", mode="before")
    @classmethod
    def strip_display_name(cls, value: object) -> object:
        # Whitespace-only display_name passes min_length=1 (Pydantic counts raw
        # chars) and would become a blank public byline — strip before length
        # validation so "   " becomes None (no public identity), the same
        # boundary discipline as the reader profile name fields.
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("bio", mode="before")
    @classmethod
    def strip_bio(cls, value: object) -> object:
        # A whitespace-only bio is an empty bio: fold it to None (which under
        # exclude_unset still counts as an explicit clear on save) — same
        # boundary discipline as the reader bio validator.
        stripped = (value.strip() or None) if isinstance(value, str) else value
        return stripped or None


class NameRequest(BaseModel):
    """JSON body for category/tag create and rename (the admin UI sends a body)."""

    # max_length 50 matches Category/Tag.name VARCHAR(50).
    name: Annotated[NonNulStr, Field(max_length=50)]


class TaxonomyMergeRequest(BaseModel):
    """Target id for merging a duplicate category/tag into an existing row."""

    target_id: IdInt


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    role: str
    is_superuser: bool
    display_name: str | None = None
    bio: str | None = None
    avatar_url: str | None = None
    two_factor_enabled: bool = False


class AdminTwoFactorEnableResponse(BaseModel):
    user: UserResponse
    recovery_codes: list[str]


class AdminRecoveryCodesResponse(BaseModel):
    recovery_codes: list[str]


# A valid bcrypt hash of a random throwaway password, at the same cost as a
# real user hash. When the username is unknown we still run bcrypt against this
# so the login endpoint's response *timing* does not reveal whether an admin
# username exists (unknown username must not short-circuit faster than a wrong
# password — same pattern as reader login in reader.py; security review).
_FAKE_ADMIN_BCRYPT_HASH = "$2b$12$K7LqkVaQ1OiOsahF1P17/uM5UQi7QkS5d8ZqS3mDzW0yPj2k9VxG"


@router.post("/login", response_model=LoginResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def login(
    request: Request,  # noqa: ARG001
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    # Reject NUL before it reaches the SQL bind: psycopg cannot bind a string
    # containing \x00 and raises (uncaught) -> 500 on a public login endpoint
    # The JSON bodies get this via NonNulStr; OAuth2PasswordRequestForm
    # is not a Pydantic model, so guard the form fields by hand. Rejecting the
    # *pair* keeps the "unknown vs wrong password" timing equalized once we're
    # past this cheap shape check (a NUL username can never be a real user).
    if "\x00" in form_data.username or "\x00" in form_data.password:
        raise HTTPException(status_code=422, detail="Invalid login")
    user = (await db.execute(select(auth.User).where(auth.User.username == form_data.username))).scalar_one_or_none()
    if not user:
        # Time the miss like a real verification so a known username is not
        # distinguishable from an unknown one by response latency.
        auth.verify_password(form_data.password, _FAKE_ADMIN_BCRYPT_HASH)
        user = None
    if not user or not auth.verify_password(form_data.password, user.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if user.two_factor_enabled:
        return {
            "two_factor_required": True,
            "mfa_token": auth.create_admin_2fa_token(user.id, token_version=user.token_version or 0),
        }
    access_token = auth.create_access_token(data={"sub": user.id}, token_version=user.token_version or 0)
    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/login/2fa", response_model=LoginResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def login_2fa(
    request: Request,  # noqa: ARG001
    payload: AdminLogin2FA,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Exchange a short-lived 2FA challenge and a TOTP code for an admin token."""
    user = await auth.get_admin_for_2fa(payload.mfa_token, db)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
            headers={"WWW-Authenticate": "Bearer"},
        )
    valid, remaining = auth.verify_second_factor(user.two_factor_secret, user.two_factor_recovery_hashes, payload.code)
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if remaining is not None and not await auth.consume_recovery_code(
        db, auth.User, user.id, user.two_factor_recovery_hashes or "", remaining
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
            headers={"WWW-Authenticate": "Bearer"},
        )
    access_token = auth.create_access_token(data={"sub": user.id}, token_version=user.token_version or 0)
    return {"access_token": access_token, "token_type": "bearer"}


@router.get("/me", response_model=UserResponse)
def get_current_user_profile(_current_user: Annotated[auth.User, Depends(get_current_admin)]):
    """Return the current admin's profile (id, username, role).

    Lets the frontend adapt the admin UI: editors (non-superuser role) must not
    see superuser-only sections (users/export).
    """
    return _current_user


@router.post("/me/2fa/setup", response_model=AdminTwoFactorSetupResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def setup_two_factor(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.setup_two_factor(db, current_user)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/me/2fa/enable", response_model=AdminTwoFactorEnableResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def enable_two_factor(
    request: Request,  # noqa: ARG001
    payload: AdminTwoFactorEnable,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        user, recovery_codes = await admin_service.enable_two_factor(
            db, current_user, payload.current_password, payload.code
        )
        return {"user": user, "recovery_codes": recovery_codes}
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/me/2fa/disable", response_model=UserResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def disable_two_factor(
    request: Request,  # noqa: ARG001
    payload: AdminTwoFactorDisable,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.disable_two_factor(db, current_user, payload.current_password, payload.code)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/me/2fa/recovery-codes", response_model=AdminRecoveryCodesResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def regenerate_recovery_codes(
    request: Request,  # noqa: ARG001
    payload: AdminTwoFactorEnable,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return {
            "recovery_codes": await admin_service.regenerate_recovery_codes(
                db, current_user, payload.current_password, payload.code
            )
        }
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/users", response_model=UserResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def create_user(
    request: Request,  # noqa: ARG001
    user_data: UserCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    try:
        user = await admin_service.create_user(
            db,
            user_data.username,
            user_data.password,
            user_data.display_name,
            user_data.bio,
        )
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_ADMIN_USER_CREATE,
        f"admin user {user.username} (#{user.id})",
        {"user_id": user.id, "username": user.username, "role": user.role},
    )
    return user


class UserUpdate(BaseModel):
    """Editable admin-user fields (public identity + role).

    ``display_name`` and ``bio`` distinguish "omitted" (don't change) from an
    explicit null (clear the byline/bio / return to no public identity). The
    login username and password have their own gates; ``role`` switches between
    the editor and superuser tiers.
    """

    display_name: Annotated[NonNulStr, Field(min_length=1, max_length=50)] | None = Field(default=None)
    bio: Annotated[NonNulStr | None, Field(default=None, max_length=500)] = None
    role: Literal["superuser", "editor"] | None = Field(default=None)

    @field_validator("display_name", mode="before")
    @classmethod
    def strip_display_name(cls, value: object) -> object:
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("bio", mode="before")
    @classmethod
    def strip_bio(cls, value: object) -> object:
        # A whitespace-only bio is an empty bio: fold to None (explicit clear).
        stripped = (value.strip() or None) if isinstance(value, str) else value
        return stripped or None


@router.patch("/users/{user_id}", response_model=UserResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_user(
    request: Request,  # noqa: ARG001
    user_id: IdInt,
    user_data: UserUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    """Edit an admin user's public pen name, bio, and role (superuser).

    Without this the byline/bio feature would only work for users created after
    the fact — the seeded admin (or any pre-existing editor) could never gain
    a public identity. An explicit ``display_name: null`` clears the byline,
    an explicit ``bio: null`` clears the bio. Changing ``role`` keeps
    ``is_superuser`` consistent and is audited separately.
    """
    updates = user_data.model_dump(exclude_unset=True)
    target = await db.get(auth.User, user_id)
    previous_role = target.role if target is not None else None
    try:
        user = await admin_service.update_user(db, user_id, updates)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    role_changed = updates.get("role") is not None and previous_role != user.role
    action = audit_service.ACTION_ADMIN_USER_ROLE_CHANGE if role_changed else audit_service.ACTION_ADMIN_USER_UPDATE
    metadata: dict[str, object] = {
        "user_id": user.id,
        "username": user.username,
        "fields": sorted(updates.keys()),
    }
    if role_changed:
        metadata["previous_role"] = previous_role
        metadata["role"] = user.role
    await audit_service.record_audit_event(
        db,
        current_user,
        action,
        f"admin user {user.username} (#{user.id})",
        metadata,
    )
    return user


@router.post("/users/{user_id}/avatar", response_model=UserResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def upload_user_avatar(
    request: Request,  # noqa: ARG001
    user_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_superuser)],
    file: Annotated[UploadFile, File()],
):
    """Set an admin user's public profile picture (superuser).

    The face half of the writer identity surface (pen name + bio + avatar):
    whoever sets the pen name and bio (superuser-only PATCH /users/{id}) also
    sets the face. Same defense-in-depth validation as the reader avatar
    (content-type whitelist, size cap, magic bytes, full Pillow decode,
    never-larger re-encode that strips EXIF) via the shared
    app.image_validation (live in admin_service.upload_user_avatar). The login
    username is never exposed by any of this — avatar_url is a public /static
    URL only.
    """
    # Cap memory: read at most MAX_SIZE+1 bytes (an oversized body balloons
    # RAM if fully buffered). The size-limit rejection itself lives in
    # admin_service.upload_user_avatar (shared defense-in-depth), so the two
    # avatar surfaces stay aligned.
    contents = await file.read(MAX_SIZE + 1)
    try:
        user = await admin_service.upload_user_avatar(db, user_id, contents, file.content_type)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_ADMIN_USER_UPDATE,
        f"admin user {user.username} (#{user.id})",
        {"user_id": user.id, "username": user.username, "fields": ["avatar"]},
    )
    return user


@router.delete("/users/{user_id}/avatar", response_model=UserResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def remove_user_avatar(
    request: Request,  # noqa: ARG001
    user_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    """Remove an admin user's public profile picture (stored file + DB row)."""
    try:
        user = await admin_service.remove_user_avatar(db, user_id)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_ADMIN_USER_UPDATE,
        f"admin user {user.username} (#{user.id})",
        {"user_id": user.id, "username": user.username, "fields": ["avatar"]},
    )
    return user


@router.get("/users", response_model=list[UserResponse])
async def list_users(
    db: Annotated[AsyncSession, Depends(get_db)], _current_user: Annotated[auth.User, Depends(get_current_superuser)]
):
    return await admin_service.list_users(db)


@router.get("/authors", response_model=list[AuthorBrief])
async def list_pennamed_authors(
    db: Annotated[AsyncSession, Depends(get_db)], _current_user: Annotated[auth.User, Depends(get_current_admin)]
):
    """The post editor's author picker.

    Every admin with a public pen name, so any editor can attribute a post
    they wrote to another public writer — deliberately NOT superuser-only like
    /users: an editor must be able to assign authors, and exposing pen names
    leaks nothing (they already appear on every byline). Admins without a pen
    name are excluded — they have no public identity to attribute to — and the
    login username never appears (admin login is no-oracle; /users stays
    superuser-only for the credential-adjacent surface).
    """
    users = (
        (await db.execute(select(auth.User).where(auth.User.display_name.isnot(None)).order_by(auth.User.display_name)))
        .scalars()
        .all()
    )
    return users


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_user(
    request: Request,  # noqa: ARG001
    user_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    target = await db.get(auth.User, user_id)
    target_username = target.username if target is not None else None
    target_role = target.role if target is not None else None
    try:
        await admin_service.delete_user(db, current_user.id, user_id)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_ADMIN_USER_DELETE,
        f"admin user {target_username or '#'} (#{user_id})",
        {"user_id": user_id, "username": target_username, "role": target_role},
    )


class AISummaryResponse(BaseModel):
    """Suggested excerpt returned to the editor for human review (never auto-saved)."""

    excerpt: str


class AIReviewSuggestionResponse(BaseModel):
    category: str
    priority: Literal["low", "medium", "high"]
    issue: str
    suggestion: str


class AIReviewResponse(BaseModel):
    """Editorial suggestions for the editor to review (never auto-applied)."""

    summary: str
    suggestions: list[AIReviewSuggestionResponse]


class AdminPostIdResponse(BaseModel):
    """The id and content language result of create/clone/update/import."""

    id: int
    language: ContentLanguage = Field(default_factory=default_content_language)


class AdminPostListItem(BaseModel):
    """One row in the admin post list (includes draft/scheduled metadata)."""

    id: int
    title: str
    slug: str
    language: ContentLanguage = Field(default_factory=default_content_language)
    published: bool
    pinned: bool
    publish_at: str | None = None
    views: int = 0
    cover_image: str | None = None
    category: str | None = None
    category_id: int | None = None
    comment_count: int = 0
    tags: list[str]
    series_id: int | None = None
    series_order: int = 0
    series_title: str | None = None
    series_slug: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class AdminPostListPagination(BaseModel):
    total: int
    skip: int
    limit: int


class AdminPostListResponse(BaseModel):
    items: list[AdminPostListItem]
    pagination: AdminPostListPagination


class AdminPostTranslationItem(BaseModel):
    id: int
    title: str
    slug: str
    language: ContentLanguage
    status: Literal["draft", "scheduled", "published"]


class AdminPostTranslationsResponse(BaseModel):
    translation_group_key: str | None = None
    translations: list[AdminPostTranslationItem] = []


class TranslationHealthPost(BaseModel):
    """One group member with the context the review UI renders and links to."""

    id: int
    title: str
    slug: str
    language: ContentLanguage
    status: Literal["draft", "scheduled", "published"]
    published: bool
    publish_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    editor_path: str


class TranslationHealthGroup(BaseModel):
    """A translation group with at least one completeness/visibility/drift issue."""

    group_key: str | None = None
    issues: list[Literal["missing_counterpart", "visibility_mismatch", "drift"]]
    missing_languages: list[ContentLanguage] = []
    drift_seconds: int | None = None
    posts: list[TranslationHealthPost]


class TranslationHealthCoverage(BaseModel):
    total_groups: int
    total_posts: int
    complete_groups: int
    healthy_groups: int
    flagged_groups: int
    missing_counterpart_groups: int
    visibility_mismatch_groups: int
    drift_groups: int


class TranslationHealthResponse(BaseModel):
    drift_threshold_hours: int
    coverage: TranslationHealthCoverage
    findings: list[TranslationHealthGroup] = []


class PostTranslationLinkRequest(BaseModel):
    target_post_id: int | None = Field(default=None, ge=1)
    target_slug: str | None = None

    @model_validator(mode="after")
    def exactly_one_target(self) -> PostTranslationLinkRequest:
        has_id = self.target_post_id is not None
        slug = self.target_slug.strip() if self.target_slug is not None else ""
        has_slug = bool(slug)
        if has_id == has_slug:
            raise ValueError("Provide exactly one of target_post_id or target_slug")
        if has_slug:
            self.target_slug = slug
        return self


class CreateTranslationDraftRequest(BaseModel):
    language: ContentLanguage | None = None


class AdminPostDetail(BaseModel):
    """The editor's full post payload."""

    id: int
    title: str
    slug: str
    language: ContentLanguage = Field(default_factory=default_content_language)
    content: str
    excerpt: str | None = None
    published: bool
    pinned: bool
    comments_enabled: bool
    publish_at: str | None = None
    cover_image: str | None = None
    category_id: int | None = None
    series_id: int | None = None
    series_order: int = 0
    series_title: str | None = None
    series_slug: str | None = None
    author_id: int | None = None
    tag_ids: list[int]
    created_at: str | None = None
    updated_at: str | None = None
    translation_group_key: str | None = None
    translations: list[AdminPostTranslationItem] = []
    image_metadata: dict[str, UploadImageMetadata] = {}


class AdminCalendarItem(BaseModel):
    """One post on the editorial calendar (grid or unscheduled plan list)."""

    id: int
    title: str
    slug: str
    type: Literal["published", "scheduled", "draft"]
    date: str | None = None
    published: bool
    publish_at: str | None = None
    category: str | None = None


class AdminCalendarResponse(BaseModel):
    month: str
    items: list[AdminCalendarItem]
    unscheduled: list[AdminCalendarItem]


class AdminCommentItem(BaseModel):
    """One row in the moderation queue (includes admin-only identity fields)."""

    id: int
    post_id: int
    post_title: str
    nickname: str
    email: str | None = None
    reader_email: str | None = None
    content: str
    ip_address: str | None = None
    is_approved: bool
    is_author_reply: bool = False
    created_at: str | None = None
    flag_count: int = 0


class AdminCommentListResponse(BaseModel):
    items: list[AdminCommentItem]
    pagination: PaginationMeta
    pending_count: int = 0


class AdminCommentBatchApproveResponse(BaseModel):
    message: str


class AdminCommentBatchDeleteResponse(BaseModel):
    deleted: int


class AdminCommentFlagsDismissResponse(BaseModel):
    comment_id: int
    removed: int


@router.get("/posts", response_model=AdminPostListResponse)
async def admin_list_posts(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    q: Annotated[NonNulStr | None, Query(description="Search by title")] = None,
    status: Annotated[
        Literal["published", "draft", "scheduled"] | None,
        Query(description="published | draft | scheduled"),
    ] = None,
):
    return await admin_service.list_posts(db, skip, limit, q, status)


@router.get("/calendar", response_model=AdminCalendarResponse)
async def admin_calendar(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    month: Annotated[str, Query(pattern=r"^\d{4}-\d{2}$", description="Month to view, YYYY-MM")],
):
    """Month-bucketed posts for the editorial calendar.

    All calendar logic lives in admin_service.calendar_posts (classify + grid
    slicing + draft boundary handling); this route is the thin HTTP shell.
    """
    try:
        return await admin_service.calendar_posts(db, month)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/translations/health", response_model=TranslationHealthResponse)
async def admin_translation_health(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Bilingual completeness, status mismatch, and drift report for admins.

    All report logic lives in translations.translation_health; this route is the
    authenticated HTTP shell. Unpublished posts appear only here, never on a
    public endpoint.
    """
    return await translations_service.translation_health(db)


@router.get("/posts/{post_id}", response_model=AdminPostDetail)
async def admin_get_post(
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    post = (
        (
            await db.execute(
                select(models.Post)
                .options(
                    joinedload(models.Post.category),
                    joinedload(models.Post.tags),
                    joinedload(models.Post.series),
                )
                .where(models.Post.id == post_id)
            )
        )
        .unique()
        .scalar_one_or_none()
    )
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    translations = await translations_service.admin_translations(db, post)
    return {
        "id": post.id,
        "title": post.title,
        "slug": post.slug,
        "language": post.language,
        "content": post.content,
        "excerpt": post.excerpt,
        "published": post.published,
        # Coalesce raw-import NULLs parity: a pinned/views
        # NULL row is a real edge on import; the editor must see false/0 like
        # the public page, not null.
        "pinned": bool(post.pinned or False),
        "comments_enabled": post.comments_enabled,
        "publish_at": post.publish_at.isoformat() if post.publish_at else None,
        "cover_image": post.cover_image,
        "category_id": post.category_id,
        "series_id": post.series_id,
        "series_order": post.series_order,
        "series_title": post.series.title if post.series else None,
        "series_slug": post.series.slug if post.series else None,
        # Author attribution: the editor loads the current
        # author of a post from the admin detail so it can pre-select the
        # author picker (admin-only surface, so no no-oracle concern).
        "author_id": post.author_id,
        "tag_ids": [t.id for t in post.tags],
        "created_at": post.created_at.isoformat() if post.created_at else None,
        "updated_at": post.updated_at.isoformat() if post.updated_at else None,
        "translation_group_key": post.translation_group_key,
        "translations": translations,
        "image_metadata": upload_module.image_metadata_for_content(post.content),
    }


async def _read_markdown_import(file: UploadFile) -> str:
    """Enforce the upload boundary before any parsing or DB work."""
    filename = (file.filename or "").strip().lower()
    # Browsers append parameters (``text/markdown; charset=utf-8``); compare the
    # media type alone. Both the extension and the declared type must be
    # Markdown-compatible (a .md file mislabeled as an image is rejected).
    content_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    allowed_types = {"text/markdown", "text/x-markdown", "text/plain", "application/octet-stream", ""}
    if not filename.endswith((".md", ".markdown")) or content_type not in allowed_types:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Only Markdown files are supported",
        )
    raw = await file.read(markdown_import.MAX_IMPORT_BYTES + 1)
    if len(raw) > markdown_import.MAX_IMPORT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Markdown file is too large (max {markdown_import.MAX_IMPORT_BYTES} bytes)",
        )
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="Markdown file must be UTF-8") from exc


def _import_error_detail(error: markdown_import.ImportValidationError | str) -> str:
    if isinstance(error, str):
        return error
    return "; ".join(f"{field}: {message}" for field, message in error.errors)


async def _parse_and_resolve_import(
    file: UploadFile,
    db: AsyncSession,
) -> tuple[markdown_import.ParsedImport, markdown_import.ResolvedImport]:
    text = await _read_markdown_import(file)
    parsed = markdown_import.parse_markdown_import(text)
    resolved = await markdown_import.resolve_import(db, parsed)
    return parsed, resolved


def _validate_import_post(
    parsed: markdown_import.ParsedImport,
    resolved: markdown_import.ResolvedImport,
) -> PostCreate:
    """Validate the draft through PostCreate so preview and import agree.

    The parser checks the frontmatter contract, but PostCreate owns the final
    schema rules (NonNulStr, slug pattern, tag length caps).
    Converting any ValidationError to a 422 field message keeps preview and
    import on identical validation instead of letting POST /import 500.
    """
    try:
        return PostCreate(
            title=parsed.title,
            slug=parsed.slug,
            language=cast(ContentLanguage, parsed.language),
            content=parsed.content,
            published=False,
            category_id=resolved.category_id,
            series_id=resolved.series_id,
            tags=resolved.tags,
        )
    except ValidationError as exc:
        detail = "; ".join(
            f"{'.'.join(str(part) for part in err['loc']) or 'frontmatter'}: {err['msg']}" for err in exc.errors()
        )
        raise HTTPException(status_code=422, detail=detail) from exc


@router.post("/posts/import/preview", response_model=PostImportPreview)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_preview_post_import(
    request: Request,  # noqa: ARG001
    file: Annotated[UploadFile, File()],
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Validate a Markdown file and show the draft it would create."""
    try:
        parsed, resolved = await _parse_and_resolve_import(file, db)
    except markdown_import.ImportValidationError as exc:
        raise HTTPException(status_code=422, detail=_import_error_detail(exc)) from exc
    except markdown_import.ImportConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"{exc}; edit the frontmatter slug and try again",
        ) from exc
    except markdown_import.ImportGroupConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _validate_import_post(parsed, resolved)
    return PostImportPreview(
        title=parsed.title,
        slug=parsed.slug,
        content=parsed.content,
        category=parsed.category,
        tags=parsed.tags,
        series=parsed.series,
        language=cast(ContentLanguage, parsed.language),
        translation_group=resolved.translation_group_key,
        joins_existing_translation_group=resolved.joins_existing_translation_group,
    )


@router.post(
    "/posts/import",
    response_model=AdminPostIdResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_import_post_markdown(
    request: Request,  # noqa: ARG001
    file: Annotated[UploadFile, File()],
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Create a draft from a validated Markdown file; never publishes."""
    try:
        parsed, resolved = await _parse_and_resolve_import(file, db)
    except markdown_import.ImportValidationError as exc:
        raise HTTPException(status_code=422, detail=_import_error_detail(exc)) from exc
    except markdown_import.ImportConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"{exc}; edit the frontmatter slug and try again",
        ) from exc
    except markdown_import.ImportGroupConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    post_data = _validate_import_post(parsed, resolved)
    try:
        post = await posts_service.create_post(
            db,
            post_data,
            author_id=_current_user.id,
            translation_group_key=resolved.translation_group_key,
        )
    except ValueError as exc:
        # A concurrent create can win the slug or group/language race after
        # the pre-check.
        if "Translation group" in str(exc):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if "already exists" in str(exc):
            raise HTTPException(
                status_code=409,
                detail=f"{exc}; edit the frontmatter slug and try again",
            ) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"id": post.id, "language": post.language}


@router.get(
    "/posts/{post_id}/export",
    response_class=Response,
    responses={200: {"content": {"text/markdown": {"schema": {"type": "string"}}}}},
)
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def admin_export_post_markdown(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Download one post as portable frontmatter + Markdown."""
    post = await posts_service.get_post(db, post_id)
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")

    filename = markdown_export.post_markdown_filename(post)
    include_group = await translations_service.has_group_peer(db, post)
    return Response(
        content=markdown_export.render_post_markdown(post, include_translation_group=include_group),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/posts/{post_id}/preview-link", response_model=PostPreviewLinkResponse)
@limiter.limit(
    f"{RATE_LIMIT_PREVIEW_MINT}/minute",
    key_func=admin_preview_mint_rate_key,
)
async def admin_create_post_preview_link(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Mint a read-only preview link for a draft or scheduled post."""
    post = await db.get(models.Post, post_id)
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    try:
        link, token, expires_at = await post_preview_service.create_preview_link(db, post, current_user)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PREVIEW_LINK_MINT,
        f"post {post.slug} preview link #{link.id}",
        {
            "post_id": post.id,
            "post_slug": post.slug,
            "link_id": link.id,
            "expires_at": expires_at.isoformat(),
        },
    )
    return {
        "id": link.id,
        "token": token,
        "path": f"/preview/{token}",
        "expires_at": expires_at,
    }


@router.get("/posts/{post_id}/preview-links", response_model=PostPreviewLinkListResponse)
async def admin_list_post_preview_links(
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """List active preview links for one post (newest first)."""
    post = await db.get(models.Post, post_id)
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    links = await post_preview_service.list_active_preview_links(db, post)
    return {
        "items": [
            PostPreviewLinkSummary(
                id=link.id,
                created_at=link.created_at,
                expires_at=link.expires_at,
            )
            for link in links
        ]
    }


@router.delete(
    "/posts/{post_id}/preview-links/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_revoke_post_preview_link(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    link_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Revoke one preview link; links of another post are uniformly 404."""
    post = await db.get(models.Post, post_id)
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    revoked = await post_preview_service.revoke_preview_link(db, post.id, link_id)
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preview link not found")
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PREVIEW_LINK_REVOKE,
        f"post {post.slug} preview link #{link_id}",
        {"post_id": post.id, "post_slug": post.slug, "link_id": link_id},
    )


@router.delete(
    "/posts/{post_id}/preview-links",
    response_model=PostPreviewLinkRevokeAllResponse,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_revoke_all_post_preview_links(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Revoke every outstanding preview link for one post."""
    post = await db.get(models.Post, post_id)
    if not post:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    revoked = await post_preview_service.revoke_all_preview_links(db, post.id)
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_PREVIEW_LINK_REVOKE_ALL,
        f"post {post.slug} preview links ({revoked} revoked)",
        {"post_id": post.id, "post_slug": post.slug, "revoked": revoked},
    )
    return {"revoked": revoked}


@router.post("/posts", response_model=AdminPostIdResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_post(
    request: Request,  # noqa: ARG001
    post_data: PostCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        # Author attribution: default to the writing admin;
        # an editor may explicitly attribute the post to another admin.
        post = await admin_service.create_post(db, post_data, author_id=post_data.author_id or _current_user.id)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"id": post.id, "language": post.language}


@router.post("/posts/{post_id}/clone", response_model=AdminPostIdResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_clone_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Duplicate a post into a fresh draft: same content +
    taxonomy + attribution, a new unique slug, and every publication-
    metadata field cleared (unpublished, unscheduled, unpinned, zeroed
    views/likes) — so an editor can seed a sibling post from a template
    without the copy-paste dance and without leaking a live post."""
    # Eager-load the source's relationships: clone_post copies source.tags
    # (and reads category/series), and a bare select leaves them as lazy
    # attrs that fire an async lazy-load -> MissingGreenlet 500.
    source = (
        (
            await db.execute(
                select(models.Post)
                .options(
                    joinedload(models.Post.category),
                    joinedload(models.Post.tags),
                    joinedload(models.Post.series),
                )
                .where(models.Post.id == post_id)
            )
        )
        .unique()
        .scalar_one_or_none()
    )
    if not source:
        raise HTTPException(status_code=404, detail="Post not found")
    try:
        post = await admin_service.clone_post(db, source)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"id": post.id, "language": post.language}


@router.put("/posts/{post_id}", response_model=AdminPostIdResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_update_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    post_data: PostUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.update_post(db, post_id, post_data.model_dump(exclude_unset=True), logger)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post(
    "/posts/{post_id}/translations/new",
    response_model=AdminPostIdResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_translation_draft(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    body: CreateTranslationDraftRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Create a draft in the source post's translation group."""
    source = await posts_service.get_post(db, post_id)
    if not source:
        raise HTTPException(status_code=422, detail="Source post not found")
    target_language = body.language or ("en" if source.language == "zh" else "zh")
    if target_language == source.language:
        raise HTTPException(
            status_code=422,
            detail="A translation must use a different content language than its source",
        )
    slug = await translations_service.unique_translation_slug(db, source.slug, target_language)
    payload = PostCreate(
        title=source.title,
        slug=slug,
        language=target_language,
        content=source.content,
        excerpt=source.excerpt or None,
        published=False,
        pinned=False,
        publish_at=None,
        category_id=source.category_id,
        series_id=source.series_id,
        series_order=source.series_order,
        cover_image=source.cover_image or None,
        tags=[tag.name for tag in source.tags],
        translation_of_id=source.id,
    )
    try:
        post = await admin_service.create_post(db, payload, author_id=source.author_id or _current_user.id)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"id": post.id, "language": post.language}


@router.post("/posts/{post_id}/ai-summary", response_model=AISummaryResponse)
@limiter.limit(f"{RATE_LIMIT_AI}/minute")
async def admin_generate_ai_summary(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Suggest an excerpt through the configured remote API without modifying the post."""
    if not settings.ai_summary_enabled:
        raise HTTPException(status_code=404, detail="AI summary is disabled")
    post = await posts_service.get_post(db, post_id)
    if not post:
        raise HTTPException(status_code=422, detail="Source post not found")
    try:
        excerpt = await ai_translation_service.generate_summary_draft(post)
    except ai_translation_service.AITranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_AI_SUMMARY_GENERATE,
        f"post {post.slug} (#{post.id})",
        {
            "post_id": post.id,
            "language": post.language,
            "model": settings.ai_translation_model.strip(),
        },
    )
    return {"excerpt": excerpt}


@router.post("/posts/{post_id}/ai-review", response_model=AIReviewResponse)
@limiter.limit(f"{RATE_LIMIT_AI}/minute")
async def admin_generate_ai_review(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Return editorial suggestions from the configured remote API without modifying the post."""
    if not settings.ai_review_enabled:
        raise HTTPException(status_code=404, detail="AI review is disabled")
    post = await posts_service.get_post(db, post_id)
    if not post:
        raise HTTPException(status_code=422, detail="Source post not found")
    try:
        review = await ai_translation_service.generate_review_draft(post)
    except ai_translation_service.AITranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_AI_REVIEW_GENERATE,
        f"post {post.slug} (#{post.id})",
        {
            "post_id": post.id,
            "language": post.language,
            "model": settings.ai_translation_model.strip(),
            "suggestion_count": len(review.suggestions),
        },
    )
    return {
        "summary": review.summary,
        "suggestions": [
            {
                "category": item.category,
                "priority": item.priority,
                "issue": item.issue,
                "suggestion": item.suggestion,
            }
            for item in review.suggestions
        ],
    }


@router.post(
    "/posts/{post_id}/translations/ai-draft",
    response_model=AdminPostIdResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit(f"{RATE_LIMIT_AI}/minute")
async def admin_create_ai_translation_draft(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    body: CreateTranslationDraftRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Create an unpublished AI-translated draft through the configured remote API.

    Human review is required: the endpoint never publishes, sends only the
    source post title/excerpt/content, and creates a normal draft in the
    source post's translation group. Provider credentials stay server-side.
    """
    if not settings.ai_translation_enabled:
        raise HTTPException(status_code=404, detail="AI translation is disabled")
    source = await posts_service.get_post(db, post_id)
    if not source:
        raise HTTPException(status_code=422, detail="Source post not found")
    target_language = body.language or ("en" if source.language == "zh" else "zh")
    if target_language == source.language:
        raise HTTPException(
            status_code=422,
            detail="A translation must use a different content language than its source",
        )
    try:
        draft = await ai_translation_service.generate_translation_draft(source, target_language)
    except ai_translation_service.AITranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail) from e
    slug = await translations_service.unique_translation_slug(db, source.slug, target_language)
    payload = PostCreate(
        title=draft.title,
        slug=slug,
        language=target_language,
        content=draft.content,
        excerpt=draft.excerpt,
        published=False,
        pinned=False,
        publish_at=None,
        category_id=source.category_id,
        series_id=source.series_id,
        series_order=source.series_order,
        cover_image=source.cover_image or None,
        tags=[tag.name for tag in source.tags],
        translation_of_id=source.id,
    )
    try:
        post = await admin_service.create_post(db, payload, author_id=source.author_id or current_user.id)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_AI_TRANSLATION_GENERATE,
        f"post {post.slug} (#{post.id}) from post {source.slug} (#{source.id})",
        {
            "source_post_id": source.id,
            "draft_post_id": post.id,
            "target_language": target_language,
            "model": settings.ai_translation_model.strip(),
        },
    )
    return {"id": post.id, "language": post.language}


@router.post("/posts/{post_id}/translations", response_model=AdminPostTranslationsResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_link_post_translation(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    body: PostTranslationLinkRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        source, group_key = await translations_service.link_translation_by_reference(
            db,
            post_id,
            target_post_id=body.target_post_id,
            target_slug=body.target_slug,
        )
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    return {
        "translation_group_key": group_key,
        "translations": await translations_service.admin_translations(db, source),
    }


@router.delete("/posts/{post_id}/translations", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_unlink_post_translation(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        await translations_service.unlink_post_translation(db, post_id)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e


@router.delete("/posts/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    # admin_service.delete_post purges the child tables (bookmarks/history/
    # subscriptions/daily views) along with the post and its cascaded comments
    # and revisions — keep the admin route on the same code path.
    post = await db.get(models.Post, post_id)
    post_slug = post.slug if post is not None else None
    post_title = post.title if post is not None else None
    try:
        success = await admin_service.delete_post(db, post_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not success:
        raise HTTPException(status_code=404, detail="Post not found")
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_POST_DELETE,
        f"post {post_slug or '#'} — {post_title or ''} (#{post_id})",
        {"post_id": post_id, "slug": post_slug},
    )


@router.get("/posts/{post_id}/revisions", response_model=list[PostRevisionSummary])
async def admin_list_post_revisions(
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    post = (await db.execute(select(models.Post).where(models.Post.id == post_id))).scalar_one_or_none()
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return await admin_service.get_post_revisions(db, post_id)


@router.get("/posts/{post_id}/revisions/{revision_id}", response_model=PostRevisionDetail)
async def admin_get_post_revision(
    post_id: IdInt,
    revision_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    revision = await admin_service.get_post_revision(db, post_id, revision_id)
    if not revision:
        raise HTTPException(status_code=404, detail="Revision not found")
    return revision


@router.get("/posts/{post_id}/revisions/{revision_id}/diff", response_model=PostRevisionDiff)
async def admin_diff_post_revision(
    post_id: IdInt,
    revision_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    against_revision_id: Annotated[IdInt | None, Query()] = None,
):
    """Diff a saved revision forward to the live post (or another revision)."""
    post = await db.get(models.Post, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    revision = await admin_service.get_post_revision(db, post_id, revision_id)
    if not revision:
        raise HTTPException(status_code=404, detail="Revision not found")

    if against_revision_id is not None:
        target = await admin_service.get_post_revision(db, post_id, against_revision_id)
        if not target:
            raise HTTPException(status_code=404, detail="Revision not found")
        new_content = target.content
    else:
        new_content = post.content

    result = revision_diff_service.diff_content(revision.content, new_content)
    return PostRevisionDiff(
        revision_id=revision_id,
        against_revision_id=against_revision_id,
        added=result["added"],
        removed=result["removed"],
        truncated=result["truncated"],
        lines=result["lines"],
    )


@router.post("/posts/{post_id}/revisions/{revision_id}/restore", response_model=Post)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_restore_post_revision(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    revision_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.restore_post_revision(db, post_id, revision_id)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except ValueError as e:
        msg = str(e)
        code = 404 if "not found" in msg else 400
        raise HTTPException(status_code=code, detail=msg) from e


@router.get("/categories", response_model=list[dict])
async def admin_list_categories(
    db: Annotated[AsyncSession, Depends(get_db)], _current_user: Annotated[auth.User, Depends(get_current_admin)]
):
    categories = (await db.execute(select(models.Category))).scalars().all()
    # Post count per category in a single grouped query (no N+1).
    rows = (
        await db.execute(
            select(models.Post.category_id, func.count(models.Post.id))
            .where(models.Post.category_id.isnot(None))
            .group_by(models.Post.category_id)
        )
    ).all()
    counts = {cat_id: int(count) for cat_id, count in rows}
    return [{"id": c.id, "name": c.name, "post_count": counts.get(c.id, 0)} for c in categories]


@router.post("/categories", response_model=dict)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_category(
    request: Request,  # noqa: ARG001
    body: NameRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.create_category(db, body.name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.put("/categories/{category_id}", response_model=dict)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_update_category(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    body: NameRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.update_category(db, category_id, body.name)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/categories/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_category(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        await admin_service.delete_category(db, category_id)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/categories/{category_id}/merge", response_model=TaxonomyMergeSummary)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_merge_category(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    body: TaxonomyMergeRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Merge one duplicate category into another, moving posts and follows."""
    try:
        result = await admin_service.merge_category(db, category_id, body.target_id)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_CATEGORY_MERGE,
        f"category {result['source_name']} -> {result['target_name']} "
        f"(#{result['source_id']} -> #{result['target_id']})",
        {
            "source_id": result["source_id"],
            "source_name": result["source_name"],
            "target_id": result["target_id"],
            "target_name": result["target_name"],
            "moved_posts": result["moved_posts"],
            "deduplicated_posts": result["deduplicated_posts"],
            "moved_follows": result["moved_follows"],
            "deduplicated_follows": result["deduplicated_follows"],
        },
    )
    return result


@router.get("/tags", response_model=list[dict])
async def admin_list_tags(
    db: Annotated[AsyncSession, Depends(get_db)], _current_user: Annotated[auth.User, Depends(get_current_admin)]
):
    tags = (await db.execute(select(models.Tag))).scalars().all()
    # Post count per tag through the many-to-many join table, one grouped query.
    rows = (
        await db.execute(
            select(models.post_tags.c.tag_id, func.count(models.post_tags.c.post_id)).group_by(
                models.post_tags.c.tag_id
            )
        )
    ).all()
    counts = {tag_id: int(count) for tag_id, count in rows}
    return [{"id": t.id, "name": t.name, "post_count": counts.get(t.id, 0)} for t in tags]


@router.post("/tags", response_model=dict)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_tag(
    request: Request,  # noqa: ARG001
    body: NameRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.create_tag(db, body.name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.put("/tags/{tag_id}", response_model=dict)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_update_tag(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    body: NameRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.update_tag(db, tag_id, body.name)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_tag(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        await admin_service.delete_tag(db, tag_id)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/tags/{tag_id}/merge", response_model=TaxonomyMergeSummary)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_merge_tag(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    body: TaxonomyMergeRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Merge one duplicate tag into another, moving posts and follows."""
    try:
        result = await admin_service.merge_tag(db, tag_id, body.target_id)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_TAG_MERGE,
        f"tag {result['source_name']} -> {result['target_name']} (#{result['source_id']} -> #{result['target_id']})",
        {
            "source_id": result["source_id"],
            "source_name": result["source_name"],
            "target_id": result["target_id"],
            "target_name": result["target_name"],
            "moved_posts": result["moved_posts"],
            "deduplicated_posts": result["deduplicated_posts"],
            "moved_follows": result["moved_follows"],
            "deduplicated_follows": result["deduplicated_follows"],
        },
    )
    return result


# Comments management
@router.get("/comments", response_model=AdminCommentListResponse)
async def admin_list_comments(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    post_id: IdInt | None = None,
    is_approved: Annotated[bool | None, Query(description="Filter by moderation status")] = None,
    q: Annotated[NonNulStr | None, Query(description="Search nickname/email/content")] = None,
    date_from: Annotated[str | None, Query(max_length=40, description="ISO date filter: created >= date_from")] = None,
    date_to: Annotated[
        str | None,
        Query(max_length=40, description="ISO date filter: created <= date_to (a bare date includes the whole day)"),
    ] = None,
    flagged: Annotated[bool | None, Query(description="Filter to comments that have reader flags")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """List comments with pagination + filters (bounded response, issue #20)."""
    return await admin_service.list_comments(db, post_id, is_approved, q, date_from, date_to, flagged, page, limit)


class BatchPostStatusRequest(BaseModel):
    ids: list[IdInt] = Field(min_length=1, max_length=100)
    status: Literal["draft", "published"]


class AdminPostBatchStatusResponse(BaseModel):
    updated: int
    published: int
    drafted: int


class BulkPostTaxonomyRequest(BaseModel):
    ids: list[IdInt] = Field(min_length=1, max_length=100)
    # Omitted = leave category unchanged; explicit null = clear category.
    category_id: IdInt | None = None
    add_tag_ids: list[IdInt] = Field(default_factory=list, max_length=100)
    remove_tag_ids: list[IdInt] = Field(default_factory=list, max_length=100)


class AdminPostBatchTaxonomyResponse(BaseModel):
    updated: int


class BatchApproveRequest(BaseModel):
    # Cap the batch so one request cannot touch an unbounded number of rows.
    ids: list[int] = Field(max_length=100)
    approved: bool = True


@router.post("/comments/batch-approve", response_model=AdminCommentBatchApproveResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_batch_approve_comments(
    request: Request,  # noqa: ARG001
    body: BatchApproveRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    # Superuser-only by design (test_role_tiers: "a non-superuser editor CANNOT
    # ... batch-approve"): bulk-approve touches many comments at once and is a
    # privileged bulk action, unlike the point moderation peers.
    _current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    return await admin_service.batch_approve_comments(db, body.ids, body.approved)


class BatchDeleteRequest(BaseModel):
    # Cap the batch so one request cannot touch an unbounded number of rows.
    ids: list[int] = Field(max_length=100)


@router.post("/posts/bulk/status", response_model=AdminPostBatchStatusResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_bulk_post_status(
    request: Request,  # noqa: ARG001
    body: BatchPostStatusRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Publish or draft up to 100 selected posts atomically."""
    try:
        result = await admin_service.bulk_set_post_status(db, body.ids, body.status, logger)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    slugs = list(
        (await db.execute(select(models.Post.slug).where(models.Post.id.in_(body.ids)).order_by(models.Post.slug)))
        .scalars()
        .all()
    )
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_POST_BULK_STATUS,
        f"{len(slugs)} posts {body.status}: {', '.join(slugs)}",
        {
            "status": body.status,
            "updated": result["updated"],
            "published": result["published"],
            "drafted": result["drafted"],
            "post_ids": body.ids,
            "slugs": slugs,
        },
    )
    return result


@router.post("/posts/bulk/taxonomy", response_model=AdminPostBatchTaxonomyResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_bulk_post_taxonomy(
    request: Request,  # noqa: ARG001
    body: BulkPostTaxonomyRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Set category and add/remove tags on up to 100 posts atomically."""
    try:
        result = await admin_service.bulk_update_post_taxonomy(
            db,
            body.ids,
            category_provided="category_id" in body.model_fields_set,
            category_id=body.category_id,
            add_tag_ids=body.add_tag_ids,
            remove_tag_ids=body.remove_tag_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    slugs = list(
        (await db.execute(select(models.Post.slug).where(models.Post.id.in_(body.ids)).order_by(models.Post.slug)))
        .scalars()
        .all()
    )
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_POST_BULK_TAXONOMY,
        f"{len(slugs)} posts taxonomy: {', '.join(slugs)}",
        {
            "updated": result["updated"],
            "category_provided": "category_id" in body.model_fields_set,
            "category_id": body.category_id,
            "add_tag_ids": body.add_tag_ids,
            "remove_tag_ids": body.remove_tag_ids,
            "post_ids": body.ids,
            "slugs": slugs,
        },
    )
    return result


@router.post("/comments/batch-delete", response_model=AdminCommentBatchDeleteResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_batch_delete_comments(
    request: Request,  # noqa: ARG001
    body: BatchDeleteRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Bulk-delete selected comments (own-user, spam cleanup)..

    Surviving replies are reparented consistently (admin_service.bulk_delete_comments)
    so the thread is never orphaned. Returns the number deleted.
    """
    try:
        deleted = await admin_service.bulk_delete_comments(db, body.ids)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"deleted": deleted}


# Password management
class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, description="New password must be at least 8 characters")


@router.delete("/comments/{comment_id}/flags", response_model=AdminCommentFlagsDismissResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def dismiss_comment_flags(
    request: Request,  # noqa: ARG001
    comment_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Clear all reader flags on a comment (moderator dismissed the reports)."""
    try:
        return await admin_service.dismiss_comment_flags(db, comment_id)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/password")
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def change_password(
    request: Request,  # noqa: ARG001
    body: PasswordChangeRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.change_password(db, current_user, body.current_password, body.new_password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_comment(
    request: Request,  # noqa: ARG001
    comment_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        await admin_service.delete_comment(db, comment_id)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


# Author-reply identity: the blog owner's replies to
# commenters carry this nickname — brand it per deployment via env, default to
# the site's product name. It is server-set, never client-supplied, so a
# commenter cannot spoof the author banner.
AUTHOR_REPLY_NICKNAME = os.getenv("AUTHOR_REPLY_NICKNAME", "X-Blog")


class AdminReplyRequest(BaseModel):
    """Body for POST /api/admin/comments/{id}/reply."""

    content: str = Field(min_length=1, max_length=5000)


@router.post("/comments/{comment_id}/reply", response_model=Comment, status_code=status.HTTP_201_CREATED)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_reply_comment(
    request: Request,
    comment_id: IdInt,
    body: AdminReplyRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Reply to a comment as the blog author.

    Lets the owner answer a commenter right from the moderation queue instead
    of publishing a whole post reply. The reply is an immediately-approved
    comment (the author needs no moderation) flagged ``is_author_reply`` so the
    public thread can render the "author" badge, and it fires the same
    notifications as an approved comment — the replied-to reader plus the
    thread's followers (``_notify_comment_approved``). Content width matches
    CommentBase; rendering sanitization stays where it is for every comment
    (render-time).
    """
    try:
        return await admin_service.reply_comment(
            db, comment_id, body.content, client_rate_key(request), AUTHOR_REPLY_NICKNAME
        )
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


# Runtime site settings: operator-controlled key/values.
# A persisted value wins over the env fallback read by the comment-create path;
# GET returns the effective value for display. Keys are whitelisted so clients
# can't enumerate or write arbitrary rows (404 for unknown keys).
class CommentBlockRuleCreate(BaseModel):
    """Admin body for adding a normalized keyword/domain block rule."""

    kind: Literal["keyword", "domain"]
    value: Annotated[NonNulStr, Field(min_length=1, max_length=300)]

    @model_validator(mode="after")
    def _normalize(self) -> CommentBlockRuleCreate:
        self.value = normalize_block_rule_value(self.kind, self.value)
        return self


class CommentBlockRule(BaseModel):
    """One persisted comment blocklist rule."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: Literal["keyword", "domain"]
    value: str
    created_at: datetime | None = None


class CommentBlockRuleListResponse(BaseModel):
    items: list[CommentBlockRule]
    total: int


class SettingRead(BaseModel):
    key: str
    value: str


class SettingUpdate(BaseModel):
    value: str


async def _effective_boolean_setting(db: AsyncSession, key: str, env_default: bool) -> bool:
    return await admin_service.boolean_setting(db, key, env_default)


@router.get("/comment-block-rules", response_model=CommentBlockRuleListResponse)
async def admin_list_comment_block_rules(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """List every comment spam block rule (admin only)."""
    rules = await comment_blocklist_service.list_rules(db)
    return CommentBlockRuleListResponse(items=rules, total=len(rules))


@router.get("/comment-block-rules/{rule_id}", response_model=CommentBlockRule)
async def admin_get_comment_block_rule(
    rule_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Read one comment spam block rule (admin only)."""
    rule = await comment_blocklist_service.get_rule(db, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="Block rule not found")
    return rule


@router.post(
    "/comment-block-rules",
    response_model=CommentBlockRule,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_create_comment_block_rule(
    request: Request,  # noqa: ARG001
    body: CommentBlockRuleCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Add a keyword/domain rule; duplicates 409, invalid values 422."""
    try:
        return await comment_blocklist_service.create_rule(db, body.kind, body.value)
    except AppException as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/comment-block-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_comment_block_rule(
    request: Request,  # noqa: ARG001
    rule_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Remove a comment spam block rule (admin only)."""
    if not await comment_blocklist_service.delete_rule(db, rule_id):
        raise HTTPException(status_code=404, detail="Block rule not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/settings/{key}", response_model=SettingRead)
async def get_site_setting_ep(
    key: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Read a runtime site setting (admin only). Unknown keys are 404."""
    if key not in KNOWN_BOOLEAN_SETTINGS:
        raise HTTPException(status_code=404, detail="Unknown setting")
    effective = await _effective_boolean_setting(db, key, AUTO_APPROVE_READER_COMMENTS)
    return SettingRead(key=key, value="true" if effective else "false")


@router.put("/settings/{key}", response_model=SettingRead)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def put_site_setting_ep(
    request: Request,  # noqa: ARG001
    key: str,
    body: SettingUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Persist a runtime site setting (admin only). Unknown keys / bad values 404/422."""
    if key not in KNOWN_BOOLEAN_SETTINGS:
        raise HTTPException(status_code=404, detail="Unknown setting")
    try:
        canonical = canonical_boolean_setting(key, body.value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    existing = await db.get(models.SiteSetting, key)
    previous = existing.value if existing is not None else None
    await admin_service.upsert_site_setting(db, key, canonical)
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_SITE_SETTING_UPDATE,
        key,
        {"key": key, "previous": previous, "value": canonical},
    )
    return SettingRead(key=key, value=canonical)


# ---------------------------------------------------------------------------
# Reader account moderation
# ---------------------------------------------------------------------------


class AdminReaderSummary(BaseModel):
    """One operator-facing reader row incl. moderation-relevant aggregates."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str | None = None
    is_active: bool = True
    created_at: datetime | None = None
    last_login_at: datetime | None = None
    comment_count: int = 0
    bookmark_count: int = 0


class AdminReaderStatusResponse(BaseModel):
    """Row returned by deactivate/activate so the UI can patch its list in place."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    is_active: bool
    last_login_at: datetime | None = None


class AdminReaderListResponse(BaseModel):
    """Paginated operator-facing reader list."""

    items: list[AdminReaderSummary]
    pagination: PaginationMeta


class AdminDigestSendResponse(BaseModel):
    """Operator summary returned by the weekly-digest trigger (send or preview)."""

    locked: bool = False
    dry_run: bool | None = None
    readers: int = 0
    subscribers: int = 0
    thread_subscribers: int = 0
    thread_comments: int | None = None
    emails_sent: int = 0
    posts: int = 0
    skipped: int = 0
    reason: str | None = None


@router.get("/readers", response_model=AdminReaderListResponse)
async def admin_list_readers(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    q: Annotated[NonNulStr | None, Query(description="Search email / display name")] = None,
):
    """List registered reader accounts with moderation aggregates (admin only).

    Any admin role (superuser or editor) may view readers — this is a
    moderation responsibility like the comment queue, not the superuser-only
    admin-users provisioning surface.
    """
    data = await admin_service.list_readers(db, page, limit, q)
    data["items"] = [AdminReaderSummary(**item) for item in data["items"]]
    return data


@router.post("/readers/{reader_id}/deactivate", response_model=AdminReaderStatusResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_deactivate_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Deactivate a reader account (admin only).

    Sets is_active=False and bumps token_version so every previously issued
    JWT dies immediately; the account can no longer sign in. Old tokens are
    rejected by get_current_reader and resolve to anonymous in optional-reader
    endpoints, so the trust-tier auto-approve path cannot be gamed
    through a deactivated account. Idempotent: an already-inactive reader is
    not re-bumped.
    """
    try:
        reader = await admin_service.deactivate_reader(db, reader_id)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    return AdminReaderStatusResponse(
        id=reader.id,
        email=reader.email,
        is_active=False,
        last_login_at=reader.last_login_at,
    )


@router.post("/readers/{reader_id}/activate", response_model=AdminReaderStatusResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_activate_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    """Reactivate a deactivated reader account (admin only).

    The account can sign in again; token_version stays bumped from the
    deactivation, so the reader must obtain a fresh token (old ones remain
    revoked).
    """
    try:
        reader = await admin_service.activate_reader(db, reader_id)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    return AdminReaderStatusResponse(
        id=reader.id,
        email=reader.email,
        is_active=True,
        last_login_at=reader.last_login_at,
    )


@router.post("/digests/send-weekly", response_model=AdminDigestSendResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_send_weekly_digest(
    request: Request,  # noqa: ARG001
    _current_user: Annotated[auth.User, Depends(get_current_superuser)],
    db: Annotated[AsyncSession, Depends(get_db)],
    dry_run: Annotated[
        bool, Query(description="Build + report without sending mail or stamping digest_sent_at")
    ] = False,
):
    """Trigger the weekly email digest job on demand.

    Emails every reader who opted into the weekly digest; superuser-only
    because it is a broadcast. ``?dry_run=true`` reports exactly who/what would
    go out without delivering anything — the operator and e2e/verification
    lever. Returned summary: readers, emails_sent, posts, skipped, reason.
    """
    from app.digest import send_weekly_digest

    return await send_weekly_digest(db, dry_run=dry_run)
