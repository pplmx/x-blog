"""Pydantic request/response models for the admin router."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.content.comment_blocklist import normalize_block_rule_value
from app.core.config import ContentLanguage, default_content_language
from app.schemas import (
    BcryptPassword,
    IdInt,
    NonNulStr,
    PaginationMeta,
    UploadImageMetadata,
)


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
    totp_available: bool = False
    passkey_available: bool = False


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
    password: BcryptPassword = Field(min_length=8, max_length=72, description="Password must be at least 8 characters")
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

    # max_length 50 matches Category/Tag.name VARCHAR(50); strip + min_length
    # rejects blank names with 422 instead of misreporting a duplicate 409.
    name: Annotated[NonNulStr, Field(min_length=1, max_length=50)]

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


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
    ai_assisted: bool = False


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
    ai_assisted: bool = False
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
    is_featured: bool = False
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


class BatchDeleteRequest(BaseModel):
    # Cap the batch so one request cannot touch an unbounded number of rows.
    ids: list[int] = Field(max_length=100)


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: BcryptPassword = Field(
        min_length=8,
        max_length=72,
        description="New password must be at least 8 characters",
    )
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)] | None = None
    step_up_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)] | None = None


class CommentFeatureRequest(BaseModel):
    """Body for PATCH /api/admin/comments/{id}/feature."""

    featured: bool


class AdminReplyRequest(BaseModel):
    """Body for POST /api/admin/comments/{id}/reply."""

    content: Annotated[NonNulStr, Field(min_length=1, max_length=5000)]

    @field_validator("content", mode="before")
    @classmethod
    def strip_content(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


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
