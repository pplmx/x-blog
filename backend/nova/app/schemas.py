from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.parse import urlparse

if TYPE_CHECKING:
    from app.models import Post, ReaderHighlight

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import NoInspectionAvailable

from app.content.post_templates import (
    MAX_TEMPLATE_BODY_LEN,
    MAX_TEMPLATE_DESCRIPTION_LEN,
    MAX_TEMPLATE_NAME_LEN,
    MAX_TEMPLATE_SLUG_LEN,
    MAX_TEMPLATE_TAG_LEN,
    MAX_TEMPLATE_TAGS,
    MAX_TEMPLATE_TITLE_LEN,
    TEMPLATE_APPLY_FIELDS,
    TemplateApplyField,
    validate_markdown_body,
)
from app.core.config import ContentLanguage, default_content_language
from app.media.media_metadata import (
    MAX_ALT_TEXT_LENGTH,
    MAX_CAPTION_LENGTH,
    UploadDerivativeInfo,
    UploadImageMetadata,
    normalize_media_text,
)

# Bounded integer alias for path/query id + pagination params (deep-dive,
# Post/Comment id columns are 32-bit autoincrement integers;
# SQLite holds 64-bit but no real id ever exceeds 2^31-1. An unbounded
# `id: int` param accepted garbage like /api/posts/99999999999999999999/like
# (a valid Python int) then fed it into SQLAlchemy, where the DBAPI raised
# OverflowError/DataError -> an uncaught 500 on a public route (only the
# 15-digit cap on /posts/{slug} guarded it). Bounding at the schema turns
# oversized input into a clean 422, matching the codebase's "422 over
# uncaught 500" policy (cf. the max_length comments below). Also bounds
# page/limit so a huge page can't overflow the OFFSET arithmetic.
IdInt = Annotated[int, Field(ge=1, le=2_147_483_647)]
PageInt = Annotated[int, Field(ge=1, le=1_000_000)]


def _validate_bcrypt_password_bytes(value: str) -> str:
    """bcrypt only accepts up to 72 UTF-8 bytes; reject oversized new passwords."""
    if len(value.encode("utf-8")) > 72:
        raise ValueError("password must be at most 72 UTF-8 bytes")
    return value


BcryptPassword = Annotated[str, AfterValidator(_validate_bcrypt_password_bytes)]


def _reject_nul(value: object) -> object:
    """Reject NUL (0x00) bytes in any string that will reach a SQL bind.

    PostgreSQL/psycopg refuse to bind a string containing a NUL byte
    (``ValueError: A string literal cannot contain NUL (0x00) characters.``),
    so a client-supplied NUL in a bound string surfaced as an uncaught 500 on
    public endpoints (search q/category/tag, reader registration email) instead
    of the codebase's documented "422 over uncaught 500" boundary behavior
    . No legitimate input contains a NUL, so rejecting it is safe and
    matches the existing max_length == VARCHAR-width boundary convention.
    """
    if isinstance(value, str) and "\x00" in value:
        raise ValueError("must not contain NUL (0x00) characters")
    return value


# Reusable annotated alias: fastapi/pydantic run the AfterValidator for query
# params, path params, and body-string fields alike, so a single declaration
# guards every SQL-bound user string (see _reject_nul).
NonNulStr = Annotated[str, AfterValidator(_reject_nul)]


class MessageResponse(BaseModel):
    """Generic human-readable operation acknowledgement."""

    message: str


class NotificationReadAllResponse(BaseModel):
    """Count of notifications marked read by the bulk action."""

    updated: int


class UploadBatchDeleteResponse(BaseModel):
    """Count of uploads deleted by the bulk media action."""

    deleted: int


# Slug pattern: lowercase alphanumerics joined by single hyphens. Free-form
# slugs with spaces/&/CJK produce broken RSS/Atom/sitemap URLs and can never
# be matched by the public /posts/{slug_or_id} route.
SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_TRANSLATION_GROUP_KEY_PATTERN = re.compile(r"^[0-9a-f]{32}$")


def _validate_translation_group_key(value: str | None) -> str | None:
    if value is None:
        return None
    if _TRANSLATION_GROUP_KEY_PATTERN.fullmatch(value) is None:
        raise ValueError("Translation group key must be a 32-character lowercase hex key")
    return value


# A post slug uses the shared non-empty, NUL-free string shape; the extra
# length/pattern constraints live on the individual fields.
PostSlug = NonNulStr

# Shared email shape for every address the API accepts (reader registration and
# anonymous comment submission) so a malformed "email" can't be persisted and
# shown in the moderation queue. ReaderRegister used a module-local
# copy; the single constant keeps both writers in sync.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+\z"

_ALLOWED_COVER_SCHEMES = {"http", "https"}


def _strip_blank(value: str) -> str:
    """Trim surrounding whitespace; blank/whitespace-only input becomes a 422.

    ``min_length=1`` alone does not reject ``"   "`` — Pydantic counts the raw
    characters — so a whitespace-only title/name/nickname/body was persisted
    and surfaced as a blank card, an empty RSS/Atom ``<title>``/``<description>``
    (rss.py emits these unconditionally), or blank moderation-queue rows.
    Stripping *before* length validation makes whitespace-only equal "" and
    lets ``min_length=1`` reject it.
    """
    return value.strip()


def _normalize_naive_utc(value: datetime | None) -> datetime | None:
    """Coerce an aware datetime to the naive-UTC domain.

    Timestamps are stored/serialized as naive UTC (see app.core.dates.utc_now_naive).
    A caller can still send a zone-marked ISO (e.g. a date-picker's
    `toISOString()`); treat it as the same instant the author meant: convert
    to UTC and drop the tz so downstream ``publish_at`` comparisons against
    naive-UTC now can never raise aware-vs-naive TypeError, and storage is
    unambiguous regardless of the DB session timezone.
    """
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _validate_cover_image_url(value: str | None) -> str | None:
    """Reject dangerous cover_image URLs (e.g. javascript:) — issue #20.

    Allowed: empty string/None (clears the field), relative paths (the upload
    endpoint returns /static/uploads/...), and absolute http(s) URLs.
    """
    if value is None:
        return value
    # Reject protocol-relative URLs (//host/...) — urlparse yields scheme ""
    # so they'd slip past the scheme check and produce malformed sitemap image
    # URLs ({site_url}//host/...) while pointing the page at an external host.
    if value.startswith("//"):
        raise ValueError("cover_image must be an absolute http(s) URL or a /static/... path")
    parsed = urlparse(value)
    if parsed.scheme and parsed.scheme not in _ALLOWED_COVER_SCHEMES:
        raise ValueError("cover_image must be an absolute http(s) URL or a /static/... path")
    return value


class SiteInfoResponse(BaseModel):
    """Public site metadata the frontend needs before rendering forms."""

    default_post_language: ContentLanguage


class TagBase(BaseModel):
    # max_length 50 matches the Tag.name VARCHAR(50) column (issue #20 debt).
    # Without it, over-length input stores fine on SQLite but raises an
    # uncaught DataError -> 500 on PostgreSQL. min_length=1 (after stripping,
    # _strip_blank) rejects blank names.
    name: Annotated[NonNulStr, Field(min_length=1, max_length=50)]

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return _strip_blank(value) if isinstance(value, str) else value


class TagCreate(TagBase):
    pass


class Tag(TagBase):
    id: int
    post_count: int = 0
    model_config = ConfigDict(from_attributes=True)


class CategoryBase(BaseModel):
    # max_length 50 matches the Category.name VARCHAR(50) column.
    name: Annotated[NonNulStr, Field(min_length=1, max_length=50)]

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return _strip_blank(value) if isinstance(value, str) else value


class CategoryCreate(CategoryBase):
    pass


class Category(CategoryBase):
    id: int
    post_count: int = 0
    model_config = ConfigDict(from_attributes=True)


