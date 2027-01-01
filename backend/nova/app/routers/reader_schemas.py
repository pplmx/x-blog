"""Pydantic request/response models for the reader router."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app import models, schemas
from app.core.config import ContentLanguage
from app.core.dates import parse_bound
from app.schemas import (
    BcryptPassword,
    IdInt,
    NonNulStr,
    ReaderProfile,
)

# RFC-5321-ish email shape; deliberately conservative and dependency-free
# (validated as a Field pattern so malformed input becomes the repo-standard
# 422 VALIDATION_ERROR envelope instead of a hand-rolled HTTPException).
# Uses \z (Rust-regex end-of-text anchor — Pydantic v2's engine — not Python
# $) so a trailing newline cannot sneak past the anchor. Shared with the
# anonymous comment write path via schemas.EMAIL_PATTERN.
_EMAIL_PATTERN = schemas.EMAIL_PATTERN


class ReaderTwoFactorEnableResponse(BaseModel):
    reader: ReaderProfile
    recovery_codes: list[str]


class ReaderRecoveryCodesResponse(BaseModel):
    recovery_codes: list[str]


class ReaderLogin2FA(BaseModel):
    """Second step of a 2FA login: the challenge token + a TOTP code.

    ``mfa_token`` is only ever issued by POST /login for a 2FA-enabled reader;
    ``code`` is the current 6-digit authenticator code. Together they prove
    "knows the password" (mfa_token = post-password grant) AND "possesses the
    authenticator" (code), so the real access token can be issued."""

    mfa_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)]
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)]


class TwoFactorSetupResponse(BaseModel):
    """Fresh setup material for a reader enabling TOTP 2FA.

    ``secret`` is the base32 seed (never exposed again after enable);
    ``otpauth_uri`` is the provisioning URI an authenticator app or QR encodes."""

    secret: str
    otpauth_uri: str


class TwoFactorEnable(BaseModel):
    """Turn 2FA ON: the current password AND a valid code.

    Requiring the password at enrollment (not just a live session) is what
    stops a session thief from registering their OWN authenticator and locking
    the owner out — a stolen session alone cannot enable a factor only the
    account owner can verify (security review MEDIUM)."""

    current_password: str = Field(min_length=1, max_length=72)
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)]


class TwoFactorDisable(BaseModel):
    """Turn 2FA back off: the current password AND a valid code.

    Both are required so neither a stolen session alone nor a stolen password
    alone can silently drop the second factor."""

    current_password: str = Field(min_length=1, max_length=72)
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)]


class ReaderRegister(BaseModel):
    email: Annotated[NonNulStr, Field(min_length=3, max_length=254, pattern=_EMAIL_PATTERN)]
    # bcrypt only hashes the first 72 bytes of a password; capping input at 72
    # keeps the effective credential equal to the stored credential (a longer
    # password would silently truncate). (security review)
    password: BcryptPassword = Field(min_length=8, max_length=72)
    display_name: Annotated[NonNulStr | None, Field(default=None, min_length=1, max_length=50)] = None

    @field_validator("display_name", mode="before")
    @classmethod
    def strip_display_name(cls, value: object) -> object:
        # Whitespace-only display_name passed min_length=1 (Pydantic counts raw
        # chars) and then rendered as a blank comment/feed author name
        # (the reader profile uses display_name as the comment/author nickname).
        # Strip before length validation so "   " becomes "" and fails the
        # same min_length=1 gate the rest of the name fields enforce.
        return schemas._strip_blank(value) if isinstance(value, str) else value


class ReaderLogin(BaseModel):
    email: Annotated[NonNulStr, Field(min_length=3, max_length=254, pattern=_EMAIL_PATTERN)]
    password: str = Field(min_length=1, max_length=72)


