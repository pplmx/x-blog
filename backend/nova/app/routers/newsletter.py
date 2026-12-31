"""Public guest-newsletter endpoints.

An anonymous visitor who just wants "email me new posts" (no account, no
comment) subscribes with an email address. Double opt-in: ``/subscribe``
records the address and emails a confirmation link carrying a per-subscriber
token; the address receives NO new-post email until ``/confirm`` is posted with
that token. ``/unsubscribe`` flips the consent off via the same token, so a
per-address revoked consent stays permanent without an account.

Security posture (mirroring existing no-oracle patterns):

- ``subscribe`` always returns the SAME body whether the address is new, was
  already subscribed, or was unsubscribed before — it is not an email-existence
  oracle (same non-oracle stance as reader register / password-reset request).
  It deliberately never reveals whether a second confirmation email was sent.
- ``token`` is a random opaque secret only the emailed link carries (stored,
  not derivable; mirror of Comment.reply_notify_token). ``confirm`` /
  ``unsubscribe`` with an unknown token are 404 — indistinguishable from
  "nothing was ever subscribed at this address" for a random guess.
- ``confirm``/``unsubscribe`` are idempotent (a twice-clicked link is a 200),
  so a mail client that re-opens the link can never error.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, schemas
from app.core.config import ContentLanguage
from app.core.database import get_db
from app.core.pagination import pagination_dict
from app.infra.limiter import RATE_LIMIT_NEWSLETTER, RATE_LIMIT_READ, RATE_LIMIT_WRITE, limiter
from app.schemas import IdInt, NonNulStr, PageInt
from app.services import newsletter as newsletter_service
from app.services import newsletter_archive as newsletter_archive_service

router = APIRouter(prefix="/api/newsletter", tags=["newsletter"])


def _newsletter_http_error(error: newsletter_service.NewsletterError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail=error.detail)


# Bounded like the shared email writers (max_length 254 matches the model
# column and EMAIL_PATTERN keeps garbage out of the subscriber table).
EMAIL_PATTERN = schemas.EMAIL_PATTERN


class NewsletterSubscribeBody(BaseModel):
    email: Annotated[NonNulStr, Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)]
    # Optional cadence: True chooses the weekly digest over
    # per-post mail, stored on the new row. Default stays per-post; a resubscribed
    # existing address keeps whatever cadence it already had (never re-flipped).
    digest_weekly: bool = False
    # Optional weekly-digest content-language filter (None = all languages).
    digest_language: ContentLanguage | None = None

    @field_validator("email", mode="before")
    @classmethod
    def strip_email(cls, value: object) -> object:
        # Whitespace-only / padded input is normalized before pattern+length
        # validation (schemas._strip_blank runs for the shared comment/reader
        # writers; the newsletter must agree so "  a@b.co  " is not persisted).
        return schemas._strip_blank(value) if isinstance(value, str) else value


class NewsletterTokenBody(BaseModel):
    token: Annotated[NonNulStr, Field(max_length=64)]


class NewsletterDigestBody(BaseModel):
    token: Annotated[NonNulStr, Field(max_length=64)]
    enabled: bool


class NewsletterSubscribeResponse(BaseModel):
    """Uniform double-opt-in acknowledgement (never an email oracle)."""

    subscribed: bool
    message: str


class NewsletterConfirmResponse(BaseModel):
    """Confirmation result with the address's real cadence and language."""

    confirmed: bool
    digest_weekly: bool
    digest_language: ContentLanguage | None = None


class NewsletterUnsubscribeResponse(BaseModel):
    """Idempotent unsubscribe acknowledgement."""

    unsubscribed: bool


class NewsletterDigestResponse(BaseModel):
    """The cadence now stored for the token's address."""

    digest_weekly: bool


class NewsletterDigestLanguageBody(BaseModel):
    token: Annotated[NonNulStr, Field(max_length=64)]
    language: ContentLanguage | None = None


class NewsletterDigestLanguageResponse(BaseModel):
    digest_language: ContentLanguage | None = None


class NewsletterArchivePost(BaseModel):
    """One public post inside a weekly archive issue."""

    id: int
    title: str
    slug: str
    excerpt: str | None = None
    language: str
    published_at: datetime


class NewsletterArchiveIssue(BaseModel):
    """One Monday-Sunday issue grouped in the site's digest timezone."""

    week_number: int
    week_start: date
    week_end: date
    posts: list[NewsletterArchivePost]


class NewsletterArchiveResponse(BaseModel):
    issues: list[NewsletterArchiveIssue]
    pagination: schemas.PaginationMeta