class TaxonomyMergeSummary(BaseModel):
    """Result of merging one duplicate tag/category into an existing target."""

    source_id: int
    source_name: str
    target_id: int
    target_name: str
    moved_posts: int
    deduplicated_posts: int
    moved_follows: int
    deduplicated_follows: int


class SeriesBrief(BaseModel):
    """Lightweight series reference embedded in post payloads (id + identity).

    Standalone (not a Series serialization) so a Post payload doesn't drag in
    the full series/post-list recursion.
    """

    id: int
    title: str
    slug: str
    model_config = ConfigDict(from_attributes=True)


class SeriesPublic(BaseModel):
    """Public series summary (list view): identity + visible post count."""

    id: int
    title: str
    slug: str
    description: str | None = None
    post_count: int = 0
    model_config = ConfigDict(from_attributes=True)


class SeriesDetail(SeriesPublic):
    """Public series detail: the series plus its ordered, visible posts."""

    posts: list[PostList] = []


class SeriesCreate(BaseModel):
    # max_length 200 matches the Series VARCHAR(200) title/slug columns.
    title: Annotated[NonNulStr, Field(min_length=1, max_length=200)]
    slug: Annotated[NonNulStr, Field(max_length=200, pattern=SLUG_PATTERN.pattern)]
    description: Annotated[NonNulStr | None, Field(default=None, max_length=2000)]

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, value: object) -> object:
        # Whitespace-only title passed min_length=1 (raw char count) and then
        # rendered as a blank series card/feed row — same gap as the
        # other title/name fields, this time on the create path.
        return _strip_blank(value) if isinstance(value, str) else value


class SeriesUpdate(BaseModel):
    title: Annotated[NonNulStr | None, Field(default=None, min_length=1, max_length=200)]
    slug: Annotated[NonNulStr | None, Field(default=None, max_length=200, pattern=SLUG_PATTERN.pattern)]
    description: Annotated[NonNulStr | None, Field(default=None, max_length=2000)]

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, value: object) -> object:
        # PATCH semantics: None = "don't touch"; a whitespace-only string is an
        # attempted blank-out and must 422 like create.
        return _strip_blank(value) if isinstance(value, str) else value

    @model_validator(mode="after")
    def reject_explicit_nulls(self):
        """Non-nullable series columns cannot be explicitly cleared via PATCH."""
        for field_name in ("title", "slug"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} must not be null")
        return self


class PublicTranslationLink(BaseModel):
    """A published language variant of the current post or page."""

    language: ContentLanguage
    slug: str
    title: str
    ai_assisted: bool = False


class PageLink(BaseModel):
    """Public page list row (footer/links): identity + language, no body."""

    slug: str
    title: str
    language: ContentLanguage = Field(default_factory=default_content_language)
    model_config = ConfigDict(from_attributes=True)


class PagePublic(PageLink):
    """Public page detail: rendered via the post markdown pipeline."""

    content: str
    updated_at: datetime | None = None
    translations: list[PublicTranslationLink] = []
    image_metadata: dict[str, UploadImageMetadata] = Field(default_factory=dict)
    model_config = ConfigDict(from_attributes=True)


class AdminPageTranslationItem(BaseModel):
    id: int
    title: str
    slug: str
    language: ContentLanguage
    status: Literal["draft", "published"]


class AdminPageRow(PageLink):
    """Admin pages-manager row: everything a manager needs to list/curate."""

    id: int
    published: bool
    translation_group_key: str | None = None
    translations: list[AdminPageTranslationItem] = []
    created_at: datetime | None = None
    updated_at: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class AdminPageDetail(AdminPageRow):
    """Admin page detail: the row plus the full markdown body for editing."""

    content: str = ""
    image_metadata: dict[str, UploadImageMetadata] = Field(default_factory=dict)
    model_config = ConfigDict(from_attributes=True)


class AdminPageIdResponse(BaseModel):
    """The id and content language result of page translation creation."""

    id: int
    language: ContentLanguage = Field(default_factory=default_content_language)


class PageImportPreview(BaseModel):
    """Validated draft page that a Markdown import will create."""

    title: str
    slug: str
    content: str
    status: Literal["draft"] = "draft"
    language: ContentLanguage = Field(default_factory=default_content_language)
    translation_group: str | None = None
    joins_existing_translation_group: bool = False


class PageRevisionSummary(BaseModel):
    """A lightweight row in a page version-history list."""

    id: int
    created_at: datetime
    title: str
    language: ContentLanguage = Field(default_factory=default_content_language)
    published: bool = False
    model_config = ConfigDict(from_attributes=True)


class PageRevisionDetail(BaseModel):
    """A full snapshot of a static page at a point in time."""

    id: int
    page_id: int
    created_at: datetime
    title: str
    slug: str
    language: ContentLanguage = Field(default_factory=default_content_language)
    content: str
    published: bool = False
    model_config = ConfigDict(from_attributes=True)


class PageRevisionDiffLine(BaseModel):
    """One line in a page revision diff, with its 1-based position per side."""

    kind: Literal["context", "add", "remove"]
    old_line: int | None = None
    new_line: int | None = None
    text: str


class PageRevisionDiff(BaseModel):
    """Bounded line diff from a saved page revision to the live page."""

    revision_id: int
    against_revision_id: int | None = None
    added: int
    removed: int
    truncated: bool = False
    lines: list[PageRevisionDiffLine]


class PagePreviewLinkResponse(BaseModel):
    """Admin-issued share link for a draft static page preview."""

    id: int
    token: str
    path: str
    expires_at: datetime


class PagePreviewLinkSummary(BaseModel):
    """An active static-page preview link shown in the manager list."""

    id: int
    created_at: datetime
    expires_at: datetime


class PagePreviewLinkListResponse(BaseModel):
    items: list[PagePreviewLinkSummary]


class PagePreviewLinkRevokeAllResponse(BaseModel):
    revoked: int


class AdminPageTranslationsResponse(BaseModel):
    translation_group_key: str | None = None
    translations: list[AdminPageTranslationItem] = []


class PageTranslationLinkRequest(BaseModel):
    target_page_id: int | None = Field(default=None, ge=1)
    target_slug: str | None = None

    @model_validator(mode="after")
    def exactly_one_target(self) -> PageTranslationLinkRequest:
        has_id = self.target_page_id is not None
        slug = self.target_slug.strip() if self.target_slug is not None else ""
        has_slug = bool(slug)
        if has_id == has_slug:
            raise ValueError("Provide exactly one of target_page_id or target_slug")
        if has_slug:
            self.target_slug = slug
        return self


class CreatePageTranslationDraftRequest(BaseModel):
    language: ContentLanguage | None = None


class PageCreate(BaseModel):
    # max_length matches the Page VARCHAR columns; slug follows the shared
    # lowercase-hyphen pattern so page URLs stay canonical and shareable.
    title: Annotated[NonNulStr, Field(min_length=1, max_length=200)]
    slug: Annotated[NonNulStr, Field(max_length=200, pattern=SLUG_PATTERN.pattern)]
    language: ContentLanguage = Field(default_factory=default_content_language)
    translation_group_key: str | None = None
    content: Annotated[NonNulStr, Field(default="")]
    published: bool = False

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, value: object) -> object:
        return _strip_blank(value) if isinstance(value, str) else value

    @field_validator("translation_group_key")
    @classmethod
    def validate_translation_group_key(cls, value: str | None) -> str | None:
        return _validate_translation_group_key(value)


