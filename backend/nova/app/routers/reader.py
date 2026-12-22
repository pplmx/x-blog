"""Reader account endpoints: self-registration, login, current profile.

Reader accounts are the identity layer for cloud-synced bookmarks. They are
deliberately separate from admin ``User`` accounts — both
in table (``reader_accounts``) and in JWT audience (``aud=x-blog-reader``) —
so a self-registering reader can never hold a credential that reaches admin
endpoints (enforced in auth.get_current_user / get_current_reader).
"""

from __future__ import annotations

from datetime import datetime, tzinfo
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models, schemas
from app.core.config import ContentLanguage, settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.pagination import pagination_dict
from app.infra import emailer  # noqa: F401 — re-exported so tests can monkeypatch app.routers.reader.emailer
from app.infra.limiter import RATE_LIMIT_AUTH, RATE_LIMIT_EXPORT, RATE_LIMIT_REGISTER, RATE_LIMIT_WRITE, limiter
from app.media.image_validation import MAX_SIZE
from app.schemas import (
    IdInt,
    MessageResponse,
    NonNulStr,
    NotificationReadAllResponse,
    PageInt,
    ReaderLoginResponse,
    ReaderProfile,
)
from app.services import comment_blocklist
from app.services import passkeys as passkey_service
from app.services import reader as reader_service
from app.services.avatar_storage import delete_avatar_file
from app.services.comments import _notify_comment_approved

# Reader avatar storage lives in a dedicated static/avatars/ namespace, NOT the
# admin media library's static/uploads/: the admin media
# listing walks static/uploads/ only, so a reader's profile picture must not
# appear in or collide with the author's uploaded post images. Owned here and
# passed to the reader service so tests can point it at a temp dir.
AVATAR_DIR = Path(__file__).parent.parent.parent / "static" / "avatars"

router = APIRouter(prefix="/api/reader", tags=["reader"])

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
    password: str = Field(min_length=8, max_length=72)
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
    folder_id: int | None = None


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


def _saved_search_item(row: models.ReaderSavedSearch) -> SavedSearchItem:
    return SavedSearchItem(
        id=row.id,
        name=row.name,
        q=row.q,
        category=row.category,
        tag=row.tag,
        series=row.series,
        author_id=row.author_id,
        language=row.language,
        sort=row.sort,
        date_from=row.date_from,
        date_to=row.date_to,
        notify=row.notify,
        created_at=row.created_at,
    )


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
    notification_prefs: dict | None = None
    notifications: list[dict] = []
    push_subscriptions: list[dict] = []
    saved_searches: list[dict] = []


class FollowedSeriesItem(BaseModel):
    """A series the reader follows (notify control)."""

    id: int
    title: str
    slug: str
    description: str | None = None
    notify: bool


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
    total_pages: int = 1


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


def _parse_timezone(tz: str | None) -> tzinfo | None:
    if not tz:
        return None
    try:
        return ZoneInfo(tz)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(status_code=422, detail="Unknown timezone") from exc


# A valid bcrypt hash of a random throwaway password, at the same cost as a
# real account hash. When the email is unknown we still run bcrypt against this
# so the login endpoint's response *timing* does not reveal whether an email
# exists (unknown email must not short-circuit faster than a wrong password).
_FAKE_BCRYPT_HASH = "$2b$12$K7LqkVaQ1OiOsahF1P17/uM5UQi7QkS5d8ZqS3mDzW0yPj2k9VxG"


async def _authenticate_reader(db: AsyncSession, email: str, password: str) -> auth.ReaderAccount | None:
    """Return the reader account for valid credentials, else None.

    Runs bcrypt against a dummy hash for unknown emails so timing does not
    leak account existence (login is reusable abuse surface even though
    registration is an existence oracle with a stricter rate limit).
    """
    reader = (
        await db.execute(select(auth.ReaderAccount).where(func.lower(auth.ReaderAccount.email) == email.lower()))
    ).scalar_one_or_none()
    if not reader:
        auth.verify_password(password, _FAKE_BCRYPT_HASH)
        return None
    if not auth.verify_password(password, reader.password):
        return None
    return reader


def _reject_inactive(reader: auth.ReaderAccount) -> None:
    """Block a deactivated reader from signing in.

    The trust tier auto-approves verified readers' comments, so an
    operator-deactivated account must not be able to mint a fresh session at
    all — the 403 mirrors get_current_reader's rejection of their old tokens.
    """
    if reader.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account deactivated",
        )