@router.get("/archive", response_model=NewsletterArchiveResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def newsletter_archive(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=50, description="issues per page")] = 10,
    language: Annotated[ContentLanguage | None, Query(description="filter archive posts by language")] = None,
):
    """Public weekly newsletter archive grouped from published posts.

    Contains no subscriber or delivery data; empty weeks are omitted and the
    page envelope follows the shared pagination contract.
    """
    issues, total = await newsletter_archive_service.list_archive_issues(db, page=page, limit=limit, language=language)
    return {
        "issues": issues,
        "pagination": pagination_dict(total, page, limit),
    }


@router.post("/subscribe", response_model=NewsletterSubscribeResponse, status_code=202)
@limiter.limit(f"{RATE_LIMIT_NEWSLETTER}/minute")
async def newsletter_subscribe(
    request: Request,  # noqa: ARG001 — slowapi injects for the rate-limit key
    body: NewsletterSubscribeBody,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Record the email and send a double opt-in confirmation link.

    One generic message regardless of outcome (no existence oracle). The
    confirmation email carries a fresh per-subscriber token; a resubscribed or
    already-existing address keeps its row (unique constraint) — no duplicate
    rows can ever be created.

    Anti-abuse (security review): the confirmation email fires ONLY when a NEW
    row is created or an explicitly UNSUBSCRIBED one re-subscribes. A pending or
    confirmed address is never re-emailed, so a single attacker cannot turn
    each of N subscribe calls into N outbound mails to a victim address — the
    unauthenticated entry is also on a dedicated tight per-IP bucket
    (``RATE_LIMIT_NEWSLETTER``), not the looser write bucket. The unsubscribed
    re-subscribe branch is required consent semantics: reactivation
    needs a FRESH double-opt-in, never a replay of the cancelled address's old
    confirmation link.
    """
    await newsletter_service.subscribe(
        db,
        body.email,
        body.digest_weekly,
        body.digest_language,
    )
    return {"subscribed": True, "message": newsletter_service.SUBSCRIBE_MESSAGE}


@router.post("/confirm", response_model=NewsletterConfirmResponse, status_code=200)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def newsletter_confirm(
    request: Request,  # noqa: ARG001
    body: NewsletterTokenBody,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Activate an address after its confirmation link is clicked.

    Idempotent (a second click with the same token is a 200); an unknown token
    is 404 so comment-id-style enumeration is impossible.
    """
    try:
        row = await newsletter_service.confirm_subscription(db, body.token)
    except newsletter_service.NewsletterError as exc:
        raise _newsletter_http_error(exc) from exc
    # The cadence is returned so the confirm page can show the address's real
    # state (a digest_weekly opt-in at subscribe time shows as such, not as an
    # unchecked per-post default) — not an oracle: only the token holder sees
    # it.
    return {
        "confirmed": True,
        "digest_weekly": row.digest_weekly,
        "digest_language": row.digest_language,
    }


@router.post("/unsubscribe", response_model=NewsletterUnsubscribeResponse, status_code=200)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def newsletter_unsubscribe(
    request: Request,  # noqa: ARG001
    body: NewsletterTokenBody,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Flip an address's newsletter consent off via its emailed token.

    Idempotent (a second click with the same token is a 200); an unknown token
    is 404. The row + token stay so a stale link keeps working and the address
    is not re-emailed new posts.
    """
    try:
        await newsletter_service.unsubscribe(db, body.token)
    except newsletter_service.NewsletterError as exc:
        raise _newsletter_http_error(exc) from exc
    return {"unsubscribed": True}


@router.post("/digest-language", response_model=NewsletterDigestLanguageResponse, status_code=200)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def newsletter_digest_language(
    request: Request,  # noqa: ARG001
    body: NewsletterDigestLanguageBody,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Set one token's weekly-digest content-language preference."""
    try:
        await newsletter_service.set_digest_language(db, body.token, body.language)
    except newsletter_service.NewsletterError as exc:
        raise _newsletter_http_error(exc) from exc
    return {"digest_language": body.language}


@router.post("/digest", response_model=NewsletterDigestResponse, status_code=200)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def newsletter_digest(
    request: Request,  # noqa: ARG001
    body: NewsletterDigestBody,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Flip one address's cadence between per-post mail and the weekly digest.

    Token-gated exactly like confirm/unsubscribe — an unknown token is 404
    (indistinguishable from never-subscribed, no oracle) and the toggle is
    idempotent (a twice-clicked link is a 200). ``enabled=False`` returns the
    address to the per-post channel; ``digest_weekly`` subscribers are served
    by the weekly digest job instead of the per-post fan-out.
    """
    try:
        await newsletter_service.set_digest(db, body.token, body.enabled)
    except newsletter_service.NewsletterError as exc:
        raise _newsletter_http_error(exc) from exc
    return {"digest_weekly": body.enabled}


# Admin subscriber management
# ---------------------------------------------------------------------------
# The public surface (subscribe/confirm/unsubscribe) has no operator view: an
# admin cannot see who is on the list, how many are confirmed vs pending, or
# remove an address. These admin-scoped endpoints fill that gap. Additive and
# separate from the public token flow — DELETE removes the row AND its token,
# so a subsequently posted token is a 404 (indistinguishable from
# never-subscribed, no oracle).

admin_router = APIRouter(prefix="/api/admin/newsletter", tags=["newsletter"])


class AdminSubscriberItem(BaseModel):
    """One newsletter subscriber as the admin list serializes it."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    is_confirmed: bool
    # Exposed so an operator can see why a confirmed address is NOT in the
    # per-post fan-out (it chose the weekly digest).
    digest_weekly: bool = False
    created_at: datetime | None = None
    confirmed_at: datetime | None = None
    unsubscribed_at: datetime | None = None


class AdminSubscriberListResponse(BaseModel):
    items: list[AdminSubscriberItem]
    pagination: dict[str, int]


@admin_router.get("/subscribers", response_model=AdminSubscriberListResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_list_subscribers(
    request: Request,  # noqa: ARG001
    _current_user: Annotated[auth.User, Depends(auth.get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
    status: Annotated[
        str | None, Query(pattern="^(confirmed|pending)$", description="filter by confirmation state")
    ] = None,
    q: Annotated[NonNulStr | None, Query(max_length=254, description="case-insensitive email substring")] = None,
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    """List newsletter subscribers, newest first, with status/search filters."""
    rows, total = await newsletter_service.list_admin_subscribers(
        db,
        status=status,
        q=q,
        page=page,
        limit=limit,
    )
    return {
        "items": [AdminSubscriberItem.model_validate(r) for r in rows],
        "pagination": pagination_dict(total, page, limit),
    }


class AdminDigestOverviewResponse(BaseModel):
    """The operator-facing reading surface for the weekly digest.

    Complements the ``send-weekly`` trigger with the numbers that say whether
    the digest is alive: how many readers and guests opted into the weekly
    cadence, when a digest last actually went out, and how many posts the
    rolling window would contain right now.
    """

    reader_digest_subscribers: int
    guest_digest_subscribers: int
    #: Max digest_sent_at across reader prefs and newsletter rows (naive UTC —
    #: reads with the same zone-less convention as the digest stamps); null
    #: when nothing has ever been delivered.
    last_sent_at: datetime | None
    #: Public posts whose effective publish time falls in the digest window
    #: (``collect_digest_posts`` length) — the superset a send is capped by
    #: (per-recipient windows can shrink to their own ``digest_sent_at``).
    window_posts: int


@admin_router.get("/digest/overview", response_model=AdminDigestOverviewResponse)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def admin_digest_overview(
    request: Request,  # noqa: ARG001
    _current_user: Annotated[auth.User, Depends(auth.get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Report the weekly digest's current state.

    Read-only monitoring surface next to ``POST /api/admin/digests/send-weekly``:
    reader + guest subscriber counts on the weekly cadence, the last delivery
    timestamp, and the number of posts the rolling window would carry. No mail
    is sent, no locks taken, nothing stamped — pure aggregation, safe to poll.
    """
    overview = await newsletter_service.digest_overview(db)
    return AdminDigestOverviewResponse(
        reader_digest_subscribers=overview.reader_digest_subscribers,
        guest_digest_subscribers=overview.guest_digest_subscribers,
        last_sent_at=overview.last_sent_at,
        window_posts=overview.window_posts,
    )


@admin_router.delete("/subscribers/{subscriber_id}", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def admin_delete_subscriber(
    request: Request,  # noqa: ARG001
    subscriber_id: IdInt,
    _current_user: Annotated[auth.User, Depends(auth.get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove a newsletter subscriber (row + token) entirely.

    For a subscriber who asked to be removed (and lost their token) or an
    address someone else subscribed. The row is gone, so that address is never
    re-emailed new posts and a subsequently posted token is a 404.
    """
    try:
        await newsletter_service.delete_subscriber(db, subscriber_id)
    except newsletter_service.NewsletterError as exc:
        raise _newsletter_http_error(exc) from exc
    return None