class PageUpdate(BaseModel):
    title: Annotated[NonNulStr | None, Field(default=None, min_length=1, max_length=200)]
    slug: Annotated[NonNulStr | None, Field(default=None, max_length=200, pattern=SLUG_PATTERN.pattern)]
    language: ContentLanguage | None = None
    translation_group_key: str | None = None
    content: Annotated[NonNulStr | None, Field(default=None)]
    published: bool | None = None

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, value: object) -> object:
        return _strip_blank(value) if isinstance(value, str) else value

    @field_validator("translation_group_key")
    @classmethod
    def validate_translation_group_key(cls, value: str | None) -> str | None:
        return _validate_translation_group_key(value)

    @model_validator(mode="after")
    def reject_explicit_nulls(self):
        """Non-nullable page columns cannot be explicitly cleared via PATCH."""
        for field_name in ("title", "slug", "content", "published", "language"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} must not be null")
        return self


class PostBase(BaseModel):
    # max_length values match the Post VARCHAR columns (title/slug 200,
    # excerpt/cover_image 500) so PostgreSQL rejects over-length input with
    # 422 instead of an uncaught DataError -> 500. min_length=1 (after
    # stripping) rejects a blank title that would render a blank card and an
    # empty RSS/Atom channel title.
    title: Annotated[NonNulStr, Field(min_length=1, max_length=200)]
    slug: Annotated[PostSlug, Field(max_length=200, pattern=SLUG_PATTERN.pattern)]
    language: ContentLanguage = Field(default_factory=default_content_language)
    content: Annotated[NonNulStr, Field(...)]  # required markdown body
    excerpt: Annotated[NonNulStr | None, Field(default=None, max_length=500)]
    published: bool = False
    pinned: bool = False
    # Comments on/off for this post; existing comments stay
    # visible either way — only new comment creation is gated.
    comments_enabled: bool = True
    publish_at: datetime | None = None
    category_id: int | None = None
    series_id: int | None = None
    # Negative order would sort an episode ahead of its peers in the public
    # series detail (order_by series_order, id) — reject rather than persist
    # a wrong-visible-state edge. The update path guards with
    # ge=0; create must agree.
    series_order: int = Field(default=0, ge=0)
    cover_image: Annotated[NonNulStr | None, Field(default=None, max_length=500)]

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, value: object) -> object:
        return _strip_blank(value) if isinstance(value, str) else value

    @field_validator("publish_at")
    @classmethod
    def normalize_publish_at(cls, value: datetime | None) -> datetime | None:
        # Aware input (offset/Z) becomes the same absolute instant as naive UTC
        # (see _normalize_naive_utc); naive passes through untouched.
        return _normalize_naive_utc(value)


class PostCreate(PostBase):
    # Cap the tag list length and each name at the Tag.name width (String(50),
    # TagCreate.name max_length=50): an unbounded list lets one admin request
    # create arbitrary rows, and an over-length name would hit the PostgreSQL
    # VARCHAR overflow -> uncaught DataError 500. Strip/reject blank names too.
    tags: list[Annotated[NonNulStr, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]] = Field(
        default_factory=list, max_length=50
    )
    # The writing admin: defaults to the authenticated admin
    # at create; an editor may attribute to another admin via the UI.
    author_id: IdInt | None = None
    # Creating a translation draft: join the source post's translation group
    # (creating one if needed) while keeping a different content language.
    translation_of_id: int | None = Field(default=None, ge=1)

    @field_validator("cover_image")
    @classmethod
    def check_cover_image_scheme(cls, value: str | None) -> str | None:
        return _validate_cover_image_url(value)


class PostUpdate(BaseModel):
    title: Annotated[NonNulStr | None, Field(default=None, min_length=1, max_length=200)]
    # Same pattern as PostBase.slug so updates can't introduce broken
    # feed/sitemap URLs (issue debt #7). None = "don't update the field".
    slug: Annotated[PostSlug | None, Field(default=None, max_length=200, pattern=SLUG_PATTERN.pattern)]
    language: ContentLanguage | None = None
    content: NonNulStr | None = None
    excerpt: Annotated[NonNulStr | None, Field(default=None, max_length=500)]
    published: bool | None = None

    @field_validator("title", mode="before")
    @classmethod
    def strip_title(cls, value: object) -> object:
        # PostBase.title strings whitespace-only to a clean 422 at create; the
        # update path must enforce the same on edits, or an admin PATCH with
        # "   " would store a blank title (blank card / feed row). None (field
        # omitted) still means "don't update" — only strings are stripped.
        return _strip_blank(value) if isinstance(value, str) else value

    pinned: bool | None = None
    # Per-post comments toggle; None = "don't change".
    comments_enabled: bool | None = None
    publish_at: datetime | None = None
    category_id: int | None = None
    # series_id: int = assign/change, null = clear the series membership
    # (mirrors category_id semantics under model_dump(exclude_unset=True)).
    series_id: int | None = None
    # Author attribution: the admin user who owns the post.
    # None = "don't change" (the UI never sends null — authors aren't cleared).
    author_id: int | None = None
    # Negative order would sort an episode ahead of its peers in the public
    # series detail (order_by series_order, id) — reject rather than persist
    # a wrong-visible-state edge.
    series_order: int | None = Field(default=None, ge=0)
    cover_image: Annotated[NonNulStr | None, Field(default=None, max_length=500)]
    # Cap the replacement list at the same width as PostCreate.tags (deep-dive);
    # unknown ids are still validated in the post update write path.
    tag_ids: list[int] | None = Field(default=None, max_length=50)

    @field_validator("cover_image")
    @classmethod
    def check_cover_image_scheme(cls, value: str | None) -> str | None:
        return _validate_cover_image_url(value)

    @field_validator("publish_at")
    @classmethod
    def normalize_publish_at(cls, value: datetime | None) -> datetime | None:
        # None = "don't update the field" (exclude_unset contract); aware input
        # becomes the same absolute instant as naive UTC (see _normalize_naive_utc).
        return _normalize_naive_utc(value)


def _coalesce_null_zero(value: object) -> object:
    """Map a stray NULL to 0 for a read-side counter that declares `= 0`.

    Post.views/likes are nullable in the DB with only a Python-side default,
    so a raw-SQL/COPY import (the trigger) can land a genuine NULL
    row. The read schemas declare these non-NULL with a default, and FastAPI
    validates them on the way out, so such a row would 500 the whole feed
    (PostListResponse validation) instead of being readable. Coalescing at the
    boundary makes a stray NULL serialize as the documented default.
    """
    return 0 if value is None else value


def _coalesce_null_false(value: object) -> object:
    """Map a stray NULL to False for a read-side `pinned` field.

    Same raw-import NULL-parity discipline as ``_coalesce_null_zero`` (and the
    ORDER BY COALESCE in get_posts/get_adjacent_posts/admin list).
    Post.pinned is nullable with only a Python-side default, so a
    NULL-pinned row must read back as ``false``, never a validation 500.
    (``likes`` is numeric — though also nullable — and is handled by
    ``_coalesce_null_zero``.)
    """
    return False if value is None else value


# Read-side counters: declare the documented non-NULL contract for the JSON
# API while absorbing the stray NULL a raw import can plant (see helpers).
CounterInt = Annotated[int, BeforeValidator(_coalesce_null_zero)]
PinnedFlag = Annotated[bool, BeforeValidator(_coalesce_null_false)]
PublishedFlag = Annotated[bool, BeforeValidator(_coalesce_null_false)]


class Post(PostBase):
    id: int
    created_at: datetime
    updated_at: datetime
    # pinned/published: override PostBase fields — PostBase also backs the
    # create/update *input* schemas where a NULL must stay rejected; the read
    # side coalesces a raw-import NULL to False instead parity.
    pinned: PinnedFlag = False
    published: PublishedFlag = False
    views: CounterInt = 0
    likes: CounterInt = 0
    category: Category | None = None
    tags: list[Tag] = []
    series: SeriesBrief | None = None
    author: AuthorBrief | None = None
    image_metadata: dict[str, UploadImageMetadata] = Field(default_factory=dict)
    ai_assisted: bool = False
    model_config = ConfigDict(from_attributes=True)

    @field_validator("author", mode="before")
    @classmethod
    def no_author_without_pen_name(cls, value: object) -> object:
        if value is None or getattr(value, "display_name", None) is None:
            return None
        return value