class BookmarkItem(BaseModel):
    """A bookmarked post as serialized to the reader's bookmark list.

    Mirrors the frontend ``Bookmark`` shape (useBookmarks.ts) so the cloud list
    and the localStorage list serialize identically and the client can merge
    them transparently. Carries the optional folder_id/folder_name so the client
    can render grouping. Deliberately omits full
    content/views/likes — a bookmark list is a navigation list, not a dump.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    slug: str
    excerpt: str | None = None
    cover_image: str | None = None
    created_at: datetime | None = None
    folder_id: int | None = None
    folder_name: str | None = None
    # Queue state: false = To-read, true = Done.
    done: bool = False
    category: schemas.Category | None = None
    tags: list[schemas.Tag] = []

    @classmethod
    def from_post(
        cls,
        post: models.Post,
        folder_id: int | None = None,
        folder_name: str | None = None,
        done: bool = False,
    ) -> BookmarkItem:
        """Build from a Post row (created_at is the post's, not the bookmark's).

        Category/tags are copied into the public schema shapes (the model rows
        carry ORM instances and would leak through from_attributes otherwise).
        """
        return cls(
            id=post.id,
            title=post.title,
            slug=post.slug,
            excerpt=post.excerpt,
            cover_image=post.cover_image,
            created_at=post.created_at,
            folder_id=folder_id,
            folder_name=folder_name,
            done=done,
            category=(schemas.Category.model_validate(post.category) if post.category else None),
            tags=[schemas.Tag.model_validate(t) for t in post.tags],
        )


class BookmarkListResponse(BaseModel):
    items: list[BookmarkItem]
    total: int
    page: int = 1
    limit: int = 100
    total_pages: int = 0


class BookmarkFolderItem(BaseModel):
    """A reader's bookmark folder with its saved-post count and visibility."""

    id: int
    name: str
    count: int = 0
    is_public: bool


class BookmarkFolderListResponse(BaseModel):
    items: list[BookmarkFolderItem]
    total: int


class FolderCreate(BaseModel):
    name: Annotated[NonNulStr, Field(min_length=1, max_length=50)]

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        # Whitespace-only name passed min_length=1 and was later stored as ""
        # by reader_service.create_bookmark_folder's strip (a blank folder in the list,
        # Strip at the boundary like every other name field so
        # "   " is rejected as 422 before it can reach storage.
        return schemas._strip_blank(value) if isinstance(value, str) else value


class FolderRename(BaseModel):
    name: Annotated[NonNulStr, Field(min_length=1, max_length=50)]

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return schemas._strip_blank(value) if isinstance(value, str) else value


class AssignFolder(BaseModel):
    # None clears the bookmark's folder.
    folder_id: IdInt | None = None


class FolderVisibility(BaseModel):
    is_public: bool


class BookmarkFolderResponse(BaseModel):
    id: int
    name: str
    is_public: bool


class AssignFolderResponse(BaseModel):
    post_id: int
    folder_id: int | None = None


class BookmarkDone(BaseModel):
    """Move a bookmark between To-read and Done."""

    done: bool


class BookmarkDoneResponse(BaseModel):
    post_id: int
    done: bool