@router.post("/register", response_model=ReaderLoginResponse, status_code=201)
@limiter.limit(f"{RATE_LIMIT_REGISTER}/minute")
async def register(
    request: Request,  # noqa: ARG001
    payload: ReaderRegister,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a reader account and return a reader-scoped JWT (auto-login).

    Registration is rate-limited by a dedicated (stricter) per-IP bucket than
    login, since open signup is the classic spam/abuse surface.
    """
    # Normalize to lowercase so the case-sensitive unique index on `email` is
    # effectively case-insensitive: "Reader@X.com" and "reader@x.com" must not
    # be two accounts, and login (which compares with func.lower) stays
    # unambiguous.
    normalized_email = payload.email.lower().strip()
    reader = auth.ReaderAccount(
        email=normalized_email,
        password=auth.get_password_hash(payload.password),
        display_name=payload.display_name,
        token_version=0,
    )
    db.add(reader)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Email already registered") from exc
    await db.refresh(reader)

    return await reader_service.issue_reader_session(db, reader)


@router.post("/login", response_model=ReaderLoginResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def login(
    request: Request,  # noqa: ARG001
    payload: ReaderLogin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Authenticate a reader by email+password and return a reader-scoped JWT.

    A reader with TOTP 2FA enabled is NOT given an access
    token here: the first step only proves the password, so the response carries
    a short-lived single-purpose ``mfa_token`` (and ``two_factor_required``)
    that the second step (POST /login/2fa) exchanges for the real session.
    ``last_login_at`` is deliberately not bumped on the first step for 2FA
    readers — the account is only "logged in" once the code is proven.
    """
    reader = await _authenticate_reader(db, payload.email, payload.password)
    if reader is None:
        # Same detail string as admin login so the response doesn't reveal
        # whether an email exists.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    # Operator-deactivated accounts cannot sign in again.
    _reject_inactive(reader)
    totp_available = bool(reader.two_factor_enabled)
    passkey_available = await passkey_service.reader_has_credentials(db, reader.id)
    if totp_available or passkey_available:
        return {
            "two_factor_required": True,
            "mfa_token": auth.create_reader_2fa_token(reader.id, token_version=reader.token_version or 0),
            "totp_available": totp_available,
            "passkey_available": passkey_available,
        }
    return await reader_service.issue_reader_session(db, reader)


@router.post("/login/2fa", response_model=ReaderLoginResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def login_2fa(
    request: Request,  # noqa: ARG001
    payload: ReaderLogin2FA,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Second step of a 2FA login: exchange a challenge token + TOTP code for a
    real reader session.

    ``mfa_token`` is honored only if POST /login issued it moments ago and it
    still matches the reader's current ``token_version``; ``code`` must be the
    Nth 6-digit authenticator code for the stored seed. Any failure (bogus/
    expired/stale challenge, wrong code) is one indistinguishable 401 — no
    oracle for which part failed, so an attacker learns nothing about whether
    the email or the code was wrong.
    """
    reader = await auth.get_reader_for_2fa(payload.mfa_token, db)
    # One INDISTINGUISHABLE 401 for every failure mode — a bogus/expired/stale
    # challenge AND a wrong code both land here with the same body, so an
    # attacker who stole an mfa_token learns nothing about whether it is still
    # live (security-review MEDIUM; the combined short-circuit also
    # means the code is only verified once a valid challenge names a reader).
    if reader is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
            headers={"WWW-Authenticate": "Bearer"},
        )
    valid, remaining = auth.verify_second_factor(
        reader.two_factor_secret, reader.two_factor_recovery_hashes, payload.code
    )
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if remaining is not None and not await auth.consume_recovery_code(
        db, auth.ReaderAccount, reader.id, reader.two_factor_recovery_hashes or "", remaining
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await reader_service.issue_reader_session(db, reader)


@router.get("/me", response_model=ReaderProfile)
def me(_current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)]):
    """Return the authenticated reader's own profile."""
    return _current_reader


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
    new_password: str = Field(min_length=8, max_length=72)


class ReaderEmailChangeRequest(BaseModel):
    """Start an email change: the new login address + the current password.

    The password proves control of the account now; ownership of the NEW
    address is proven separately by the emailed verification link
    . Same email shape/bounds as registration."""

    new_email: Annotated[NonNulStr, Field(min_length=3, max_length=254, pattern=_EMAIL_PATTERN)]
    current_password: str = Field(min_length=1, max_length=254)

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
    new_password: str = Field(min_length=8, max_length=72)


class ReaderPushSubscriptionItem(BaseModel):
    """One push subscription bound to the reader (device management view).

    Deliberately excludes the encryption keys (p256dh/auth/endpoint-fragment)
    — the client only needs identity + age + new-post prefs to decide what to
    revoke or how to steer follows."""

    id: int
    endpoint: str
    created_at: datetime | None = None
    want_new_posts: bool = False
    new_post_category_id: int | None = None


class ReaderPushSubscriptionUpdate(BaseModel):
    """New-post notification prefs for one of the reader's devices."""

    want_new_posts: bool = False
    new_post_category_id: int | None = None


class ReaderPushSubscriptionListResponse(BaseModel):
    items: list[ReaderPushSubscriptionItem]
    total: int


@router.patch("/me", response_model=ReaderProfile)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_my_profile(
    request: Request,  # noqa: ARG001
    payload: ReaderProfileUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update the reader's own profile (display_name, bio). Email changes are
    their own verified flow (/me/email/request + /me/email/confirm)."""
    return await reader_service.update_my_profile(db, current_reader, payload.model_dump(exclude_unset=True))


@router.post("/me/avatar", response_model=ReaderProfile)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def upload_my_avatar(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    file: Annotated[UploadFile, File()],
):
    """Set the reader's profile picture (replaces any existing one).

    Same defense-in-depth validation as the admin image upload (content-type
    whitelist, size cap, magic bytes, full Pillow decode, never-larger re-encode
    that strips EXIF) — shared via app.media.image_validation so the two upload
    surfaces can't drift apart. The new avatar is written to
    static/avatars/ first, then the DB row is updated and any previous avatar
    file removed, so a failed write never leaves a dangling avatar_url.
    """
    # Cap memory: read at most MAX_SIZE+1 bytes and reject before an oversized
    # body balloons RAM (reading the whole stream first would buffer it all).
    contents = await file.read(MAX_SIZE + 1)
    try:
        current_reader = await reader_service.upload_my_avatar(
            db, current_reader, file.content_type, contents, AVATAR_DIR
        )
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return current_reader


@router.delete("/me/avatar", response_model=ReaderProfile)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def remove_my_avatar(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove the reader's profile picture (stored file + DB row)."""
    return await reader_service.remove_my_avatar(db, current_reader, AVATAR_DIR)


@router.post("/me/2fa/recovery-codes", response_model=ReaderRecoveryCodesResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def regenerate_recovery_codes(
    request: Request,  # noqa: ARG001
    payload: TwoFactorDisable,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        return {
            "recovery_codes": await reader_service.regenerate_recovery_codes(
                db, current_reader, payload.current_password, payload.code
            )
        }
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/me/password", response_model=ReaderPasswordChangeResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def change_my_password(
    request: Request,  # noqa: ARG001
    payload: ReaderPasswordChange,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Rotate the reader's password, revoking all other sessions.

    Verifies the current password (same timing-safe helper as login), then
    bumps ``token_version`` so every pre-change reader JWT is rejected, and
    returns a fresh token for this session. Rate-limited like login.
    """
    try:
        current_reader, access_token = await reader_service.change_my_password(
            db, current_reader, payload.current_password, payload.new_password
        )
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return reader_service.build_reader_login_response(current_reader, access_token)


@router.post("/me/2fa/setup", response_model=TwoFactorSetupResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def setup_two_factor(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Generate fresh TOTP enrollment material.

    Returns a new base32 secret + an otpauth:// provisioning URI (for an
    authenticator QR or manual entry). Nothing is ENABLED yet — the reader must
    prove possession via /me/2fa/enable. A repeat call before enabling simply
    generates a fresh secret (the previous enrollment is discarded); once
    enabled the secret is never re-exposed and this endpoint 409s.
    """
    try:
        return await reader_service.setup_two_factor(db, current_reader)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/me/2fa/enable", response_model=ReaderTwoFactorEnableResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def enable_two_factor(
    request: Request,  # noqa: ARG001
    payload: TwoFactorEnable,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Prove the account AND the authenticator, then turn 2FA on.

    The current password is verified first (a session alone must not be able to
    enroll a factor the owner can't remove — security review MEDIUM),
    then the single code must match the stored seed. Either failure is a flat
    400 with no hint of which half was wrong. Once enabled, POST /login starts
    returning an mfa_token instead of an access token. Existing sessions stay
    valid — enabling a second factor does not log the reader out.
    """
    try:
        reader, recovery_codes = await reader_service.enable_two_factor(
            db, current_reader, payload.current_password, payload.code
        )
        return {"reader": reader, "recovery_codes": recovery_codes}
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/me/2fa/disable", response_model=ReaderProfile)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def disable_two_factor(
    request: Request,  # noqa: ARG001
    payload: TwoFactorDisable,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Turn 2FA back off — only with the current password AND a valid code.

    Both are required so neither a stolen session alone nor a stolen password
    alone can silently drop the second factor. On success the seed is cleared,
    so enrollment must restart from /me/2fa/setup.
    """
    try:
        return await reader_service.disable_two_factor(db, current_reader, payload.current_password, payload.code)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/me/email/request", response_model=MessageResponse, status_code=202)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def request_email_change(
    request: Request,  # noqa: ARG001
    payload: ReaderEmailChangeRequest,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Start an email change: prove the account, then email a link to the NEW
    address.

    This is the authenticated half: the requester must prove
    control of the account via the current password (401 otherwise) and the NEW
    address is proven by the emailed verification link. Not an existence oracle
    — the endpoint is behind ``get_current_reader``, so it is never anonymously
    reachable. A new address already used by another account is 409 (mirroring
    register). SMTP unconfigured / send failed is a 503 (a change without the
    verification mail cannot complete), and nothing is persisted then. A repeat
    request replaces the previous pending change (single active flow).
    """
    try:
        return await reader_service.request_email_change(
            db, current_reader, payload.current_password, payload.new_email
        )
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/me/email/confirm", response_model=ReaderLoginResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def confirm_email_change(
    request: Request,  # noqa: ARG001
    payload: ReaderEmailChangeConfirm,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Redeem the emailed verification token: swap the reader's login email.

    No auth — the emailed link IS the credential. One-time: the pending state
    is cleared on success, so a second click finds nothing and answers 400,
    indistinguishable from an invalid/expired link (mirroring password-reset
    confirm). On success the email is swapped, ``token_version`` is bumped
    (revoking every pre-change session, mirroring password change) and a
    fresh auto-login session is returned. If the target address was taken by
    another account while the link sat pending, the stale change is cleared and
    confirm answers 409 (the reader re-requests the change).

    The redeem itself is an atomic conditional UPDATE (WHERE the stored token
    is still the one presented), so concurrent confirms of the same link and a
    confirm racing a re-request cannot both win: the loser's UPDATE matches no
    row and answers 400 like any spent link. A target registered in the few
    microseconds after the occupied check trips the unique email index, which
    is caught and surfaced as the business 409 (register uses the same
    IntegrityError -> conflict pattern) instead of a 500.
    """
    try:
        reader, access_token = await reader_service.confirm_email_change(db, payload.token)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return reader_service.build_reader_login_response(reader, access_token)


@router.post("/password-reset/request", response_model=MessageResponse, status_code=202)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def request_password_reset(
    request: Request,  # noqa: ARG001
    payload: ReaderPasswordResetRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Email a password-reset link, without revealing whether the address exists.

    Always returns the same 202 whether or not ``email`` maps to an account, so
    the endpoint is not an account-existence oracle (the generic-response
    outcome wanted for register). The only non-202s are
    infrastructure 503s (SMTP unconfigured / send failed), which carry no
    account information either. A reset email is only sent to active accounts;
    a deactivated reader gets the same generic 202 with no mail, so a reset link
    can never be used to probe moderation state. Rate-limited like login.
    """
    try:
        return await reader_service.request_password_reset(db, payload.email)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/password-reset/confirm", response_model=ReaderPasswordChangeResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def confirm_password_reset(
    request: Request,  # noqa: ARG001
    payload: ReaderPasswordResetConfirm,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Redeem a reset token: set a new password and revoke every session.

    A non-2FA reader is auto-logged-in; a 2FA-enabled reader gets no access
    token and must complete the normal password + TOTP login step. The reset
    itself bumps ``token_version``, invalidating every old reader JWT and the
    used reset token.
    """
    try:
        reader, access_token = await reader_service.confirm_password_reset(db, payload.token, payload.new_password)
    except AppException as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return reader_service.build_reader_login_response(
        reader,
        access_token,
        two_factor_required=bool(reader.two_factor_enabled),
    )


class ReaderAccountDelete(BaseModel):
    """Body for reader self-service account deletion."""

    password: str


@router.delete("/me/account", status_code=204)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def delete_my_account(
    request: Request,  # noqa: ARG001
    payload: ReaderAccountDelete,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Permanently delete the reader's own account.

    Requires the current password (timing-safe, same helper as login/change).
    On success the account is removed, their cloud bookmarks/subscriptions are
    deleted, and their past comments are anonymized (identity detached, comment
    kept public). A wrong password is a 401; the response is 204 and the caller
    is now logged out (the account no longer resolves).
    """
    if not auth.verify_password(payload.password, current_reader.password):
        raise HTTPException(status_code=401, detail="Incorrect current password")
    # Grab the avatar URL before the row dies (the repository commits the
    # DELETE, after which a lazy refresh of the account object would throw).
    avatar_url = current_reader.avatar_url
    try:
        deleted = await reader_service.delete_reader_account(db, current_reader.id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not deleted:
        raise HTTPException(status_code=404, detail="Account not found")
    # The account row is gone; its avatar file (a reader-private upload) goes
    # too — the service only reaps DB rows (was added after the last
    # deletion deep-dive, so the file would otherwise linger after delete).
    delete_avatar_file(AVATAR_DIR, avatar_url)
    return None


@router.get("/me/push-subscriptions", response_model=ReaderPushSubscriptionListResponse)
async def list_my_push_subscriptions(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The reader's push subscriptions bound to their account (device view).

    Lets a reader see which browsers/devices currently receive their
    notifications and revoke any they no longer control. Only rows bound to
    this reader (binds subscriptions at /api/push/subscribe)."""
    subs = (
        (
            await db.execute(
                select(models.PushSubscription)
                .where(models.PushSubscription.reader_id == current_reader.id)
                .order_by(models.PushSubscription.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return ReaderPushSubscriptionListResponse(
        items=[
            ReaderPushSubscriptionItem(
                id=s.id,
                endpoint=s.endpoint,
                created_at=s.created_at,
                want_new_posts=s.want_new_posts,
                new_post_category_id=s.new_post_category_id,
            )
            for s in subs
        ],
        total=len(subs),
    )


@router.patch("/me/push-subscriptions/{subscription_id}", response_model=ReaderPushSubscriptionItem)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_my_push_subscription_prefs(
    request: Request,  # noqa: ARG001
    subscription_id: IdInt,
    payload: ReaderPushSubscriptionUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update the new-post notification prefs on one of the reader's devices.

    Lets a reader follow a category (or all new posts) from their account
    settings, per browser/device. Scoped to the caller: another reader's or an
    unknown id is a 404 so subscription ids are not enumerable. An unknown
    category id is a 422 (the fan-out matches on it, so it must exist).

    """
    sub = (
        await db.execute(
            select(models.PushSubscription).where(
                models.PushSubscription.id == subscription_id,
                models.PushSubscription.reader_id == current_reader.id,
            )
        )
    ).scalar_one_or_none()
    if not sub:
        raise HTTPException(status_code=404, detail="Push subscription not found")
    if (
        payload.new_post_category_id is not None
        and (await reader_service.get_category(db, payload.new_post_category_id)) is None
    ):
        raise HTTPException(status_code=422, detail="Unknown new_post_category_id")
    sub.want_new_posts = payload.want_new_posts
    sub.new_post_category_id = payload.new_post_category_id
    await db.commit()
    await db.refresh(sub)
    return ReaderPushSubscriptionItem(
        id=sub.id,
        endpoint=sub.endpoint,
        created_at=sub.created_at,
        want_new_posts=sub.want_new_posts,
        new_post_category_id=sub.new_post_category_id,
    )


@router.delete("/me/push-subscriptions/{subscription_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def revoke_my_push_subscription(
    request: Request,  # noqa: ARG001
    subscription_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Revoke one of the reader's push subscriptions (204).

    Scoped to the caller: another reader's or an unknown id is a 404 so
    subscription ids are not enumerable. The browser keeps its local
    subscription; it simply stops receiving this account's notifications."""
    sub = (
        await db.execute(
            select(models.PushSubscription).where(
                models.PushSubscription.id == subscription_id,
                models.PushSubscription.reader_id == current_reader.id,
            )
        )
    ).scalar_one_or_none()
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")
    await db.delete(sub)
    await db.commit()
    return None


# ---------------------------------------------------------------------------
# Cloud-synced bookmarks
# ---------------------------------------------------------------------------


@router.get("/me/bookmarks", response_model=BookmarkListResponse)
async def list_bookmarks(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    folder_id: Annotated[IdInt | None, Query(description="filter to this folder")] = None,
    done: Annotated[bool | None, Query(description="filter to Done (true) or To-read (false)")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    """List the reader's bookmarked posts (publicly-visible only), paginated.

    Non-public posts (draft/scheduled/unpublished) are excluded — a bookmark
    list is a read path and must not leak post existence/visibility changes.
    Newest bookmark first (the natural "recently saved" ordering). Optional
    ``folder_id`` filters to that folder and ``done`` to
    the To-read/Done queue state. Bounded paging
    (page/limit, max 100) keeps setup/merge calls from loading every row
    ; clients that need the full set page through ``total_pages``.
    """
    rows, total = await reader_service.list_reader_bookmarks(
        db, current_reader.id, folder_id=folder_id, done=done, page=page, limit=limit
    )
    return BookmarkListResponse(
        items=[BookmarkItem.from_post(p, fid, fname, d) for p, fid, fname, d in rows],
        **pagination_dict(total, page, limit),
    )


@router.get("/me/post-subscriptions", response_model=SubscribedThreadListResponse)
async def list_my_post_subscriptions(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    """The comment threads the reader follows (publicly-visible posts only), paginated.

    Same non-leak invariant as the bookmark list: a followed post that became
    a draft/scheduled no longer appears, while the follow row is kept (the
    reader unsubscribes from the post page). Newest follow first. Bounded
    paging like the bookmark list.
    """
    posts, total = await reader_service.list_reader_comment_subscriptions(db, current_reader.id, page=page, limit=limit)
    return SubscribedThreadListResponse(
        items=[SubscribedThreadItem.from_post(p) for p in posts],
        **pagination_dict(total, page, limit),
    )


@router.put("/me/bookmarks/{post_id}", response_model=AddBookmarkResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def add_bookmark(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Bookmark a public post. Idempotent: 201 on first save, 200 on re-save
    (already_existed=True) so a merge/re-login client can re-put the same set
    without errors or duplicates.

    Drafts/scheduled/unknown posts are uniformly 404 — no draft-existence
    oracle (same guard as the public comment-create path).
    """
    post = await db.get(models.Post, post_id)
    if not post or not reader_service.is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    bookmark, created = await reader_service.add_reader_bookmark(db, current_reader.id, post.id)
    response.status_code = 201 if created else 200
    return AddBookmarkResponse(post_id=bookmark.post_id, already_existed=not created)


@router.delete("/me/bookmarks", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def clear_bookmarks(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete every bookmark the reader has saved, cloud side included.

    The reader /bookmarks page offers "Clear all": the client clears its
    localStorage mirror AND this endpoint so a signed-in reader's clear
    actually sticks across devices (previously only local storage was wiped
    and the next cloud merge resurrected the list). Idempotent 204 even when
    there was nothing to clear."""

    await reader_service.clear_reader_bookmarks(db, current_reader.id)
    return None


@router.delete("/me/bookmarks/{post_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def remove_bookmark(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove a bookmark. Idempotent: deleting a non-existent bookmark is a
    204 no-op (merge-friendly)."""
    await reader_service.remove_reader_bookmark(db, current_reader.id, post_id)
    return None


# ---------------------------------------------------------------------------
# Cloud-synced likes
# ---------------------------------------------------------------------------


@router.get("/me/likes", response_model=schemas.PostListResponse)
async def list_my_likes(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    q: Annotated[str | None, Query(max_length=200, description="title/excerpt keyword filter")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    """A signed-in reader's liked posts (publicly-visible only), paginated.

    The "posts I liked" surface the local client marker could never show:
    bookmarks list what a reader saved to read, history lists what they read,
    and now likes list what they appreciated. Same non-leak invariant as the
    bookmark list — a liked post that became a draft/scheduled no longer
    appears here (the like row is kept). Newest like first. Bounded paging.
    ``q`` (optional) filters to liked posts matching title/excerpt
    (escape-aware, recall-search like history).
    """
    posts, total = await reader_service.list_reader_post_likes(db, current_reader.id, page=page, limit=limit, q=q)
    return schemas.PostListResponse.model_validate(
        {
            "items": [schemas.PostList.model_validate(p) for p in posts],
            "pagination": pagination_dict(total, page, limit),
        }
    )


@router.post("/me/likes/{post_id}", response_model=AddBookmarkResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def like_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Like a public post as a signed-in reader. Idempotent like a bookmark:
    201 on first like (and the public counter is bumped exactly once), 200 on
    re-like with already_existed=True (no double-count) — so a merge/re-login
    client can re-send the whole local marker set without inflating counts.

    Drafts/scheduled/unknown posts are uniformly 404 (no draft-existence
    oracle, same guard as bookmark/comment-create paths).
    """
    post = await db.get(models.Post, post_id)
    if not post or not reader_service.is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    like, created = await reader_service.add_reader_post_like(db, current_reader.id, post.id)
    # The counter bump is INSIDE add_reader_post_like's transaction:
    # row + badge commit together, so a crash between them can't leave a liked
    # post with an unbumped count. Do not bump again here — that would double it.
    response.status_code = 201 if created else 200
    return AddBookmarkResponse(post_id=like.post_id, already_existed=not created)


@router.delete("/me/likes/{post_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def unlike_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove the reader's like of a post. Idempotent 204 like bookmark remove,
    but only decrements the public counter when a like was actually removed
    (an unlike of a never-liked post doesn't tear the count below its true
    aggregate)."""
    # The counter decrement is INSIDE remove_reader_post_like's transaction
    #: row delete + badge decrement commit together, so a crash can't
    # leave an unliked post still counting the reader. Do not decrement here.
    await reader_service.remove_reader_post_like(db, current_reader.id, post_id)
    return None


# Bookmark folders / collections
# ---------------------------------------------------------------------------


@router.get("/me/bookmarks/folders", response_model=BookmarkFolderListResponse)
async def list_bookmark_folders(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List the reader's bookmark folders with their saved-post counts."""
    folders = await reader_service.list_reader_bookmark_folders(db, current_reader.id)
    return BookmarkFolderListResponse(
        items=[BookmarkFolderItem(id=f.id, name=f.name, count=c, is_public=f.is_public) for f, c in folders],
        total=len(folders),
    )


@router.post("/me/bookmarks/folders", response_model=BookmarkFolderResponse, status_code=201)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def create_bookmark_folder(
    request: Request,  # noqa: ARG001
    body: FolderCreate,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a bookmark folder. Idempotent: a same-named folder already
    existing returns 200 with created=False semantics (no error)."""
    folder, created = await reader_service.create_bookmark_folder(db, current_reader.id, body.name)
    response.status_code = 201 if created else 200
    return BookmarkFolderResponse(id=folder.id, name=folder.name, is_public=folder.is_public)


@router.patch("/me/bookmarks/folders/{folder_id}", response_model=BookmarkFolderResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def rename_bookmark_folder(
    request: Request,  # noqa: ARG001
    folder_id: IdInt,
    body: FolderRename,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Rename a folder. 404 if it doesn't belong to the reader; 409 if the new
    name collides with another of the reader's folders."""
    folder = await reader_service.rename_bookmark_folder(db, current_reader.id, folder_id, body.name)
    if not folder:
        # Distinguish not-found vs duplicate-name.
        existing = await reader_service.get_bookmark_folder(db, current_reader.id, folder_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Folder not found")
        raise HTTPException(status_code=409, detail="Folder name already exists")
    return BookmarkFolderResponse(id=folder.id, name=folder.name, is_public=folder.is_public)


@router.patch("/me/bookmarks/folders/{folder_id}/visibility", response_model=BookmarkFolderResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_bookmark_folder_visibility(
    request: Request,  # noqa: ARG001
    folder_id: IdInt,
    body: FolderVisibility,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Publish or unpublish a folder as a read-only public reading list."""
    folder = await reader_service.set_bookmark_folder_visibility(db, current_reader.id, folder_id, body.is_public)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    return BookmarkFolderResponse(id=folder.id, name=folder.name, is_public=folder.is_public)


@router.delete("/me/bookmarks/folders/{folder_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_bookmark_folder(
    request: Request,  # noqa: ARG001
    folder_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete a folder (its bookmarks become uncategorized). Idempotent 204."""
    await reader_service.delete_bookmark_folder(db, current_reader.id, folder_id)
    return None


@router.get("/me/saved-searches", response_model=SavedSearchListResponse)
async def list_saved_searches(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List the signed-in reader's saved post-search filters."""
    rows = await reader_service.list_reader_saved_searches(db, current_reader.id)
    return SavedSearchListResponse(items=[_saved_search_item(row) for row in rows], total=len(rows))


@router.post("/me/saved-searches", response_model=SavedSearchItem, status_code=201)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def create_saved_search(
    request: Request,  # noqa: ARG001
    body: SavedSearchCreate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Save the current search filters; duplicate names and the cap are 409."""
    row, created = await reader_service.create_reader_saved_search(db, current_reader.id, body.model_dump())
    if row is None:
        raise HTTPException(status_code=409, detail="Saved search limit reached")
    if not created:
        raise HTTPException(status_code=409, detail="Saved search name already exists")
    return _saved_search_item(row)


@router.patch("/me/saved-searches/{search_id}", response_model=SavedSearchItem)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_saved_search(
    request: Request,  # noqa: ARG001
    search_id: IdInt,
    body: SavedSearchNotifyUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle new-post alerts for one saved search."""
    row = await reader_service.set_reader_saved_search_notify(db, current_reader.id, search_id, body.notify)
    if not row:
        raise HTTPException(status_code=404, detail="Saved search not found")
    return _saved_search_item(row)


@router.delete("/me/saved-searches/{search_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_saved_search(
    request: Request,  # noqa: ARG001
    search_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete one saved search (idempotent 204)."""
    await reader_service.delete_reader_saved_search(db, current_reader.id, search_id)
    return None


@router.patch("/me/bookmarks/{post_id}/folder", response_model=AssignFolderResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def assign_bookmark_folder(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    body: AssignFolder,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """File a bookmarked post into a folder (or clear with folder_id=None).

    404 if the post isn't bookmarked by the reader or the folder isn't theirs.
    """
    bookmark = await reader_service.set_bookmark_folder(db, current_reader.id, post_id, body.folder_id)
    if not bookmark:
        raise HTTPException(status_code=404, detail="Bookmark or folder not found")
    return AssignFolderResponse(post_id=bookmark.post_id, folder_id=bookmark.folder_id)


@router.patch("/me/bookmarks/{post_id}/done", response_model=BookmarkDoneResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_bookmark_done(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    body: BookmarkDone,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Move a saved post between To-read and Done.

    The /bookmarks page marks a saved post Done when it's read (pruning the
    To-read queue) and back To-read otherwise. Idempotent; 404 if the post
    isn't bookmarked by this reader.
    """
    bookmark = await reader_service.set_reader_bookmark_done(db, current_reader.id, post_id, body.done)
    if not bookmark:
        raise HTTPException(status_code=404, detail="Bookmark not found")
    return BookmarkDoneResponse(post_id=bookmark.post_id, done=bookmark.done)


@router.get("/me/series/{slug}/progress", response_model=SeriesProgressResponse)
async def series_reading_progress(
    slug: str,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """A reader's reading progress through a series, from their history.

    Reads are posts present in the reader's reading_history among the series'
    ordered publicly-visible posts. 404 if the series slug is unknown.
    """
    series = await reader_service.get_series_by_slug(db, slug)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    prog = await reader_service.reader_series_progress(db, current_reader.id, series)
    return SeriesProgressResponse(
        series_slug=series.slug,
        series_title=series.title,
        **prog,
    )


@router.get("/me/export", response_model=DataExportResponse)
@limiter.limit(f"{RATE_LIMIT_EXPORT}/minute")
async def export_my_data(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Return the caller's portable data bundle (account, bookmarks, comments,
    history). Auth-scoped — only the signed-in reader's own data.

    Rate-limited like the other export/backup surfaces (RATE_LIMIT_EXPORT):
    the bundle assembles every comment + history row, so an unthrottled reader
    token could otherwise serialize large payloads on demand (security review).
    """
    return DataExportResponse(**await reader_service.export_reader_data(db, current_reader.id))


@router.get("/me/recommendations", response_model=list[schemas.PostList])
async def my_recommendations(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=20)] = 6,
):
    """Personalized post recommendations for the signed-in reader."""
    recommended = await reader_service.recommend_posts(db, current_reader.id, limit=limit)
    return [schemas.PostList.model_validate(p) for p in recommended]


@router.get("/me/follows-feed", response_model=schemas.FollowsFeedResponse)
async def my_follows_feed(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=50)] = 12,
    language: ContentLanguage | None = None,
):
    """Recent public updates from every follow axis (posts + reader comments).

    Paginated post feed for the home section and /follows page, plus a bounded
    reader-updates strip on page 1. ``is_new`` flags compare each item against
    ``new_since`` (the reader's previous visit cursor), which the caller
    advances via ``POST /me/follows-feed/seen`` after displaying a snapshot.
    """
    # Fire the scheduled-post publish-time fan-out: this is
    # the follower's OWN aggregation surface — the most likely place they
    # notice a crossed scheduled post — so it must trigger the same exactly-
    # once announce as the other public surfaces. Cheap
    # indexed no-op when nothing crossed; the durable stamp prevents duplicates.
    await reader_service.maybe_notify_due_scheduled_posts(db)
    new_since = current_reader.follows_seen_at
    posts, total = await reader_service.follows_feed_posts(
        db,
        current_reader.id,
        limit=limit,
        offset=(page - 1) * limit,
        language=language,
    )
    items: list[schemas.FollowsFeedItem] = []
    for post in posts:
        item = schemas.FollowsFeedItem.model_validate(post)
        item.is_new = new_since is not None and reader_service.effective_publish_ts(post) > new_since
        items.append(item)

    reader_updates: list[schemas.FollowedReaderUpdate] = []
    if page == 1:
        comments = await reader_service.follows_reader_updates(db, current_reader.id, limit=5, language=language)
        for comment in comments:
            reader = comment.reader
            reader_updates.append(
                schemas.FollowedReaderUpdate(
                    comment_id=comment.id,
                    post_id=comment.post_id,
                    post_slug=comment.post.slug if comment.post else "",
                    post_title=comment.post.title if comment.post else "",
                    reader_id=comment.reader_id,
                    display_name=reader.display_name if reader else None,
                    content_excerpt=(comment.content or "").strip()[:200],
                    created_at=comment.created_at,
                    is_new=bool(
                        new_since is not None and comment.created_at is not None and comment.created_at > new_since
                    ),
                )
            )
    return schemas.FollowsFeedResponse(
        items=items,
        pagination=schemas.PaginationMeta(**pagination_dict(total, page, limit)),
        new_since=new_since,
        reader_updates=reader_updates,
    )


@router.post("/me/follows-feed/seen", response_model=schemas.FollowsFeedSeenResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def mark_my_follows_feed_seen(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Advance the signed-in reader's follows-feed visited cursor."""
    seen_at = await reader_service.mark_follows_feed_seen(db, current_reader.id)
    return schemas.FollowsFeedSeenResponse(seen_at=seen_at)


@router.get("/me/series-follows", response_model=FollowedSeriesListResponse)
async def list_series_follows(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The series the reader follows, with per-follow notification state."""
    follows = await reader_service.list_reader_series_follows(db, current_reader.id)
    return FollowedSeriesListResponse(
        items=[
            FollowedSeriesItem(
                id=f.series_id,
                title=f.series.title if f.series else str(f.series_id),
                slug=f.series.slug if f.series else "",
                description=f.series.description if f.series else None,
                notify=f.notify,
            )
            for f in follows
        ],
        total=len(follows),
    )


@router.put("/me/series/{series_id}/follow", response_model=SeriesFollowResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def follow_series(
    request: Request,  # noqa: ARG001
    series_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Follow a series for new-part push (idempotent: 201 on first, 200 on re-follow)."""
    series = await db.get(models.Series, series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    follow, created = await reader_service.add_series_follow(db, current_reader.id, series_id)
    response.status_code = 201 if created else 200
    return SeriesFollowResponse(series_id=series.id, series_slug=series.slug, following=True, notify=follow.notify)


class SeriesFollowNotifyUpdate(BaseModel):
    """Body for toggling per-series new-part push notifications."""

    notify: bool


@router.patch("/me/series/{series_id}/follow", response_model=SeriesFollowResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_series_follow_notify(
    request: Request,  # noqa: ARG001
    series_id: IdInt,
    payload: SeriesFollowNotifyUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle new-part notifications for a followed series. 404 if not following."""
    series = await db.get(models.Series, series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    follow = await reader_service.set_series_follow_notify(db, current_reader.id, series_id, payload.notify)
    if not follow:
        raise HTTPException(status_code=404, detail="Not following this series")
    return SeriesFollowResponse(series_id=series.id, series_slug=series.slug, following=True, notify=follow.notify)


@router.delete("/me/series/{series_id}/follow", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def unfollow_series(
    request: Request,  # noqa: ARG001
    series_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfollow a series. Idempotent 204."""
    await reader_service.remove_series_follow(db, current_reader.id, series_id)
    return None


@router.get("/me/category-follows", response_model=FollowedCategoryListResponse)
async def list_category_follows(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The categories the reader follows, with per-follow notification state."""
    follows = await reader_service.list_reader_category_follows(db, current_reader.id)
    return FollowedCategoryListResponse(
        items=[
            FollowedCategoryItem(
                id=f.category_id,
                name=f.category.name if f.category else str(f.category_id),
                notify=f.notify,
            )
            for f in follows
        ],
        total=len(follows),
    )


@router.put("/me/categories/{category_id}/follow", response_model=CategoryFollowResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def follow_category(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Follow a category for new-post push (idempotent: 201 on first, 200 on re-follow)."""
    category = await db.get(models.Category, category_id)
    if not category:
        raise HTTPException(status_code=404, detail="Category not found")
    follow, created = await reader_service.add_category_follow(db, current_reader.id, category_id)
    response.status_code = 201 if created else 200
    return CategoryFollowResponse(
        category_id=category.id,
        category_name=category.name,
        following=True,
        notify=follow.notify,
    )


@router.patch("/me/categories/{category_id}/follow", response_model=CategoryFollowResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_category_follow_notify(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    payload: CategoryFollowNotifyUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle new-post notifications for a followed category. 404 if not following."""
    category = await db.get(models.Category, category_id)
    if not category:
        raise HTTPException(status_code=404, detail="Category not found")
    follow = await reader_service.set_category_follow_notify(db, current_reader.id, category_id, payload.notify)
    if not follow:
        raise HTTPException(status_code=404, detail="Not following this category")
    return CategoryFollowResponse(
        category_id=category.id,
        category_name=category.name,
        following=True,
        notify=follow.notify,
    )


@router.delete("/me/categories/{category_id}/follow", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def unfollow_category(
    request: Request,  # noqa: ARG001
    category_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfollow a category. Idempotent 204."""
    await reader_service.remove_category_follow(db, current_reader.id, category_id)
    return None


@router.get("/me/tag-follows", response_model=FollowedTagListResponse)
async def list_tag_follows(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The tags the reader follows, with per-follow notification state."""
    follows = await reader_service.list_reader_tag_follows(db, current_reader.id)
    return FollowedTagListResponse(
        items=[
            FollowedTagItem(
                id=f.tag_id,
                name=f.tag.name if f.tag else str(f.tag_id),
                notify=f.notify,
            )
            for f in follows
        ],
        total=len(follows),
    )


@router.put("/me/tags/{tag_id}/follow", response_model=TagFollowResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def follow_tag(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Follow a tag for new-post push (idempotent: 201 on first, 200 on re-follow)."""
    tag = await db.get(models.Tag, tag_id)
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    follow, created = await reader_service.add_tag_follow(db, current_reader.id, tag_id)
    response.status_code = 201 if created else 200
    return TagFollowResponse(
        tag_id=tag.id,
        tag_name=tag.name,
        following=True,
        notify=follow.notify,
    )


@router.patch("/me/tags/{tag_id}/follow", response_model=TagFollowResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_tag_follow_notify(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    payload: TagFollowNotifyUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle new-post notifications for a followed tag. 404 if not following."""
    tag = await db.get(models.Tag, tag_id)
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    follow = await reader_service.set_tag_follow_notify(db, current_reader.id, tag_id, payload.notify)
    if not follow:
        raise HTTPException(status_code=404, detail="Not following this tag")
    return TagFollowResponse(
        tag_id=tag.id,
        tag_name=tag.name,
        following=True,
        notify=follow.notify,
    )


@router.delete("/me/tags/{tag_id}/follow", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def unfollow_tag(
    request: Request,  # noqa: ARG001
    tag_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfollow a tag. Idempotent 204."""
    await reader_service.remove_tag_follow(db, current_reader.id, tag_id)
    return None


# Author follows: subscribe to a writer's new posts, the
# person-shaped cousin of the topic-shaped category/series/tag follows.
# ---------------------------------------------------------------------------
async def _get_followable_author(db: AsyncSession, author_id: int) -> auth.User:
    """The pen-named admin a reader may follow; 404 otherwise (no-oracle:
    a username-only admin has no public identity to follow, so probing ids
    yields the same 404 as an unknown one)."""
    author = await db.get(auth.User, author_id)
    if author is None or not author.display_name:
        raise HTTPException(status_code=404, detail="Author not found")
    return author


@router.get("/me/author-follows", response_model=FollowedAuthorListResponse)
async def list_author_follows(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The writers the reader follows, with per-follow notification state."""
    follows = await reader_service.list_reader_author_follows(db, current_reader.id)
    items = []
    for f in follows:
        author = f.author
        if author is None or not author.display_name:
            continue  # pen-named only; a username-only admin is invisible
        items.append(
            FollowedAuthorItem(
                author_id=f.author_id,
                display_name=author.display_name,
                notify=f.notify,
            )
        )
    return FollowedAuthorListResponse(items=items, total=len(items))


@router.put("/me/authors/{author_id}/follow", response_model=AuthorFollowResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def follow_author(
    request: Request,  # noqa: ARG001
    author_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Follow a writer for new-post push (idempotent: 201 on first, 200 on re-follow)."""
    author = await _get_followable_author(db, author_id)
    follow, created = await reader_service.add_author_follow(db, current_reader.id, author_id)
    response.status_code = 201 if created else 200
    return AuthorFollowResponse(
        author_id=int(author.id),
        display_name=author.display_name or "",
        following=True,
        notify=follow.notify,
    )


@router.patch("/me/authors/{author_id}/follow", response_model=AuthorFollowResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_author_follow_notify(
    request: Request,  # noqa: ARG001
    author_id: IdInt,
    payload: AuthorFollowNotifyUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle new-post notifications for a followed author. 404 if not following."""
    author = await _get_followable_author(db, author_id)
    follow = await reader_service.set_author_follow_notify(db, current_reader.id, author_id, payload.notify)
    if not follow:
        raise HTTPException(status_code=404, detail="Not following this author")
    return AuthorFollowResponse(
        author_id=author_id,
        display_name=author.display_name or "",
        following=True,
        notify=follow.notify,
    )


@router.delete("/me/authors/{author_id}/follow", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def unfollow_author(
    request: Request,  # noqa: ARG001
    author_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfollow a writer. Idempotent 204."""
    await reader_service.remove_author_follow(db, current_reader.id, author_id)
    return None


# Reader → reader follow: the person-shaped axis of the
# follow wheel — a reader can subscribe to another commenter's approved
# comments. Mirrors the author-follow endpoints (idempotent, self-follow and
# unknown/inactive targets rejected, never the email).
async def _get_followable_reader(db: AsyncSession, reader_id: int) -> auth.ReaderAccount | None:
    """An active reader that can be followed (not-deleted, exists), else None."""
    return (await db.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.id == reader_id))).scalar_one_or_none()


@router.get("/me/follows/readers", response_model=FollowedReaderListResponse)
async def list_reader_follows(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The readers the reader follows, newest first, for /account management."""
    rows = await reader_service.list_reader_follows(db, current_reader.id)
    items = []
    for f in rows:
        followed = f.followed
        if followed is None or followed.is_active is False:
            # A deactivated-reader follow is like a username-only author: it has
            # no usable public identity, so it is dropped from the management
            # list rather than surfacing a dead row.
            continue
        items.append(
            FollowedReaderItem(
                reader_id=f.followed_id,
                display_name=followed.display_name,
                avatar_url=followed.avatar_url,
                notify=f.notify,
            )
        )
    return FollowedReaderListResponse(items=items, total=len(items))


@router.put("/me/follows/readers/{reader_id}", response_model=ReaderFollowResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def follow_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Follow another reader for comment fan-out. Idempotent: 201/200.

    Self-follow is rejected (a reader cannot subscribe to themself) and an
    unknown/deactivated target is a uniform 404 — no followability oracle.
    """
    if reader_id == current_reader.id:
        raise HTTPException(status_code=400, detail="You cannot follow yourself")
    target = await _get_followable_reader(db, reader_id)
    if target is None or target.is_active is False:
        raise HTTPException(status_code=404, detail="Reader not found")
    follow, created = await reader_service.add_reader_follow(db, current_reader.id, reader_id)
    response.status_code = 201 if created else 200
    return ReaderFollowResponse(
        reader_id=reader_id,
        display_name=target.display_name,
        following=True,
        notify=follow.notify,
    )


@router.delete("/me/follows/readers/{reader_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def unfollow_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unfollow a reader. Idempotent 204."""
    await reader_service.remove_reader_follow(db, current_reader.id, reader_id)
    return None


# Reader blocks
# ---------------------------------------------------------------------------


@router.get("/me/blocks", response_model=BlockedReaderListResponse)
async def list_reader_blocks(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The readers this reader has blocked, newest first, for management.

    Public identity only (display name + avatar, no email), like the follow
    list — enough to recognize who was blocked. A deactivated account has no
    usable public identity, so it is dropped rather than showing a dead row
    (same rule as list_reader_follows).
    """
    rows = await reader_service.list_reader_blocks(db, current_reader.id)
    # Batch-load the blocked profiles in ONE query instead of a per-row
    # primary-key fetch (N+1) — a reader with hundreds of blocks was issuing
    # that many sequential round-trips on a list they directly control
    # (deep-dive finding; matches the sibling list_reader_follows batch).
    blocked_ids = [b.blocked_id for b in rows]
    accounts = (
        (await db.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.id.in_(blocked_ids)))).scalars().all()
        if blocked_ids
        else []
    )
    by_id = {a.id: a for a in accounts}
    items = []
    for b in rows:
        blocked = by_id.get(b.blocked_id)
        if blocked is None or blocked.is_active is False:
            continue
        items.append(
            BlockedReaderItem(
                reader_id=b.blocked_id,
                display_name=blocked.display_name,
                avatar_url=blocked.avatar_url,
                blocked_at=b.created_at,
            )
        )
    return BlockedReaderListResponse(items=items, total=len(items))


@router.put("/me/blocks/{reader_id}", response_model=BlockedReaderItem)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def block_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Block another reader's personal fan-out. Idempotent: 201/200.

    Self-block is rejected (a reader cannot block themself) and an
    unknown/deactivated target is a uniform 404 — no blockability oracle.
    The blocked reader is never notified; the block silently suppresses their
    mentions / replies / thread-comments / follow-activity to this reader.
    """
    if reader_id == current_reader.id:
        raise HTTPException(status_code=400, detail="You cannot block yourself")
    target = await _get_followable_reader(db, reader_id)
    if target is None or target.is_active is False:
        raise HTTPException(status_code=404, detail="Reader not found")
    block, created = await reader_service.add_reader_block(db, current_reader.id, reader_id)
    response.status_code = 201 if created else 200
    return BlockedReaderItem(
        reader_id=reader_id,
        display_name=target.display_name,
        avatar_url=target.avatar_url,
        blocked_at=block.created_at,
    )


@router.delete("/me/blocks/{reader_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def unblock_reader(
    request: Request,  # noqa: ARG001
    reader_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Unblock a reader. Idempotent 204; restores their notifications."""
    await reader_service.remove_reader_block(db, current_reader.id, reader_id)
    return None


# Server-backed reading history
# ---------------------------------------------------------------------------


@router.get("/me/history", response_model=ReadingHistoryListResponse)
async def list_reading_history(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    # q is bound to the same length as the public search term (search.py
    # MAX_QUERY_LENGTH) — an unbounded string would otherwise reach the ILIKE
    # bind on this unthrottled endpoint.
    q: Annotated[
        NonNulStr | None, Query(max_length=200, description="filter history to posts matching this term")
    ] = None,
):
    """The reader's viewed posts, newest-first, publicly-visible only.

    Paginated so the history list stays bounded. ``q`` filters to posts whose
    title/excerpt match (recall search). Same non-leak
    invariant as bookmarks/subs: a viewed post that went dark stops appearing
    (row kept).
    """
    rows, total = await reader_service.list_reader_history(db, current_reader.id, page=page, limit=limit, q=q)
    return ReadingHistoryListResponse(
        items=[ReadingHistoryItem.from_post(p, viewed_at) for p, viewed_at in rows],
        **pagination_dict(total, page, limit),
    )


@router.get("/me/history/in-progress", response_model=ReadingHistoryListResponse)
async def list_in_progress(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=20)] = 6,
):
    """The reader's posts with a saved resume position, newest-first — the
    cross-device "Continue reading" trail for the home page.

    Declared BEFORE ``/me/history/{post_id}`` so the literal path is not
    captured by the parameterized route (same ordering rule as the ``import``
    below). Same auth + non-leak invariants as the history list: guests/admin
    tokens 401, a post that went dark stops appearing (row kept).
    """
    rows, total = await reader_service.list_reader_in_progress(db, current_reader.id, limit=limit)
    return ReadingHistoryListResponse(
        items=[ReadingHistoryItem.from_post(p, viewed_at) for p, viewed_at in rows],
        **pagination_dict(total, 1, limit),
    )


@router.get("/me/history/stats", response_model=ReadingStatsResponse)
async def reading_history_stats(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    tz: Annotated[
        NonNulStr | None,
        Query(
            max_length=64,
            description="IANA timezone id (e.g. Asia/Shanghai) so the streak and "
            "heatmap align to the reader's local calendar day; omitted → UTC ",
        ),
    ] = None,
):
    """A reader's reading summary (posts read, minutes, latest activity).

    The streak and heatmap use the reader's local calendar day when ``tz`` is
    sent; omitted defaults to UTC. Unknown timezones return 422.
    """
    tz_info = _parse_timezone(tz)
    stats = await reader_service.reader_history_stats(db, current_reader.id, recent_limit=6, tz=tz_info)
    return ReadingStatsResponse(
        total_posts=stats["total_posts"],
        total_reading_minutes=stats["total_reading_minutes"],
        last_viewed_at=stats["last_viewed_at"],
        recent=[ReadingHistoryItem.from_post(p, viewed_at) for p, viewed_at in stats["recent"]],
        current_streak=stats["current_streak"],
        longest_streak=stats["longest_streak"],
        activity=[DayActivity(**a) for a in stats["activity"]],
    )


@router.get("/me/history/insights", response_model=ReadingInsightsResponse)
async def reading_history_insights(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """A reader's reading insights: what and how much they've read.

    Complements /me/history/stats (the calendar shape — streak/heatmap) with
    the content shape: distinct publicly-visible posts read all-time and in
    the trailing 30 days, plus the most-read categories. Same
    public-visibility invariant as every history read path — un-published and
    scheduled posts neither leak nor count.
    """
    return ReadingInsightsResponse(**await reader_service.reader_history_insights(db, current_reader.id))


@router.get("/me/month-review", response_model=MonthReviewResponse)
async def reader_month_review(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[
        int | None,
        Query(ge=2000, le=2100, description="Calendar year to review; defaults to today in tz"),
    ] = None,
    month: Annotated[
        int | None,
        Query(ge=1, le=12, description="Calendar month to review; defaults to today in tz"),
    ] = None,
    tz: Annotated[
        NonNulStr | None,
        Query(
            max_length=64,
            description="IANA timezone id so month boundaries align to the reader's local calendar",
        ),
    ] = None,
):
    """Private month-in-review aggregation for the calling reader."""
    tz_info = _parse_timezone(tz)
    return MonthReviewResponse(
        **(await reader_service.reader_month_review(db, current_reader.id, year=year, month=month, tz=tz_info))
    )


@router.get("/me/year-review", response_model=YearReviewResponse)
async def reader_year_review(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    year: Annotated[
        int | None,
        Query(ge=2000, le=2100, description="Calendar year to review; defaults to today in tz"),
    ] = None,
    tz: Annotated[
        NonNulStr | None,
        Query(
            max_length=64,
            description="IANA timezone id so year boundaries align to the reader's local calendar",
        ),
    ] = None,
):
    """Private year-in-review aggregation for the calling reader."""
    tz_info = _parse_timezone(tz)
    return YearReviewResponse(**(await reader_service.reader_year_review(db, current_reader.id, year=year, tz=tz_info)))


class HistoryImportItem(BaseModel):
    """One device-local read to merge into the server history.

    ``slug`` identifies the post and ``viewed_at`` is the guest's read instant
    as naive UTC, preserved when newer than any server row.
    """

    slug: Annotated[NonNulStr, Field(min_length=1, max_length=150, description="public post slug")]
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


@router.post("/me/history/import", response_model=HistoryImportResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def import_reading_history(
    request: Request,  # noqa: ARG001
    body: HistoryImportRequest,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Merge the device-local reading trail into this reader's server history.

    Guests record reads to the localStorage trail; after
    sign-in the /history page reads the server trail and those device records
    silently disappear. This idempotent, merge-by-slug
    bulk upsert preserves each record's original read time and only ever
    imports publicly visible posts (drafts/scheduled never leak — the same
    invariant as every other history read path).
    """
    imported, skipped = await reader_service.import_reader_history(
        db,
        current_reader.id,
        [(item.slug, item.viewed_at) for item in body.items],
    )
    return HistoryImportResponse(imported=imported, skipped=skipped)


@router.get("/me/history/{post_id}", response_model=ReadingPositionResponse)
async def reading_position(
    post_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """A reader's saved resume position for a public post.

    Returns the last scroll offset the reader saved for this post (or null when
    they never viewed it) so the post page can drop them back where they left
    off. Same public-post guard as the record path — a post that went dark is
    uniformly 404 and cannot be positioned (no draft oracle). The position is
    auth-scoped to the reader; it never appears in the public post payload.
    """
    post = await db.get(models.Post, post_id)
    if not post or not reader_service.is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    row = await reader_service.get_reading_history(db, current_reader.id, post.id)
    return ReadingPositionResponse(
        post_id=post_id,
        scroll_position=row.scroll_position if row else None,
        scroll_fraction=row.scroll_fraction if row else None,
    )


@router.post("/me/history/{post_id}", response_model=RecordHistoryResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def record_reading_view(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    body: RecordHistoryRequest | None = None,
):
    """Record a view on a public post (idempotent upsert).

    ``body`` is optional: omit it (or send ``scroll_position: null``) for a
    plain view that refreshes ``viewed_at`` without touching the saved resume
    position; send an explicit ``scroll_position`` to update it.
    ``scroll_fraction`` updates the cross-viewport resume
    fraction the same way. Drafts/scheduled/unknown posts are uniformly 404 —
    no draft-existence oracle (same guard as the bookmark/comment paths).
    """
    post = await db.get(models.Post, post_id)
    if not post or not reader_service.is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    scroll_position = body.scroll_position if body is not None else None
    scroll_fraction = body.scroll_fraction if body is not None else None
    row, created = await reader_service.record_reading_history(
        db,
        current_reader.id,
        post.id,
        scroll_position,
        scroll_fraction=scroll_fraction,
    )
    return RecordHistoryResponse(post_id=row.post_id, already_existed=not created)


@router.delete("/me/history", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def clear_reading_history(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Clear the reader's entire reading history. Idempotent (no-op if empty)."""
    await reader_service.clear_reader_history(db, current_reader.id)
    return None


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
    total_pages: int = 1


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
    total_pages: int = 1


def _comment_status(c: models.Comment) -> Literal["pending", "approved", "rejected"]:
    if c.is_approved:
        return "approved"
    if c.reviewed_at is not None:
        return "rejected"
    return "pending"


# Statuses accepted by GET /api/reader/me/comments.
VALID_READER_COMMENT_STATUSES = ("all", "pending", "approved", "rejected")


@router.get("/me/comments", response_model=ReaderCommentListResponse)
async def list_my_comments(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    status: Annotated[str, Query(description="all | pending | approved | rejected")] = "all",
    q: Annotated[str | None, Query(max_length=200, description="content keyword filter")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """The reader's own comment history with a status filter + pagination.

    A moderated blog hides pending/rejected comments from everyone but their
    author; this endpoint shows the caller's own comments with a derived
    status (pending / approved / rejected) plus the post they were left on so
    the frontend can link back. Anonymous readers have no history. ``status``
    is whitelisted and unknown values are rejected with 422;
    ``q`` (optional) filters to comments whose content matches the term
    (escape-aware, same pattern as history recall-search).
    """
    if status not in VALID_READER_COMMENT_STATUSES:
        raise HTTPException(status_code=422, detail=f"status must be one of {list(VALID_READER_COMMENT_STATUSES)}")
    comments, total = await reader_service.get_reader_comments(
        db, current_reader.id, status=status, page=page, limit=limit, q=q
    )
    # Batch-load the posts once in a single query instead of db.get per comment
    # (many comments share a post) — one in_() query, not up to 100.
    post_ids = {c.post_id for c in comments}
    posts_by_id = {}
    if post_ids:
        rows = (await db.execute(select(models.Post).where(models.Post.id.in_(post_ids)))).scalars().all()
        posts_by_id = {p.id: p for p in rows}
    items = []
    for c in comments:
        base = schemas.CommentPublic.model_validate(c).model_dump()
        post = posts_by_id.get(c.post_id)
        items.append(
            ReaderCommentItem(
                **base,
                status=_comment_status(c),
                post=(
                    schemas.CommentPostBrief(
                        id=post.id,
                        title=post.title,
                        slug=post.slug,
                    )
                    if post
                    else None
                ),
            )
        )
    return ReaderCommentListResponse(items=items, **pagination_dict(total, page, limit))


@router.get("/me/discussions", response_model=ParticipatedDiscussionListResponse)
async def list_my_discussions(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """Threads this reader participated in (publicly-visible posts only)."""
    rows, total = await reader_service.list_reader_participated_discussions(
        db, current_reader.id, page=page, limit=limit
    )
    return ParticipatedDiscussionListResponse(
        items=[
            ParticipatedDiscussionItem(
                post=schemas.CommentPostBrief(id=post.id, title=post.title, slug=post.slug),
                my_comment_count=my_count,
                approved_comment_count=approved_count,
                last_activity_at=last_activity,
                subscribed=subscribed,
            )
            for post, my_count, approved_count, last_activity, subscribed in rows
        ],
        **pagination_dict(total, page, limit),
    )


@router.delete("/me/comments/{comment_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_my_comment(
    request: Request,  # noqa: ARG001
    comment_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete one of the reader's own comments (any status).

    Scoped to the caller: another reader's comment (or a missing id) is a 404,
    indistinguishable from a non-existent resource so comment ids are not
    enumerable. Admin delete (DELETE /api/comments/{id}) is unchanged. When the
    comment has replies they are reparented (reader_service.delete_reader_comment) so the
    thread stays coherent.
    """
    try:
        deleted = await reader_service.delete_reader_comment(db, comment_id, current_reader.id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not deleted:
        raise HTTPException(status_code=404, detail="Comment not found")
    return None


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


@router.patch("/me/comments/{comment_id}", response_model=schemas.CommentPublic)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def edit_my_comment(
    request: Request,  # noqa: ARG001
    comment_id: IdInt,
    edit: ReaderCommentEdit,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Edit one of the reader's own comments (any status).

    Ownership-scoped exactly like delete: another reader's comment (or a
    missing id) is a 404 so comment ids are not enumerable. Only ``content``
    may change (post_id/parent_id/identity are preserved); the body is stored
    raw and re-rendered through the sanitized markdown pipeline, and
    ``edited_at`` is stamped.

    Moderation re-entry (security review): the edit resets approval because it
    replaces public content; the second return value reports whether the
    comment was public before the edit. Re-apply the same verified-reader trust
    tier as comment create — with auto-approve enabled an edited
    comment republishes immediately (consistent with how that tier treats new
    comments), otherwise it waits for a moderator exactly like a fresh comment.
    Approval notifications fire only when the edit genuinely brings the comment
    onto the public surface for the first time: a comment that was already
    approved never left it, so its subscribers were notified on the original
    publication and a mere edit must not re-fan out reply + thread
    notifications.
    """
    updated, was_public = await reader_service.update_reader_comment(db, comment_id, current_reader.id, edit.content)
    if not updated:
        raise HTTPException(status_code=404, detail="Comment not found")
    if (
        not await comment_blocklist.content_is_blocked(db, updated.content)
        and updated.reader_id is not None
        and await reader_service.boolean_setting(
            db, "auto_approve_reader_comments", settings.auto_approve_reader_comments
        )
    ):
        approved = await reader_service.approve_comment(db, updated.id, approved=True)
        if approved is not None:
            if not was_public:
                await _notify_comment_approved(db, approved)
            return approved
    return updated


# Reader notification inbox
# ---------------------------------------------------------------------------


NotificationKind = Literal["new_post", "series_new_part", "reply", "thread_comment", "mention", "reader_comment"]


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
    total_pages: int = 1


class NotificationClearReadResponse(BaseModel):
    deleted: int


@router.get("/me/notifications", response_model=NotificationListResponse)
async def list_my_notifications(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    unread: Annotated[bool, Query(description="filter to unread notifications only")] = False,
    kind: Annotated[NotificationKind | None, Query(description="filter to one notification kind")] = None,
):
    """The signed-in reader's durable notification inbox, newest first.

    Unlike the fire-and-forget browser push, these rows are persisted at the
    same dispatch points (new post in a followed series/category, reply to the
    reader's comment, new comment on a followed thread) so a reader can review
    activity they missed. ``unread`` filters to not-yet-read rows; ``kind``
    narrows to one notification source; ``unread`` in the response is the total
    unread count for the badge regardless of the filter. Auth-scoped; the global
    middleware defaults these to no-store.

    """
    items, total = await reader_service.list_reader_notifications(
        db, current_reader.id, page=page, limit=limit, unread_only=unread, kind=kind
    )
    unread_count = await reader_service.unread_notification_count(db, current_reader.id)
    return NotificationListResponse(
        items=[
            NotificationItem(
                id=n.id,
                kind=n.kind,
                title=n.title,
                body=n.body,
                url=n.url,
                read=n.read_at is not None,
                created_at=n.created_at,
            )
            for n in items
        ],
        unread=unread_count,
        **pagination_dict(total, page, limit),
    )


@router.post("/me/notifications/{notification_id}/read", response_model=NotificationItem)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def mark_notification_read(
    request: Request,  # noqa: ARG001
    notification_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Mark one of the reader's notifications read. 404 if not theirs."""
    ok = await reader_service.mark_reader_notification_read(db, current_reader.id, notification_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Notification not found")
    row = await db.get(models.ReaderNotification, notification_id)
    if row is None:
        # mark_reader_notification_read reported an owned row but it vanished in
        # the same session (concurrent clear); surface 404 instead of an
        # unhandled assert.
        raise HTTPException(status_code=404, detail="Notification not found")
    return NotificationItem(
        id=row.id,
        kind=row.kind,
        title=row.title,
        body=row.body,
        url=row.url,
        read=row.read_at is not None,
        created_at=row.created_at,
    )


@router.delete("/me/notifications/read", response_model=NotificationClearReadResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def clear_read_notifications(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete all already-read notifications for the signed-in reader."""
    deleted = await reader_service.clear_read_reader_notifications(db, current_reader.id)
    return NotificationClearReadResponse(deleted=deleted)


@router.delete("/me/notifications/{notification_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_notification(
    request: Request,  # noqa: ARG001
    notification_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete one of the reader's inbox rows. 404 if not theirs.

    The inbox is durable but consumers had no way to prune it — mark
    read/read-all clear the badge, rows accumulate forever. This removes exactly
    one of the reader's own notifications (reader_id-scoped like every reader
    table), so an unknown or another reader's id is a 404, never a cross-reader
    delete.
    """
    ok = await reader_service.delete_reader_notification(db, current_reader.id, notification_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Notification not found")


@router.post("/me/notifications/read-all", response_model=NotificationReadAllResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def mark_all_notifications_read(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Mark every unread notification read; returns the count updated."""
    updated = await reader_service.mark_all_reader_notifications_read(db, current_reader.id)
    return {"updated": updated}


# Reader notification preferences
# ---------------------------------------------------------------------------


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


def _notification_prefs_payload(prefs: models.ReaderNotificationPref) -> NotificationPrefs:
    digest_language: Literal["zh", "en"] | None = None
    if prefs.digest_language in ("zh", "en"):
        digest_language = prefs.digest_language
    return NotificationPrefs(
        new_post=prefs.new_post,
        reply=prefs.reply,
        thread_comment=prefs.thread_comment,
        mention=prefs.mention,
        reader_comment=prefs.reader_comment,
        email_new_post=prefs.email_new_post,
        email_reply=prefs.email_reply,
        email_thread_comment=prefs.email_thread_comment,
        email_mention=prefs.email_mention,
        email_weekly_digest=prefs.email_weekly_digest,
        email_monthly_recap=prefs.email_monthly_recap,
        digest_language=digest_language,
    )


class NotificationDigestLanguageUpdate(BaseModel):
    language: Literal["zh", "en"] | None = None


@router.put("/me/notification-preferences/digest-language", response_model=NotificationPrefs)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_my_notification_digest_language(
    request: Request,  # noqa: ARG001
    payload: NotificationDigestLanguageUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Set or clear the reader's weekly-digest content-language filter."""
    prefs = await reader_service.set_reader_digest_language(db, current_reader.id, payload.language)
    return _notification_prefs_payload(prefs)


@router.get("/me/notification-preferences", response_model=NotificationPrefs)
async def get_my_notification_prefs(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The signed-in reader's per-kind notification opt-outs, all-on by default.

    Auth-scoped like the inbox; the global middleware defaults these to no-store
    (per-reader data). Materializes an all-on row on first read so the response
    is always the full object.
    """
    prefs = await reader_service.get_reader_notification_prefs(db, current_reader.id)
    return _notification_prefs_payload(prefs)


@router.patch("/me/notification-preferences", response_model=NotificationPrefs)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_my_notification_pref(
    request: Request,  # noqa: ARG001
    payload: NotificationPrefUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Toggle one notification kind for the signed-in reader. 422 on unknown kind.

    A kind turned off stops it at every dispatch point — the reader gets neither
    a durable inbox row nor a browser push for that kind. Returns the full
    updated preferences.
    """
    prefs = await reader_service.set_reader_notification_kind(db, current_reader.id, payload.kind, payload.enabled)
    if prefs is None:
        raise HTTPException(status_code=422, detail=f"Unknown notification kind: {payload.kind}")
    return _notification_prefs_payload(prefs)


class ReaderLocaleUpdate(BaseModel):
    """Body for PUT /me/locale: the reader's notification-copy language.

    Only the two frontend locale codes are accepted; anything
    else is a 422 rather than a silently-stored unknown value.
    """

    locale: Literal["en", "zh"]


@router.put("/me/locale", response_model=ReaderLocaleUpdate)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def set_my_reader_locale(
    request: Request,  # noqa: ARG001
    payload: ReaderLocaleUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Set the reader's notification-copy language.

    The fan-out picks the reader's durable inbox titles + email copy from this
    stored value (default zh when never set). The UI language switcher calls
    this when a signed-in reader changes their language, so an English reader
    stops receiving 新文章发布 / 系列更新 rows and emails immediately.
    """
    await reader_service.set_reader_locale(db, current_reader.id, payload.locale)
    return payload


# ---------------------------------------------------------------------------
# Reader passage highlights: a signed-in reader
# saves an exact passage from a post, optionally with a private note.
# ---------------------------------------------------------------------------


@router.get("/me/highlights", response_model=schemas.ReaderHighlightListResponse)
async def list_my_highlights(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    post_id: Annotated[int | None, Query(ge=1, description="Narrow to one post's highlights")] = None,
):
    """The reader's saved passages (newest first), each with its post link.

    Private to the reader (unlike the public_likes axis). Bounded
    paging like the bookmark list so setup/merge calls never load every row.
    Pass ``post_id`` to fetch only one post's passages (the article page does
    this to render in-context highlights without pulling the whole list).
    """
    rows, total = await reader_service.list_reader_highlights(
        db, current_reader.id, page=page, limit=limit, post_id=post_id
    )
    return schemas.ReaderHighlightListResponse(
        items=[schemas.ReaderHighlightItem.from_highlight(hl, post) for hl, post in rows],
        **pagination_dict(total, page, limit),
    )


@router.post("/me/highlights", response_model=schemas.ReaderHighlightItem, status_code=201)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def add_highlight(
    request: Request,  # noqa: ARG001
    payload: schemas.ReaderHighlightCreate,
    response: Response,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Save a passage from a public post. Idempotent: 201 on first save, 200
    when the reader already highlighted that exact text on the post.
    """
    post = await db.get(models.Post, payload.post_id)
    if not post or not reader_service.is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    hl, created = await reader_service.add_reader_highlight(
        db, current_reader.id, post.id, payload.text.strip(), payload.note
    )
    response.status_code = 201 if created else 200
    return schemas.ReaderHighlightItem.from_highlight(hl, post)


@router.patch("/me/highlights/{highlight_id}", response_model=schemas.ReaderHighlightItem)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_highlight(
    request: Request,  # noqa: ARG001
    highlight_id: int,
    payload: schemas.ReaderHighlightUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update a highlight's private note and/or public sharing switch (owner-only)."""
    hl = await reader_service.update_reader_highlight(
        db,
        current_reader.id,
        highlight_id,
        note=payload.note,
        note_provided="note" in payload.model_fields_set,
        is_public=payload.is_public,
        public_provided="is_public" in payload.model_fields_set,
    )
    if hl is None:
        raise HTTPException(status_code=404, detail="Highlight not found")
    post = await db.get(models.Post, hl.post_id)
    return schemas.ReaderHighlightItem.from_highlight(hl, post)


@router.delete("/me/highlights/{highlight_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_highlight(
    request: Request,  # noqa: ARG001
    highlight_id: int,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete a highlight (owner-only; 204 no-op if absent/not owned)."""
    await reader_service.delete_reader_highlight(db, current_reader.id, highlight_id)