class PostDetail(Post):
    """Public article detail: the post plus its published translations."""

    translations: list[PublicTranslationLink] = []
    # Supported content languages absent from a grouped post's published set.
    # Empty for standalone posts (no translation group) or complete groups.
    missing_translation_languages: list[ContentLanguage] = []
    helpful_count: int = 0
    unhelpful_count: int = 0


class PostFeedbackVote(BaseModel):
    """One anonymous helpfulness vote on a public post."""

    helpful: StrictBool


class PostFeedbackCounts(BaseModel):
    """Aggregate helpfulness counters returned to the reader."""

    helpful_count: int = 0
    unhelpful_count: int = 0


class TranslationPairPost(BaseModel):
    """Publicly-visible peer translation returned for side-by-side reading."""

    id: int
    title: str
    slug: str
    language: ContentLanguage
    content: str
    excerpt: str | None = None
    image_metadata: dict[str, UploadImageMetadata] = Field(default_factory=dict)
    updated_at: datetime | None = None
    ai_assisted: bool = False
    model_config = ConfigDict(from_attributes=True)


class PostTranslationPair(BaseModel):
    """A paired public translation for the current post (no private fields)."""

    post: TranslationPairPost


# CJK ranges (Han unified ideographs + extension A + compatibility) count as one
# "word" each — they carry a syllable per character and text has no spaces, so
# a whitespace split would otherwise collapse an entire Chinese post to ~1 word.
_CJK_RE = re.compile(r"[\u2e80-\u2eff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
# Markdown/punctuation chars stripped before word counting (kept in sync with
# the detail-page formula in posts/[slug].vue).
_MD_STRIP_RE = re.compile(r"[#*`\n]")


def reading_minutes(content: str | None) -> int:
    """Estimate reading time in minutes from Markdown content.

    CJK-aware: whitespace-separated tokens plus each CJK character count as one
    word (~200 wpm), so Chinese/Japanese posts without spaces are not collapsed
    to a 1-minute read. Mirrors the formula in `posts/[slug].vue` so list cards
    and the detail page agree on article length.
    """
    if not content:
        return 1
    text = _MD_STRIP_RE.sub(" ", content)
    tokens = text.split()
    # Words = non-CJK whitespace tokens + each CJK character (syllable-length).
    cjk_chars = sum(len(_CJK_RE.findall(t)) for t in tokens)
    non_cjk_words = sum(1 for t in tokens if not _CJK_RE.search(t))
    words = non_cjk_words + cjk_chars
    return max(1, round(words / 200))


class UploadPostRef(BaseModel):
    """A post whose content or cover_image references an uploaded image."""

    id: int
    title: str


class UploadImageResponse(BaseModel):
    """Result of uploading one image: canonical original plus available derivatives."""

    url: str
    width: int | None = None
    height: int | None = None
    derivatives: list[UploadDerivativeInfo] = Field(default_factory=list)


class MediaMetadata(BaseModel):
    """Alt text and caption metadata for one managed upload original."""

    url: str
    alt_text: str = ""
    caption: str = ""


class MediaMetadataUpdate(BaseModel):
    """Partial update of alt text and/or caption for one upload original.

    Omitted fields stay unchanged; trimmed plain text is bounded and rejects
    NUL/control characters. An explicit null clears the field.
    """

    alt_text: str | None = Field(default=None, max_length=MAX_ALT_TEXT_LENGTH)
    caption: str | None = Field(default=None, max_length=MAX_CAPTION_LENGTH)

    @field_validator("alt_text", "caption", mode="before")
    @classmethod
    def _normalize_media_text(cls, value: object, info: ValidationInfo) -> object:
        if value is None or not isinstance(value, str):
            return value
        field_name = info.field_name or "value"
        max_length = MAX_ALT_TEXT_LENGTH if field_name == "alt_text" else MAX_CAPTION_LENGTH
        return normalize_media_text(value, field=f"media {field_name}", max_length=max_length)


class UploadFileInfo(BaseModel):
    """One uploaded image in the admin media library.

    ``size`` is the original file's bytes; each derivative carries its own
    ``size`` and ``total_size`` is the original plus every stored derivative.
    ``available_widths``/``available_formats`` are sorted summaries derived from
    those derivatives (empty when the original has no variants). ``alt_text``
    and ``caption`` carry the stored media metadata (empty when unset).
    """

    url: str
    year: int
    month: int
    filename: str
    size: int
    total_size: int = 0
    width: int | None = None
    height: int | None = None
    available_widths: list[int] = Field(default_factory=list)
    available_formats: list[str] = Field(default_factory=list)
    derivatives: list[UploadDerivativeInfo] = Field(default_factory=list)
    uploaded_at: datetime
    referenced: bool
    referencing_posts: list[UploadPostRef] = []
    alt_text: str = ""
    caption: str = ""


class UploadListResponse(BaseModel):
    items: list[UploadFileInfo]
    pagination: PaginationMeta
    # Sum of every stored original and its derivatives across the whole media
    # library (uploads only) — independent of ``q`` and pagination.
    total_storage_bytes: int = 0


class UploadBatchDeleteRequest(BaseModel):
    """URLs to batch-delete (media library bulk delete)."""

    urls: list[str] = Field(default_factory=list, max_length=50)


class UploadCleanupResponse(BaseModel):
    """Result of deleting every unreferenced managed upload."""

    deleted: int


def _strip_optional_text(value: object) -> object:
    """Trim optional strings and fold whitespace-only input to None."""
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


class PostTemplateCreate(BaseModel):
    """Input for creating or replacing a reusable post template.

    Templates are Markdown scaffolding: they never carry a published flag and
    taxonomy defaults are natural-key names resolved against existing rows.
    """

    name: Annotated[NonNulStr, Field(min_length=1, max_length=MAX_TEMPLATE_NAME_LEN)]
    description: Annotated[NonNulStr | None, Field(default=None, max_length=MAX_TEMPLATE_DESCRIPTION_LEN)]
    title: Annotated[NonNulStr | None, Field(default=None, max_length=MAX_TEMPLATE_TITLE_LEN)]
    slug: Annotated[
        PostSlug | None,
        Field(default=None, max_length=MAX_TEMPLATE_SLUG_LEN, pattern=SLUG_PATTERN.pattern),
    ]
    body: Annotated[NonNulStr, Field(min_length=1, max_length=MAX_TEMPLATE_BODY_LEN)]
    category_name: Annotated[NonNulStr | None, Field(default=None, max_length=50)]
    tags: list[Annotated[NonNulStr, Field(min_length=1, max_length=MAX_TEMPLATE_TAG_LEN)]] = Field(
        default_factory=list, max_length=MAX_TEMPLATE_TAGS
    )
    series_slug: Annotated[
        NonNulStr | None,
        Field(default=None, max_length=MAX_TEMPLATE_SLUG_LEN, pattern=SLUG_PATTERN.pattern),
    ]

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("description", "title", "slug", "category_name", "series_slug", mode="before")
    @classmethod
    def strip_optional_fields(cls, value: object) -> object:
        return _strip_optional_text(value)

    @field_validator("tags", mode="before")
    @classmethod
    def strip_and_dedupe_tags(cls, value: object) -> object:
        if not isinstance(value, list):
            return value
        normalized: list[object] = []
        seen: set[str] = set()
        for item in value:
            if isinstance(item, str):
                stripped = item.strip()
                if not stripped:
                    raise ValueError("tags must not contain empty values")
                if stripped in seen:
                    continue
                seen.add(stripped)
                normalized.append(stripped)
            else:
                normalized.append(item)
        return normalized

    @field_validator("body")
    @classmethod
    def validate_body(cls, value: str) -> str:
        return validate_markdown_body(value)


class PostTemplateRead(BaseModel):
    """Serialized reusable post template (no publication state)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    title: str | None = None
    slug: str | None = None
    body: str
    category_name: str | None = None
    tags: list[str] = []
    series_slug: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PostTemplateApplyRequest(BaseModel):
    """Apply request: omit post_id to resolve new-post defaults; supply one to
    update an existing post, where ``fields`` is the explicit confirmation of
    exactly which template fields may replace existing values."""

    post_id: int | None = Field(default=None, ge=1)
    fields: list[TemplateApplyField] | None = Field(default=None, max_length=len(TEMPLATE_APPLY_FIELDS))

    @field_validator("fields")
    @classmethod
    def dedupe_fields(cls, value: list[TemplateApplyField] | None) -> list[TemplateApplyField] | None:
        if value is None:
            return None
        return list(dict.fromkeys(value))


class PostTemplateApplyResponse(BaseModel):
    """Resolved template values (new post) or applied values (existing post)."""

    template_id: int
    post_id: int | None = None
    applied_fields: list[TemplateApplyField] = []
    title: str | None = None
    slug: str | None = None
    body: str | None = None
    category_name: str | None = None
    category_id: int | None = None
    tags: list[str] = []
    tag_ids: list[int] = []
    series_slug: str | None = None
    series_id: int | None = None


class MediaArchiveRestoreResponse(BaseModel):
    """Per-file outcome counts for a portable media archive restore."""

    restored: int
    skipped: int
    total: int


class BackupRestoreCounts(BaseModel):
    """Per-entity created/updated/skipped counts for a JSON snapshot restore."""

    categories: int = 0
    tags: int = 0
    series: int = 0
    pages_created: int = 0
    pages_updated: int = 0
    redirects_created: int = 0
    redirects_updated: int = 0
    settings_restored: int = 0
    media_metadata_restored: int = 0
    block_rules_restored: int = 0
    templates_created: int = 0
    templates_updated: int = 0
    posts_created: int = 0
    posts_updated: int = 0
    comments_created: int = 0
    comments_skipped: int = 0
    webmentions_restored: int = 0
    webmention_outbox_restored: int = 0
    manifests_restored: int = 0
    ledger_entries_restored: int = 0


class BackupRestorePreviewResponse(BackupRestoreCounts):
    """Read-only restore preview: planned counts plus preservation warnings."""

    warnings: list[str]


class BackupSnapshot(BaseModel):
    """The portable ``x-blog-backup`` v2 JSON snapshot payload."""

    format: str
    version: int
    exported_at: str | None = None
    categories: list[dict] = Field(default_factory=list)
    tags: list[dict] = Field(default_factory=list)
    series: list[dict] = Field(default_factory=list)
    pages: list[dict] = Field(default_factory=list)
    slug_redirects: list[dict] = Field(default_factory=list)
    site_settings: list[dict] = Field(default_factory=list)
    media_metadata: list[dict] = Field(default_factory=list)
    comment_block_rules: list[dict] = Field(default_factory=list)
    post_templates: list[dict] = Field(default_factory=list)
    webmentions: list[dict] = Field(default_factory=list)
    webmention_outbox: list[dict] = Field(default_factory=list)
    post_manifests: list[dict] = Field(default_factory=list)
    publication_ledger: list[dict] = Field(default_factory=list)
    posts: list[dict] = Field(default_factory=list)


class BackupRestoreRequest(BackupSnapshot):
    """The ``x-blog-backup`` v2 snapshot (extra keys tolerated)."""


class AuthorBrief(BaseModel):
    """A post's author as shown publicly.

    Deliberately excludes the login username: admin login is no-oracle, so
    publishing the username would leak the first half of an admin credential.
    Only the public pen name (display_name) is exposed, and only when the
    operator chose one — an author without a pen name is absent from the
    public surface entirely.
    """

    id: int
    display_name: str
    # Public profile picture: a /static URL when a superuser set
    # one, else null. Unlike the bio — which stays off list payloads so the
    # text never repeats on every card — an avatar URL is one small string and
    # is exactly what a byline needs to render the writer's face, so it rides
    # on the slim per-post author too.
    avatar_url: str | None = None
    # Validated out of the ORM User row (post.author); Pydantic v2 does not
    # inherit the parent's from_attributes for nested models.
    model_config = ConfigDict(from_attributes=True)


class AuthorIndex(BaseModel):
    """A public writers-index row: pen name + how many
    published posts they have, so the /authors page can show contributors with
    substance (a writer with nothing live yet appears with a zero). The public
    "about this writer" bio rides here too so the index card can
    show a line of who the writer is."""

    id: int
    display_name: str
    post_count: int = 0
    bio: str | None = None
    avatar_url: str | None = None


class PostImportPreview(BaseModel):
    """Validated draft that a Markdown import will create."""

    title: str
    slug: str
    content: str
    category: str | None = None
    tags: list[str] = []
    series: str | None = None
    status: Literal["draft"] = "draft"
    language: ContentLanguage = Field(default_factory=default_content_language)
    translation_group: str | None = None
    joins_existing_translation_group: bool = False


class PostPreviewLinkResponse(BaseModel):
    """Admin-issued share link for a draft/scheduled post preview."""

    id: int
    token: str
    path: str
    expires_at: datetime


class PostPreviewLinkSummary(BaseModel):
    """An active preview link shown in the editor's lifecycle list."""

    id: int
    created_at: datetime
    expires_at: datetime


class PostPreviewLinkListResponse(BaseModel):
    items: list[PostPreviewLinkSummary]


class PostPreviewLinkRevokeAllResponse(BaseModel):
    revoked: int


def _resolve_reading_time(minutes: object, source: object) -> int | None:
    """Best-effort reading_time for direct serialization (never lazy-loads)."""
    if isinstance(minutes, int):
        return minutes
    if isinstance(source, dict):
        content = source.get("content")
    else:
        try:
            state = sa_inspect(source)
        except NoInspectionAvailable:
            state = None
        if state is not None and "content" in state.unloaded:
            return None
        content = getattr(source, "content", None)
    if isinstance(content, str):
        return reading_minutes(content)
    return None


class _PostReadingTimeProxy:
    """Attribute proxy supplying a computed reading_time during serialization."""

    __slots__ = ("_obj", "reading_time")

    def __init__(self, obj: object, reading_time: int) -> None:
        self._obj = obj
        self.reading_time = reading_time

    def __getattr__(self, name: str) -> object:
        return getattr(self._obj, name)


class PostList(BaseModel):
    id: int
    title: str
    slug: str
    language: ContentLanguage = Field(default_factory=default_content_language)
    excerpt: str | None
    snippet: str | None = None
    published: PublishedFlag
    # Read-side NULL coalescing (raw-import parity): Post.pinned is
    # nullable with only a Python-side default, so a raw-import NULL row must
    # read back as False — never fail this feed's serialization as a 500.
    pinned: PinnedFlag = False
    # Scheduled publication time: lets list cards date a post by when it went
    # live (publish_at ?? created_at) instead of its draft time.
    publish_at: datetime | None = None
    created_at: datetime
    views: CounterInt = 0
    likes: CounterInt = 0
    comment_count: int = 0
    reading_time: int = 1
    cover_image: str | None = None
    category: Category | None = None
    tags: list[Tag] = []
    series: SeriesBrief | None = None
    series_order: int = 0
    author: AuthorBrief | None = None
    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def _reading_time_fallback(cls, value: object) -> object:
        # Repository list paths set the transient reading_time; direct ORM
        # serialization (tests, ad-hoc callers) falls back to the persisted
        # reading_minutes column instead of silently emitting the default 1.
        if isinstance(value, dict):
            if value.get("reading_time") is None:
                minutes = _resolve_reading_time(value.get("reading_minutes"), value)
                if minutes is not None:
                    return {**value, "reading_time": minutes}
            return value
        if getattr(value, "reading_time", None) is None:
            minutes = _resolve_reading_time(getattr(value, "reading_minutes", None), value)
            if minutes is not None:
                return _PostReadingTimeProxy(value, minutes)
        return value

    @field_validator("author", mode="before")
    @classmethod
    def no_author_without_pen_name(cls, value: object) -> object:
        # A User row with no display_name is not a public author: don't emit an
        # AuthorBrief whose name would be null (and never leak the login
        # username).
        if value is None or getattr(value, "display_name", None) is None:
            return None
        return value


class PaginationMeta(BaseModel):
    total: int
    page: int
    limit: int
    total_pages: int


class AdminTaxonomyItem(BaseModel):
    """Admin taxonomy create/update response."""

    id: int
    name: str


class AdminTaxonomyListItem(AdminTaxonomyItem):
    """Admin taxonomy list row with post count."""

    post_count: int


class FollowsFeedItem(PostList):
    """A follows-feed post with a since-last-visit marker."""

    is_new: bool = False


class FollowedReaderUpdate(BaseModel):
    """A recent approved comment from a reader the caller follows."""

    comment_id: int
    post_id: int
    post_slug: str
    post_title: str
    reader_id: int | None = None
    display_name: str | None = None
    content_excerpt: str
    created_at: datetime | None = None
    is_new: bool = False


class FollowsFeedResponse(BaseModel):
    """Follow aggregation envelope: post feed + followed-reader updates."""

    items: list[FollowsFeedItem]
    pagination: PaginationMeta
    new_since: datetime | None = None
    reader_updates: list[FollowedReaderUpdate]


class FollowsFeedSeenResponse(BaseModel):
    """New follows-feed cursor after marking the current visit seen."""

    seen_at: datetime


class AuditLogEntry(BaseModel):
    """One persisted audit event (admin-only surface)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    actor_id: int | None = None
    actor_role: str | None = None
    action: str
    target_summary: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class AuditLogListResponse(BaseModel):
    items: list[AuditLogEntry]
    pagination: PaginationMeta


class AuditLogExportFilters(BaseModel):
    action: str | None = None
    actor_id: int | None = None
    target: str | None = None
    date_from: str | None = None
    date_to: str | None = None


class AuditLogExportResponse(BaseModel):
    schema_version: str
    exported_at: datetime
    filters: AuditLogExportFilters
    total: int
    returned: int
    truncated: bool
    items: list[AuditLogEntry]


RedirectKind = Literal["post", "series", "page"]


class SlugRedirectRead(BaseModel):
    """One slug redirect row, automatic or manual (admin-only surface)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: RedirectKind
    old_slug: str
    new_slug: str
    is_manual: bool
    enabled: bool
    created_at: datetime | None = None


class SlugRedirectListResponse(BaseModel):
    items: list[SlugRedirectRead]
    pagination: PaginationMeta


class SlugRedirectCreate(BaseModel):
    kind: RedirectKind
    old_slug: Annotated[NonNulStr, Field(min_length=1, max_length=200)]
    new_slug: Annotated[NonNulStr, Field(min_length=1, max_length=200)]
    enabled: bool = True


class SlugRedirectUpdate(BaseModel):
    kind: RedirectKind | None = None
    old_slug: Annotated[NonNulStr | None, Field(default=None, min_length=1, max_length=200)] = None
    new_slug: Annotated[NonNulStr | None, Field(default=None, min_length=1, max_length=200)] = None
    enabled: bool | None = None


class TrendingPost(PostList):
    """A public top-post by in-window views.

    PostList plus the sum of views within the trending window (default: last 7
    days) from ``post_views_daily``, so the home page can say 'N reads this
    week' instead of the all-time counter. get_trending_posts attaches it
    as a transient attribute on the ORM instance; it is required (no default)
    so serializing a plain Post as a TrendingPost fails loudly rather than
    emitting a wrong '0 reads this week'.
    """

    views_window: int


class PostListResponse(BaseModel):
    items: list[PostList]
    pagination: PaginationMeta


class AuthorArchive(BaseModel):
    """A public author as shown on their archive header.

    ``AuthorBrief`` stays slim for per-post lists (a bio on every card would
    bloat every feed); the person-shaped archive envelope is where the writer
    is introduced, so it carries the public "about this writer" bio. Same
    no-oracle posture as AuthorBrief: only the pen name + bio, never the login
    username.
    """

    id: int
    display_name: str
    bio: str | None = None
    avatar_url: str | None = None
    model_config = ConfigDict(from_attributes=True)


class AuthorPostsResponse(PostListResponse):
    """A public author's archive.

    Adds the author's identity on top of a plain post list so the archive page
    can title itself by pen name even when the writer has published no posts
    yet (the list itself is empty). ``author`` is always the resolved pen-name
    author — this endpoint 404s when there is no public author — and never
    carries the login username.
    """

    author: AuthorArchive


class PostRevisionSummary(BaseModel):
    """A lightweight row in the version-history list."""

    id: int
    created_at: datetime
    title: str
    language: ContentLanguage = Field(default_factory=default_content_language)
    published: PublishedFlag = False
    model_config = ConfigDict(from_attributes=True)


class PostRevisionDetail(BaseModel):
    """A full snapshot of a post at a point in time."""

    id: int
    post_id: int
    created_at: datetime
    title: str
    slug: str
    language: ContentLanguage = Field(default_factory=default_content_language)
    content: str
    excerpt: str | None = None
    cover_image: str | None = None
    category_id: int | None = None
    series_id: int | None = None
    series_order: int = 0
    publish_at: datetime | None = None
    pinned: PinnedFlag = False  # read-side raw-import NULL coalesce
    published: PublishedFlag = False
    model_config = ConfigDict(from_attributes=True)


class PostRevisionDiffLine(BaseModel):
    """One line in a revision diff, with its 1-based position per side."""

    kind: Literal["context", "add", "remove"]
    old_line: int | None = None
    new_line: int | None = None
    text: str


class PostRevisionDiff(BaseModel):
    """Bounded line diff from a saved revision to the current post.

    ``against_revision_id`` is None when the target is the live post; when
    supplied, the target is another saved revision of the same post. The
    payload carries only diff lines and counts, never unrelated post fields.
    """

    revision_id: int
    against_revision_id: int | None = None
    added: int
    removed: int
    truncated: bool = False
    lines: list[PostRevisionDiffLine]


PostUpdateField = Literal[
    "title",
    "content",
    "excerpt",
    "cover_image",
    "category",
    "series",
    "slug",
    "language",
    "pinned",
]


class PostUpdateEntry(BaseModel):
    """One publicly visible post update, reduced to non-sensitive signals."""

    updated_at: datetime
    changed_fields: list[PostUpdateField]
    content_added_lines: int = 0
    content_removed_lines: int = 0


class PostUpdateHistory(BaseModel):
    """Bounded public update history for a published post (newest first)."""

    slug: str
    updated_at: datetime | None = None
    entries: list[PostUpdateEntry]


class ArchiveEntry(BaseModel):
    """A single (year, month) bucket with its post count, for the archive index."""

    year: int
    month: int
    count: int


class AdjacentPosts(BaseModel):
    """Linear prev/next navigation for a post, in feed order.

    `previous` is the post immediately before the current one in the public
    feed (pinned desc, created_at desc); `next` is the one immediately after.
    Either may be None at the ends of the feed.
    """

    previous: PostList | None = None
    next: PostList | None = None


class CommentBase(BaseModel):
    # max_length values match the Comment VARCHAR columns (nickname 50,
    # email 100) so over-length input is rejected with 422 instead of an
    # uncaught DataError -> 500 on PostgreSQL. email is intentionally NOT here:
    # only CommentCreate requires it (anonymous submissions), while the read
    # schemas (Comment/CommentPublic) either carry it back from the DB row
    # (full Comment, nullable for readers) or drop it entirely (CommentPublic
    # drops PII). Keeps the schemas free of conflicting overrides.
    # min_length=1 (after stripping) rejects whitespace-only nickname/content —
    # a blank body would otherwise pass moderation toward the queue and
    # blank-nickname reader accounts were sign-up-able.
    nickname: Annotated[NonNulStr, Field(min_length=1, max_length=50)]
    # Bounded so the public, unauthenticated comment endpoint cannot bloat the DB
    # / response with unbounded bodies (security audit).
    content: Annotated[NonNulStr, Field(min_length=1, max_length=5000)]

    @field_validator("nickname", "content", mode="before")
    @classmethod
    def strip_comment_text(cls, value: object) -> object:
        return _strip_blank(value) if isinstance(value, str) else value


class CommentCreate(CommentBase):
    parent_id: IdInt | None = None
    # Optional quoted excerpt from the post body or the replied-to comment.
    # Plain text, length-bounded to match the VARCHAR column; whitespace-only
    # values are normalized to None instead of a blank quote block.
    quote: Annotated[NonNulStr | None, Field(default=None, max_length=300)] = None
    # Anonymous submissions must identify themselves; signed-in readers send an
    # empty placeholder (their identity is stamped from the JWT and this value
    # is ignored). Column width 100 matches the VARCHAR (no DataError on
    # PostgreSQL), and a non-empty address must be well-formed so garbage
    # doesn't reach the moderation queue — enforced by the validator
    # below, which still lets the signed-in "" placeholder through.
    email: Annotated[NonNulStr, Field(max_length=100)]
    # Guest reply-email consent: True means the commenter wants a
    # best-effort email when a reply to this comment is approved. Only honored
    # for ANONYMOUS comments — a signed-in reader's reply email is the
    # account-level per-kind pref, so this field is ignored when a
    # reader JWT stamps the row (the same rule as nickname/email).
    reply_notify_email: bool = False
    # Anti-spam honeypot: a hidden field real humans never see or fill, but
    # naive spam bots do. The frontend submits an empty string; any non-empty
    # value means the submitter is a bot, so the comment is rejected.
    website: str = ""

    @field_validator("website")
    @classmethod
    def check_honeypot(cls, value: str) -> str:
        if value:
            raise ValueError("Unexpected field")
        return value

    @field_validator("quote", mode="before")
    @classmethod
    def strip_quote(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @field_validator("email")
    @classmethod
    def check_email_shape_when_present(cls, value: str) -> str:
        # "" is the signed-in-reader placeholder; any non-empty address must
        # match the shared EMAIL_PATTERN. The pattern uses the Rust \z anchor
        # (Pydantic v2); translate to Python's \Z for this validator.
        if value and not re.fullmatch(EMAIL_PATTERN.replace(r"\z", r"\Z"), value):
            raise ValueError("email must be a valid email address or empty")
        return value


class Comment(CommentBase):
    id: int
    post_id: int
    parent_id: int | None = None
    quote: str | None = None
    # The column is nullable (reader-attributed comments and legacy imports
    # may omit it); declaring it non-null would 500 admin serialization.
    ip_address: str | None = None
    is_approved: bool = True
    # Author reply from the moderation queue: True when the
    # blog owner answered a commenter. Mirrored on CommentPublic so readers see
    # the author badge.
    is_author_reply: bool = False
    # Moderator-selected featured comment; mirrored on CommentPublic.
    is_featured: bool = False
    # Comment upvote count; mirrored on CommentPublic.
    likes: int = 0
    created_at: datetime
    # When the reader-author last edited this comment;
    # None = never edited.
    edited_at: datetime | None = None
    # Full row: reader-attributed comments store no free-text email (identity
    # is the account), anonymous comments keep theirs — nullable covers both.
    email: str | None = None
    # Reader-attributed identity (None for anonymous free-text commenters) —
    # mapped from the ORM comment.reader relationship.
    reader: CommentReaderProfile | None = None

    @field_validator("reader", mode="before")
    @classmethod
    def _map_reader(cls, reader):
        return comment_reader_profile(reader)

    @model_validator(mode="after")
    def _redact_reader_nickname(self):
        """Never expose a reader's account email as the public nickname.

        A reader-attributed comment without a display_name always serializes
        the deterministic non-PII ``reader-{id}`` handle.
        """
        if self.reader is not None and not self.reader.display_name:
            self.nickname = f"reader-{self.reader.id}"
        return self

    model_config = ConfigDict(from_attributes=True)


class ReaderProfile(BaseModel):
    """Public reader profile (never includes the password hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str | None = None
    # Short "about me": reader-written plain text shown on their public
    # profile page; None until they write one.
    bio: str | None = None
    avatar_url: str | None = None
    # Opt-in publishing of the public "Liked posts" profile tab — false by
    # default; a reader who likes being private stays so.
    public_likes: bool = False
    # Opt-in publishing of the public "Saved posts" profile tab — false by default, same privacy stance as public_likes.
    public_bookmarks: bool = False
    # Reader-owned 2FA flag: whether login demands a TOTP
    # second step. Exposed on the authenticated /me envelope only (the public
    # profile never carries it) so /account can render the state; the TOTP
    # secret itself is never serialized anywhere.
    two_factor_enabled: bool = False
    created_at: datetime | None = None


class ReaderLoginResponse(BaseModel):
    """Reader login result.

    The happy path carries ``access_token`` + ``reader``. When the reader has
    TOTP 2FA enabled login carries NEITHER — only
    ``two_factor_required`` and the short-lived single-purpose ``mfa_token``
    that unlocks POST /login/2fa, where the code is exchanged for the real
    session. The extra optional fields are additive, so existing clients keep
    working unchanged on the single-step path.
    """

    access_token: str | None = None
    token_type: str | None = None
    reader: ReaderProfile | None = None
    two_factor_required: bool = False
    mfa_token: str | None = None
    # Which second-factor methods the reader can complete after the password
    # step. Additive fields; older clients ignore them.
    totp_available: bool = False
    passkey_available: bool = False


class CommentReaderProfile(BaseModel):
    """Public reader identity attached to an attributed comment.

    Deliberately NO email — a comment's reader_id is verified (stamped from the
    reader JWT), but the account email is PII and must not ride a public
    comment list. display_name is the author-controlled, reader-facing handle;
    avatar_url is the reader's public profile picture.
    """

    id: int
    display_name: str | None = None
    avatar_url: str | None = None


class CommentPostBrief(BaseModel):
    """Minimal post context for a comment-history item (navigation only)."""

    id: int
    title: str
    slug: str


def comment_reader_profile(reader) -> CommentReaderProfile | None:
    """Map a comment `reader` (ORM ReaderAccount | dict | None) to the profile.

    Shared by the Comment and CommentPublic schemas so a reader-attributed
    comment serializes the same profile shape wherever it appears. Accepts
    both an ORM row and an already-validated dict (the history endpoint
    re-validates via model_dump round-trip).
    """
    if reader is None:
        return None
    if isinstance(reader, dict):
        if reader.get("is_active") is False:
            return None
        id_: int | None = reader.get("id") if isinstance(reader.get("id"), int) else None
        display_name = reader.get("display_name")
        avatar_url = reader.get("avatar_url")
        if id_ is None:
            return None
        return CommentReaderProfile(id=id_, display_name=display_name, avatar_url=avatar_url)
    if getattr(reader, "is_active", True) is False:
        return None
    return CommentReaderProfile(id=reader.id, display_name=reader.display_name, avatar_url=reader.avatar_url)


class CommentPublic(CommentBase):
    """Public-facing comment that omits PII (ip_address, email).

    The unauthenticated list endpoint returns this instead of the full
    ``Comment`` so a visitor cannot enumerate commenters' stored IP addresses
    or email addresses (both are collected for moderation/rate-limiting only).
    ``CommentBase`` still carries email for the write path (required on create);
    this schema drops it from the read response by re-declaring only the
    moderator-safe fields.
    """

    id: int
    post_id: int
    parent_id: int | None = None
    # Optional plain-text quoted excerpt (post body or parent comment).
    quote: str | None = None
    is_approved: bool = True
    # Author reply from the moderation queue — drives the
    # reader-facing "author" badge. Not PII, safe on the public list.
    is_author_reply: bool = False
    # Moderator-selected featured comment: drives the public badge and
    # featured-first ordering. Not PII.
    is_featured: bool = False
    # Comment upvote count: harmless on the public list,
    # unlike the PII fields dropped from this schema.
    likes: int = 0
    created_at: datetime
    # When the reader-author last edited this comment;
    # None = never edited. Not PII, safe on the public list.
    edited_at: datetime | None = None
    # email is not declared at all: the public schema must never read/load the
    # stored address (PII), and ip_address is likewise absent. Reader-attributed
    # comments store no free-text email (the account email is PII and stays off
    # this schema).
    # Reader-attributed identity (None for anonymous free-text commenters) —
    # mapped from the ORM comment.reader relationship.
    reader: CommentReaderProfile | None = None

    @field_validator("reader", mode="before")
    @classmethod
    def _map_reader(cls, reader):
        return comment_reader_profile(reader)

    @model_validator(mode="after")
    def _redact_reader_nickname(self):
        """Same PII guard as Comment._redact_reader_nickname."""
        if self.reader is not None and not self.reader.display_name:
            self.nickname = f"reader-{self.reader.id}"
        return self

    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Reader passage highlights: a signed-in reader
# saves an exact passage from a post, optionally with a short private note.
# ---------------------------------------------------------------------------


class ReaderHighlightCreate(BaseModel):
    post_id: IdInt
    # min_length=1 alone does not reject "   " (Pydantic counts raw chars):
    # strip before length validation (same _strip_blank guard as titles/bodies,
    # deep-dive) so whitespace-only text is a 422, not a blank
    # highlight saved after the router's .strip().
    text: Annotated[NonNulStr, Field(min_length=1, max_length=300)]
    note: Annotated[NonNulStr | None, Field(default=None, max_length=1000)]

    @field_validator("text", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return _strip_blank(value) if isinstance(value, str) else value


class ReaderHighlightUpdate(BaseModel):
    note: Annotated[NonNulStr | None, Field(default=None, max_length=1000)]
    # None means "not provided" (exclude_unset discipline on PATCH); explicit
    # true/false toggles the anonymous share page.
    is_public: bool | None = None


class ReaderHighlightPost(BaseModel):
    id: int
    slug: str
    title: str


class ReaderHighlightItem(BaseModel):
    id: int
    post_id: int
    text: str
    note: str | None = None
    is_public: bool = False
    created_at: datetime | None = None
    post: ReaderHighlightPost | None = None

    @classmethod
    def from_highlight(cls, hl: ReaderHighlight, post: Post | None) -> ReaderHighlightItem:
        """Build the response item from a ReaderHighlight ORM row and its Post.

        The repo returns ``(ReaderHighlight, Post | None)`` tuples so the list
        endpoint can emit the post's current title/slug for deep-linking without
        an N+1 (the join is done in the one query).
        """
        return cls(
            id=hl.id,
            post_id=hl.post_id,
            text=hl.text,
            note=hl.note,
            is_public=hl.is_public,
            created_at=hl.created_at,
            post=ReaderHighlightPost(id=post.id, slug=post.slug, title=post.title) if post else None,
        )


class PublicHighlightReader(BaseModel):
    """Public sharer identity for a shared highlight (never email or notes)."""

    id: int
    display_name: str | None = None
    avatar_url: str | None = None


class PublicReaderHighlight(BaseModel):
    """Anonymous read-only highlight payload; deliberately excludes ``note``."""

    id: int
    text: str
    created_at: datetime | None = None
    post: ReaderHighlightPost
    reader: PublicHighlightReader


class ReaderHighlightListResponse(BaseModel):
    items: list[ReaderHighlightItem]
    total: int
    page: int
    limit: int
    total_pages: int


# ---------------------------------------------------------------------------
# Admin content-health audit
# ---------------------------------------------------------------------------


class BlogStatsResponse(BaseModel):
    """Blog statistics response model.

    Public endpoint (``/api/stats``) returns only public-surface counts: drafts,
    scheduled posts, unapproved comments and their counters are excluded from
    every total. The admin dashboard reads the unfiltered aggregates from
    ``/api/admin/stats/blog`` using this same shape.
    """

    total_posts: int
    published_posts: int
    # On the public endpoint scheduled_posts is always 0 (existence/count of
    # scheduled posts is private). The admin endpoint reports the real count.
    scheduled_posts: int
    total_categories: int
    total_tags: int
    total_comments: int
    total_views: int
    total_likes: int


class ContentHealthSummary(BaseModel):
    """Exact counts per defect class; finding lists are capped separately."""

    broken_links: int
    missing_media: int
    missing_alt_text: int
    unreferenced_uploads: int
    stale_drafts: int
    stale_page_drafts: int
    invalid_redirects: int
    total: int


class ContentHealthLimits(BaseModel):
    """The bounds that shaped this report (documented in docs/content-health.md)."""

    finding_limit: int
    stale_draft_days: int


class ContentHealthBrokenLink(BaseModel):
    """A same-origin post/page/series link whose target is missing or hidden."""

    source_kind: Literal["post", "page"]
    source_id: int
    source_title: str
    source_slug: str
    target: str
    reason: Literal["missing", "unpublished"]


class ContentHealthMissingMedia(BaseModel):
    """A referenced upload URL whose file is absent from static/uploads."""

    source_kind: Literal["post", "page"]
    source_id: int
    source_title: str
    source_slug: str
    url: str


class ContentHealthMissingAlt(BaseModel):
    """A rendered Markdown image with an empty/missing alt attribute."""

    source_kind: Literal["post", "page"]
    source_id: int
    source_title: str
    source_slug: str
    src: str


class ContentHealthUnreferencedUpload(BaseModel):
    """An uploaded file on disk not referenced by any post/page content or cover."""

    url: str
    filename: str


class ContentHealthStaleDraft(BaseModel):
    """An unpublished post untouched for longer than the stale-draft threshold."""

    post_id: int
    title: str
    slug: str
    last_updated_at: datetime
    age_days: int


class ContentHealthStalePageDraft(BaseModel):
    """An unpublished page untouched for longer than the stale-draft threshold."""

    page_id: int
    title: str
    slug: str
    last_updated_at: datetime
    age_days: int


class ContentHealthInvalidRedirect(BaseModel):
    """A SlugRedirect row with a missing/hidden target or an inconsistent chain."""

    id: int
    kind: str
    old_slug: str
    new_slug: str
    target: str
    reason: Literal["self_loop", "shadowed", "chain", "target_missing", "target_unpublished"]
    target_id: int | None = None


class ContentHealthReport(BaseModel):
    """Admin-only content health audit report (bounded finding lists)."""

    summary: ContentHealthSummary
    limits: ContentHealthLimits
    broken_links: list[ContentHealthBrokenLink]
    missing_media: list[ContentHealthMissingMedia]
    missing_alt_text: list[ContentHealthMissingAlt]
    unreferenced_uploads: list[ContentHealthUnreferencedUpload]
    stale_drafts: list[ContentHealthStaleDraft]
    stale_page_drafts: list[ContentHealthStalePageDraft]
    invalid_redirects: list[ContentHealthInvalidRedirect]