class SavedSearchCreate(BaseModel):
    name: Annotated[NonNulStr, Field(min_length=1, max_length=60)]
    q: Annotated[NonNulStr, Field(min_length=1, max_length=200)]
    category: Annotated[NonNulStr, Field(max_length=50)] | None = None
    tag: Annotated[NonNulStr, Field(max_length=50)] | None = None
    series: Annotated[NonNulStr, Field(max_length=200)] | None = None
    author_id: IdInt | None = None
    language: ContentLanguage | None = None
    sort: Literal["relevance", "newest", "oldest", "views"] = "relevance"
    date_from: Annotated[NonNulStr, Field(max_length=40)] | None = None
    date_to: Annotated[NonNulStr, Field(max_length=40)] | None = None
    notify: bool = True

    @field_validator("name", "q", mode="before")
    @classmethod
    def strip_required(cls, value: object) -> object:
        return schemas._strip_blank(value) if isinstance(value, str) else value

    @field_validator("category", "tag", "series", "date_from", "date_to", mode="before")
    @classmethod
    def strip_optional(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @field_validator("date_from", "date_to")
    @classmethod
    def validate_date_bound(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            parse_bound(value)
        except Exception as exc:
            raise ValueError("Invalid date filter") from exc
        return value


class SavedSearchNotifyUpdate(BaseModel):
    notify: bool


class SavedSearchItem(BaseModel):
    id: int
    name: str
    q: str
    category: str | None = None
    tag: str | None = None
    series: str | None = None
    author_id: int | None = None
    language: str | None = None
    sort: str = "relevance"
    date_from: str | None = None
    date_to: str | None = None
    notify: bool = True
    created_at: datetime | None = None


class SavedSearchListResponse(BaseModel):
    items: list[SavedSearchItem]
    total: int


class SeriesProgressResponse(BaseModel):
    """A reader's progress through a series, derived from their history
    . ``next_slug`` is the first unread post in series order,
    or None when the series is fully read/empty.
    """

    series_slug: str
    series_title: str
    total: int = 0
    read_count: int = 0
    completed: bool = False
    read_post_ids: list[int] = []
    next_slug: str | None = None


class DataExportResponse(BaseModel):
    """A reader's portable data bundle (completed).

    Now covers every reader-owned dataset: profile, bookmarks, comments,
    history, likes, follows (category/tag/series),
    notification preferences, the durable inbox rows, saved searches, and
    push-subscription device summaries (endpoints + created_at only — never
    the cryptographic keys). Nothing cross-reader.
    """

    account: dict
    exported_at: str | None = None
    bookmarks: list[dict] = []
    comments: list[dict] = []
    history: list[dict] = []
    likes: list[dict] = []
    follows: dict = {}
    highlights: list[dict] = []
    comment_subscriptions: list[dict] = []
    blocks: list[dict] = []
    notification_prefs: dict | None = None
    notifications: list[dict] = []
    push_subscriptions: list[dict] = []
    saved_searches: list[dict] = []


class FollowedSeriesItem(BaseModel):
    """A series the reader follows (notify control + reading progress)."""

    id: int
    title: str
    slug: str
    description: str | None = None
    notify: bool
    progress: SeriesProgressResponse | None = None


class FollowedSeriesListResponse(BaseModel):
    items: list[FollowedSeriesItem]
    total: int


class SeriesFollowResponse(BaseModel):
    series_id: int
    series_slug: str
    following: bool
    notify: bool


class FollowedCategoryItem(BaseModel):
    """A category the reader follows."""

    id: int
    name: str
    notify: bool


class FollowedCategoryListResponse(BaseModel):
    items: list[FollowedCategoryItem]
    total: int


class CategoryFollowResponse(BaseModel):
    category_id: int
    category_name: str
    following: bool
    notify: bool


class CategoryFollowNotifyUpdate(BaseModel):
    """Body for toggling per-category new-post notifications."""

    notify: bool


class FollowedTagItem(BaseModel):
    """A tag the reader follows."""

    id: int
    name: str
    notify: bool


class FollowedTagListResponse(BaseModel):
    items: list[FollowedTagItem]
    total: int


class TagFollowResponse(BaseModel):
    tag_id: int
    tag_name: str
    following: bool
    notify: bool


class TagFollowNotifyUpdate(BaseModel):
    """Body for toggling per-tag new-post notifications."""

    notify: bool


class FollowedAuthorItem(BaseModel):
    """A writer the reader follows.

    Public identity only: the pen name + follow id + notify state. Never the
    login username (admin login is no-oracle).
    """

    author_id: int
    display_name: str
    notify: bool


class FollowedAuthorListResponse(BaseModel):
    items: list[FollowedAuthorItem]
    total: int


class AuthorFollowResponse(BaseModel):
    author_id: int
    display_name: str
    following: bool
    notify: bool


class AuthorFollowNotifyUpdate(BaseModel):
    """Body for toggling per-author new-post notifications."""

    notify: bool


class FollowedReaderItem(BaseModel):
    """A reader the reader follows.

    Public identity only, like the author-follow item: display name + avatar,
    never the email. ``display_name`` may be null (a reader who never set one)
    — the account page falls back to the anonymous label the profile shows."""

    reader_id: int
    display_name: str | None = None
    avatar_url: str | None = None
    notify: bool


class FollowedReaderListResponse(BaseModel):
    items: list[FollowedReaderItem]
    total: int


class ReaderFollowResponse(BaseModel):
    reader_id: int
    display_name: str | None = None
    following: bool
    notify: bool


class BlockedReaderItem(BaseModel):
    """A reader this reader has blocked.

    Public identity only, like the follow item: display name + avatar, never
    the email, plus when the block was placed (for the management list). The
    blocked reader is never told — this surface is only the blocker's own."""

    reader_id: int
    display_name: str | None = None
    avatar_url: str | None = None
    blocked_at: datetime | None = None


class BlockedReaderListResponse(BaseModel):
    items: list[BlockedReaderItem]
    total: int


class AddBookmarkResponse(BaseModel):
    post_id: int
    # True when the bookmark was newly created, False when it already existed
    # (idempotent re-put during merge). Lets the client skip a redundant sync.
    already_existed: bool


class SubscribedThreadItem(BaseModel):
    """A followed comment thread as serialized to the reader's account list.

    Same navigation-list shape as BookmarkItem (title/slug/cover/taxonomy,
    no full content dump) — the reader needs to identify and open the post,
    not re-read it here.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    slug: str
    excerpt: str | None = None
    cover_image: str | None = None
    category: schemas.Category | None = None
    tags: list[schemas.Tag] = []

    @classmethod
    def from_post(cls, post: models.Post) -> SubscribedThreadItem:
        return cls(
            id=post.id,
            title=post.title,
            slug=post.slug,
            excerpt=post.excerpt,
            cover_image=post.cover_image,
            category=(schemas.Category.model_validate(post.category) if post.category else None),
            tags=[schemas.Tag.model_validate(t) for t in post.tags],
        )


class SubscribedThreadListResponse(BaseModel):
    items: list[SubscribedThreadItem]
    total: int
    page: int = 1
    limit: int = 100
    total_pages: int = 0


class ReadingHistoryItem(BaseModel):
    """A viewed post as serialized to the reader's reading-history page.

    Navigation-list shape (post summary) plus the last ``viewed_at`` so the UI
    can render when the post was read. Omits the full body/views/likes — a
    history page is a jump-back list, like the bookmark list.
    """

    id: int
    title: str
    slug: str
    excerpt: str | None = None
    cover_image: str | None = None
    viewed_at: datetime
    category: schemas.Category | None = None
    tags: list[schemas.Tag] = []

    @classmethod
    def from_post(cls, post: models.Post, viewed_at: datetime) -> ReadingHistoryItem:
        return cls(
            id=post.id,
            title=post.title,
            slug=post.slug,
            excerpt=post.excerpt,
            cover_image=post.cover_image,
            viewed_at=viewed_at,
            category=(schemas.Category.model_validate(post.category) if post.category else None),
            tags=[schemas.Tag.model_validate(t) for t in post.tags],
        )


class ReadingHistoryListResponse(BaseModel):
    items: list[ReadingHistoryItem]
    total: int
    # Pagination metadata (mirrors ReaderCommentListResponse).
    page: int = 1
    limit: int = 20
    total_pages: int = 0


class RecordHistoryResponse(BaseModel):
    post_id: int
    # True when the history row already existed and only viewed_at refreshed
    # (idempotent upsert); the client can ignore it.
    already_existed: bool


class RecordHistoryRequest(BaseModel):
    """Optional body on the view-record endpoint.

    A plain view (no body) preserves the previously saved ``scroll_position``;
    the client sends an explicit value only when updating the reader's resume
    position. ``0`` is a valid offset (scrolled to the very top) and clears the
    saved position. Bounded so a misbehaving client cannot store absurd pixels.
    ``scroll_fraction`` is the cross-viewport resume
    position as a 0..1 fraction of the document height, saved alongside the
    pixel; bounded to the unit interval.
    """

    scroll_position: int | None = Field(default=None, ge=0, le=10_000_000)
    scroll_fraction: float | None = Field(default=None, ge=0, le=1)


class ReadingPositionResponse(BaseModel):
    """A reader's saved resume offset for a post (null fields when unsaved)."""

    post_id: int
    scroll_position: int | None = None
    scroll_fraction: float | None = None


class DayActivity(BaseModel):
    """One day's reads for the 52-week activity heatmap.

    ``date`` is the reader's local calendar date (ISO yyyy-mm-dd; UTC when no
    timezone was requested); ``count`` is how many publicly visible
    posts were read that day (0 days included so the heatmap renders without
    gaps).
    """

    date: str
    count: int


class ReadingStatsResponse(BaseModel):
    """A reader's reading summary derived from their history.

    Publicly-visible posts only — un-published posts neither leak nor count.
    ``recent`` mirrors the history-list item shape for continue-reading quick
    jumps. ``current_streak`` / ``longest_streak`` / ``activity`` power the
    gamification surface: the streak in consecutive active days —
    anchored to the reader's local calendar when a timezone was sent, UTC
    otherwise — and the last 52 weeks of per-day read counts.
    """

    total_posts: int = 0
    total_reading_minutes: int = 0
    last_viewed_at: datetime | None = None
    recent: list[ReadingHistoryItem] = []
    current_streak: int = 0
    longest_streak: int = 0
    activity: list[DayActivity] = []


class CategoryReadCount(BaseModel):
    """A category name plus how many distinct posts of it the reader has read
    (reading insights)."""

    name: str
    count: int


class ReadingInsightsResponse(BaseModel):
    """Aggregated reading insights for the signed-in reader.

    Complements the streak/heatmap (which show the calendar *shape* of reading)
    with the *content* shape: how much was read all-time and recently, and
    which categories dominate. Publicly-visible posts only — un-published posts
    neither leak nor count. One row per reader-post in ReadingHistory, so
    repeat visits on the same post count once.
    """

    grand_total: int = 0
    last_30_days: int = 0
    top_categories: list[CategoryReadCount] = []


class YearReviewNamedCount(BaseModel):
    name: str
    count: int


class YearReviewLanguageCount(BaseModel):
    language: str
    count: int


class YearReviewResponse(BaseModel):
    """A private calendar-year reading review for one signed-in reader."""

    year: int
    available_years: list[int] = []
    total_posts: int = 0
    total_reading_minutes: int = 0
    active_days: int = 0
    longest_streak: int = 0
    monthly_counts: list[int] = []
    top_categories: list[YearReviewNamedCount] = []
    top_tags: list[YearReviewNamedCount] = []
    top_languages: list[YearReviewLanguageCount] = []
    highlights_count: int = 0
    bookmarks_count: int = 0
    comments_count: int = 0


class MonthReviewResponse(BaseModel):
    """A private calendar-month reading review for one signed-in reader."""

    year: int
    month: int
    available_months: list[str] = []
    total_posts: int = 0
    total_reading_minutes: int = 0
    active_days: int = 0
    longest_streak: int = 0
    top_categories: list[YearReviewNamedCount] = []
    top_tags: list[YearReviewNamedCount] = []
    top_languages: list[YearReviewLanguageCount] = []
    highlights_count: int = 0
    bookmarks_count: int = 0
    comments_count: int = 0
    previous_total_posts: int = 0
    previous_total_reading_minutes: int = 0


class ReaderProfileUpdate(BaseModel):
    """Editable reader profile fields. Email is NOT editable here: it is the
    login identity, so it lives on its own verified flow
    (/me/email/request + /me/email/confirm) rather than a silent reassignment."""

    display_name: Annotated[NonNulStr | None, Field(default=None, min_length=1, max_length=50)] = None
    # Plain-text "about me"; None = no update, explicit null =
    # clear. Bounded so one request cannot bloat the account row unbounded.
    bio: Annotated[NonNulStr | None, Field(default=None, max_length=500)] = None
    # Opt-in publishing of the public "Liked posts" profile tab; explicit
    # true/false only (exclude_unset contract below).
    public_likes: bool | None = None
    # Opt-in publishing of the public "Saved posts" profile tab; explicit
    # true/false only (exclude_unset contract below).
    public_bookmarks: bool | None = None

    @field_validator("display_name", mode="before")
    @classmethod
    def strip_display_name(cls, value: object) -> object:
        # Same blank guard as registration: "   " must not become a stored
        # display_name that renders as a blank author name. None (no
        # update) passes through untouched — only non-None strings are stripped.
        return schemas._strip_blank(value) if isinstance(value, str) else value

    @field_validator("bio", mode="before")
    @classmethod
    def strip_bio(cls, value: object) -> object:
        # A whitespace-only bio is an empty bio: fold it to None (which under
        # exclude_unset still counts as an explicit clear on save).
        stripped = schemas._strip_blank(value) if isinstance(value, str) else value
        return stripped or None


class ReaderPasswordChange(BaseModel):
    """Password rotation: verify the current one, set a new one.

    new_password bounds mirror registration (bcrypt only hashes the first 72
    bytes — equality between effective and stored credential requires the same
    cap on both ends, security review)."""

    current_password: str = Field(min_length=1, max_length=72)
    new_password: BcryptPassword = Field(min_length=8, max_length=72)
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)] | None = None
    step_up_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)] | None = None


class ReaderEmailChangeRequest(BaseModel):
    """Start an email change: the new login address + the current password.

    The password proves control of the account now; ownership of the NEW
    address is proven separately by the emailed verification link
    . Same email shape/bounds as registration."""

    new_email: Annotated[NonNulStr, Field(min_length=3, max_length=254, pattern=_EMAIL_PATTERN)]
    current_password: str = Field(min_length=1, max_length=254)
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)] | None = None
    step_up_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)] | None = None

    @field_validator("new_email", mode="before")
    @classmethod
    def strip_new_email(cls, value: object) -> object:
        # Whitespace-only / padded input is normalized before pattern+length
        # validation (same blank guard as registration).
        return schemas._strip_blank(value) if isinstance(value, str) else value


class ReaderEmailChangeConfirm(BaseModel):
    token: Annotated[NonNulStr, Field(max_length=128)]


class ReaderPasswordChangeResponse(BaseModel):
    access_token: str | None = None
    token_type: str | None = None
    reader: ReaderProfile
    # A reset never bypasses an enabled second factor; the client should send
    # the reader to /login instead of treating this response as a session.
    two_factor_required: bool = False


class ReaderPasswordResetRequest(BaseModel):
    """Body for requesting a password-reset link (forgot-password).

    Only the email. The response is deliberately account-agnostic: the endpoint
    always returns the same success body whether or not the address maps to an
    account, so the endpoint is not an account-existence oracle (the register
    oracle hardening flagged)."""

    email: Annotated[NonNulStr, Field(min_length=3, max_length=254, pattern=_EMAIL_PATTERN)]


class ReaderPasswordResetConfirm(BaseModel):
    """Body for redeeming a password-reset token.

    ``new_password`` bounds mirror registration/rotation (bcrypt only hashes the
    first 72 bytes — equality between effective and stored credential requires
    the same cap on both ends, security review)."""

    token: str = Field(min_length=1, max_length=2048)
    new_password: BcryptPassword = Field(min_length=8, max_length=72)


class ReaderPushSubscriptionItem(BaseModel):
    """One push subscription bound to the reader (device management view).

    Deliberately excludes the encryption keys (p256dh/auth/endpoint-fragment)
    — the client only needs identity + age + new-post prefs to decide what to
    revoke or how to steer follows."""

    id: int
    endpoint: str
    created_at: datetime | None = None
    want_new_posts: bool = False
    new_post_category_id: IdInt | None = None


class ReaderPushSubscriptionUpdate(BaseModel):
    """New-post notification prefs for one of the reader's devices.

    Omitted fields are preserved (PATCH semantics); ``model_fields_set`` tells
    the route which values the caller actually supplied.
    """

    want_new_posts: bool = False
    new_post_category_id: IdInt | None = None


class ReaderPushSubscriptionListResponse(BaseModel):
    items: list[ReaderPushSubscriptionItem]
    total: int


class ReaderAccountDelete(BaseModel):
    """Body for reader self-service account deletion."""

    password: str
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)] | None = None
    step_up_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)] | None = None


class SeriesFollowNotifyUpdate(BaseModel):
    """Body for toggling per-series new-part push notifications."""

    notify: bool


class HistoryImportItem(BaseModel):
    """One device-local read to merge into the server history.

    ``slug`` identifies the post and ``viewed_at`` is the guest's read instant
    as naive UTC, preserved when newer than any server row.
    """

    slug: Annotated[NonNulStr, Field(min_length=1, max_length=200, description="public post slug")]
    viewed_at: datetime

    @field_validator("viewed_at", mode="after")
    @classmethod
    def _coerce_naive_utc(cls, value: datetime) -> datetime:
        normalized = schemas._normalize_naive_utc(value)
        assert normalized is not None
        return normalized


class HistoryImportRequest(BaseModel):
    """Device-local trail to merge. Capped so a misbehaving client
    cannot flood the reader's history in a single request."""

    items: list[HistoryImportItem] = Field(min_length=1, max_length=1000)


class HistoryImportResponse(BaseModel):
    """Counts of the records that merged vs. were skipped.

    ``imported`` counts every record whose post resolved and is now part of the
    reader's server history (added, or already present with the newer read
    instant kept — idempotent). ``skipped`` counts records whose slug is
    unknown or whose post is not publicly visible; those stay on the device and
    can be retried as-is.
    """

    imported: int = 0
    skipped: int = 0


class ReaderCommentItem(schemas.CommentPublic):
    """A reader's own comment, its moderation status, plus the post it was left
    on (for navigation). `status` is derived: approved / rejected (reviewed and
    declined) / pending (awaiting review)."""

    status: Literal["pending", "approved", "rejected"]
    post: schemas.CommentPostBrief | None = None


class ReaderCommentListResponse(BaseModel):
    items: list[ReaderCommentItem]
    total: int
    # Pagination metadata.
    page: int = 1
    limit: int = 20
    total_pages: int = 0


class ParticipatedDiscussionItem(BaseModel):
    """A publicly-visible thread the reader has participated in."""

    post: schemas.CommentPostBrief
    my_comment_count: int
    approved_comment_count: int
    last_activity_at: datetime | None = None
    subscribed: bool = False


class ParticipatedDiscussionListResponse(BaseModel):
    items: list[ParticipatedDiscussionItem]
    total: int
    page: int = 1
    limit: int = 20
    total_pages: int = 0


class ReaderCommentEdit(BaseModel):
    """Edit body for a reader's own comment."""

    # Mirror CommentBase's gate (min_length=1 after stripping) so a
    # whitespace-only edit cannot blank a comment body — the create path has
    # rejected it; the edit path must agree (deep-dive).
    content: Annotated[NonNulStr, Field(min_length=1, max_length=5000)]

    @field_validator("content", mode="before")
    @classmethod
    def strip_content(cls, value: object) -> object:
        return schemas._strip_blank(value) if isinstance(value, str) else value


class NotificationItem(BaseModel):
    """One durable reader notification (inbox). ``kind`` tags the source so the
    UI can render an icon/filter; ``read`` derives from read_at. ``url`` deep-links
    to the source post/comment."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    title: str
    body: str | None = None
    url: str | None = None
    read: bool = False
    created_at: datetime | None = None


class NotificationListResponse(BaseModel):
    items: list[NotificationItem]
    total: int
    unread: int
    page: int = 1
    limit: int = 20
    total_pages: int = 0


class NotificationClearReadResponse(BaseModel):
    deleted: int


class NotificationPrefs(BaseModel):
    """A reader's per-kind notification state; every field true = all on.

    Mirrors the ReaderNotificationPref row. Missing rows read as all-on for the
    push/inbox kinds, so a reader who never opened the preferences surface is
    unaffected. The email_* fields are the opt-in email channel: they default
    false — a missing row reads as no email at all.
    """

    new_post: bool
    reply: bool
    thread_comment: bool
    # @-mentions: durable inbox rows when an approved
    # comment names this reader's display name as @<name>.
    mention: bool
    # Reader-to-reader follow: durable inbox rows when
    # an approved comment by a reader the reader FOLLOWS lands.
    reader_comment: bool
    email_new_post: bool
    email_reply: bool
    email_thread_comment: bool
    # Email copy of @-mentions: offline delivery of the
    # most personal notification, off by default like the other email_* kinds.
    email_mention: bool
    # Recurring digest opt-in: one aggregated weekly email,
    # independent of the per-event toggles above.
    email_weekly_digest: bool
    # Recurring personal reading recap: one email per month summarizing the
    # reader's own previous-month reading activity.
    email_monthly_recap: bool
    # Optional content-language filter for the weekly digest (None = all).
    digest_language: Literal["zh", "en"] | None = None


class NotificationPrefUpdate(BaseModel):
    """Body for toggling one notification kind."""

    kind: str
    enabled: bool


class NotificationDigestLanguageUpdate(BaseModel):
    language: Literal["zh", "en"] | None = None


class ReaderLocaleUpdate(BaseModel):
    """Body for PUT /me/locale: the reader's notification-copy language.

    Only the two frontend locale codes are accepted; anything
    else is a 422 rather than a silently-stored unknown value.
    """

    locale: Literal["en", "zh"]
