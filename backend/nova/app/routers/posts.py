from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models, schemas
from app.auth import User, get_current_admin
from app.core.conditional import conditional_json
from app.core.config import ContentLanguage, settings
from app.core.database import get_db
from app.core.exceptions import value_error_status
from app.core.pagination import pagination_dict
from app.infra import shared_cache
from app.infra.emailer import send_guest_thread_confirm_email
from app.infra.limiter import RATE_LIMIT_NEWSLETTER, RATE_LIMIT_READ, RATE_LIMIT_WRITE, limiter
from app.media.image_metadata import image_metadata_for_content
from app.middleware.logging import get_logger
from app.schemas import EMAIL_PATTERN, IdInt, NonNulStr, PageInt
from app.services import post_feedback as post_feedback_service
from app.services import post_updates as post_updates_service
from app.services import posts as posts_service
from app.services import translations as translations_service

logger = get_logger(__name__)

router = APIRouter(prefix="/api/posts", tags=["posts"])


class PostSubscriptionStatus(BaseModel):
    """Whether the signed-in reader follows a post's comment thread."""

    post_id: int
    subscribed: bool


@router.get("/archive", response_model=list[schemas.ArchiveEntry])
async def get_archive(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    language: ContentLanguage | None = None,
):
    """Date-based archive index: (year, month, count) buckets newest-first."""
    rows = await posts_service.get_archive(db, language=language)
    entries = [schemas.ArchiveEntry(year=y, month=m, count=c) for y, m, c in rows]
    return conditional_json([e.model_dump(mode="json") for e in entries], request)


@router.get("", response_model=schemas.PostListResponse)
async def list_posts(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    page: PageInt = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    category_id: IdInt | None = None,
    tag_id: IdInt | None = None,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
    language: ContentLanguage | None = None,
):
    # Fire the scheduled-post publish-time fan-out even on
    # a cache hit: the crossing has no write-time trigger, so the list read is
    # one of the first public surfaces to notice it. Cheap indexed no-op when
    # nothing crossed; exactly-once per post by the durable stamp.
    await posts_service.maybe_notify_due_scheduled_posts(db)
    cache_key = (page, limit, category_id, tag_id, year, month, language)
    cached = await shared_cache.get("posts", cache_key)
    if cached is not None:
        return conditional_json(cached, request)

    cache_version = await shared_cache.version("posts")
    skip = (page - 1) * limit
    posts, total = await posts_service.get_posts(
        db,
        skip=skip,
        limit=limit,
        category_id=category_id,
        tag_id=tag_id,
        year=year,
        month=month,
        language=language,
    )

    # model_validate (not __init__) applies from_attributes, converting the
    # ORM Post objects into PostList/PaginationMeta Pydantic models like
    # FastAPI does internally. We then dump to a plain dict for caching so
    # no live ORM objects survive across the per-request Session.
    response = schemas.PostListResponse.model_validate(
        {
            "items": posts,
            "pagination": pagination_dict(total, page, limit),
        }
    )
    serialized = response.model_dump(mode="json")
    await shared_cache.set_value("posts", cache_key, serialized, expected_version=cache_version)
    return conditional_json(serialized, request)


@router.get("/{slug}/updates", response_model=schemas.PostUpdateHistory)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_post_updates(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_READ)
    slug: str,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Public, non-sensitive update summary for a published post (default off)."""
    if not settings.post_updates_enabled:
        raise HTTPException(status_code=404, detail="Post updates are disabled")
    post, redirect_target = await posts_service.resolve_public_post_slug(db, slug)
    if post is None:
        if redirect_target:
            raise HTTPException(
                status_code=404,
                detail="Post not found",
                headers={"X-Redirect-To": f"/posts/{redirect_target}"},
            )
        raise HTTPException(status_code=404, detail="Post not found")
    entries = await post_updates_service.list_public_updates(db, post)
    return schemas.PostUpdateHistory(slug=post.slug, updated_at=post.updated_at, entries=entries)


@router.get("/{slug}/translation", response_model=schemas.PostTranslationPair)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_post_translation(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_READ)
    slug: str,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Publicly-visible paired translation for side-by-side bilingual reading."""
    post, redirect_target = await posts_service.resolve_public_post_slug(db, slug)
    if post is None:
        if redirect_target:
            raise HTTPException(
                status_code=404,
                detail="Post not found",
                headers={"X-Redirect-To": f"/posts/{redirect_target}"},
            )
        raise HTTPException(status_code=404, detail="Post not found")
    peer = await translations_service.public_translation_peer(db, post)
    if peer is None:
        raise HTTPException(status_code=404, detail="Translation not available")
    pair = schemas.TranslationPairPost.model_validate(peer)
    pair.image_metadata = image_metadata_for_content(peer.content)
    return schemas.PostTranslationPair(post=pair)


@router.post("/{slug}/feedback", response_model=schemas.PostFeedbackCounts)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def submit_post_feedback(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_WRITE)
    slug: str,
    vote: schemas.PostFeedbackVote,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Record one anonymous aggregate helpfulness vote for a public post."""
    post, redirect_target = await posts_service.resolve_public_post_slug(db, slug)
    if post is None:
        if redirect_target:
            raise HTTPException(
                status_code=404,
                detail="Post not found",
                headers={"X-Redirect-To": f"/posts/{redirect_target}"},
            )
        raise HTTPException(status_code=404, detail="Post not found")
    helpful, unhelpful = await post_feedback_service.record_vote(db, post.id, helpful=vote.helpful)
    return schemas.PostFeedbackCounts(helpful_count=helpful, unhelpful_count=unhelpful)


@router.get("/{slug}", response_model=schemas.PostDetail)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def get_post(
    request: Request,  # noqa: ARG001 — keyed by the rate limiter (RATE_LIMIT_READ)
    response: Response,
    slug: str,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    post, redirect_target = await posts_service.resolve_public_post_slug(db, slug)
    # Drafts and not-yet-published scheduled posts are invisible to the public.
    if post is None:
        if redirect_target:
            raise HTTPException(
                status_code=404,
                detail="Post not found",
                headers={"X-Redirect-To": f"/posts/{redirect_target}"},
            )
        raise HTTPException(status_code=404, detail="Post not found")
    await posts_service.maybe_notify_due_scheduled_posts(db)
    response.headers["X-API-Version"] = "1"
    detail = schemas.PostDetail.model_validate(post)
    detail.image_metadata = image_metadata_for_content(post.content)
    detail.ai_assisted = bool(post.ai_assisted or False)
    public_translations = await translations_service.public_translations(db, post)
    detail.translations = [
        schemas.PublicTranslationLink.model_validate(translation) for translation in public_translations
    ]
    detail.missing_translation_languages = translations_service.missing_public_translation_languages(
        post, public_translations
    )
    detail.helpful_count, detail.unhelpful_count = await post_feedback_service.get_counts(db, post.id)
    return detail


@router.post("", response_model=schemas.Post, status_code=status.HTTP_201_CREATED)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def create_post(
    request: Request,  # noqa: ARG001
    post: schemas.PostCreate,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    existing = await posts_service.get_post_by_slug(db, post.slug)
    if existing:
        raise HTTPException(status_code=409, detail="Slug already exists")
    try:
        # Author attribution: default to the writing admin,
        # the same semantics as the admin-posts route — never a post silently
        # without an author when the writer is known.
        return await posts_service.create_post(db, post, author_id=post.author_id or _current_user.id)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e


@router.put("/{post_id}", response_model=schemas.Post)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    post: schemas.PostUpdate,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        db_post = await posts_service.update_post(db, post_id, post)
    except translations_service.TranslationError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e
    if not db_post:
        raise HTTPException(status_code=404, detail="Post not found")
    return db_post


@router.delete("/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_post(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    _current_user: Annotated[User, Depends(get_current_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        success = await posts_service.delete_post(db, post_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not success:
        raise HTTPException(status_code=404, detail="Post not found")


@router.post("/{post_id}/view", response_model=schemas.Post)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def increment_views(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Increment the view count for a post."""
    # Only count views for publicly visible posts (drafts are 404).
    existing = await posts_service.get_post(db, post_id)
    if not existing or not posts_service.is_publicly_visible(existing):
        raise HTTPException(status_code=404, detail="Post not found")
    post = await posts_service.increment_views(db, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return post


@router.post("/{post_id}/like", response_model=schemas.Post)
@limiter.limit(f"{RATE_LIMIT_READ}/minute")
async def increment_likes(
    request: Request,  # noqa: ARG001
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Increment the like count for a post."""
    existing = await posts_service.get_post(db, post_id)
    if not existing or not posts_service.is_publicly_visible(existing):
        raise HTTPException(status_code=404, detail="Post not found")
    post = await posts_service.increment_likes(db, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return post


@router.get("/popular/list", response_model=list[schemas.PostList])
async def get_popular_posts(
    request: Request, db: Annotated[AsyncSession, Depends(get_db)], limit: Annotated[int, Query(ge=1, le=50)] = 5
):
    """Get the most popular posts by view count."""
    popular = [
        schemas.PostList.model_validate(p).model_dump(mode="json")
        for p in await posts_service.get_popular_posts(db, limit=limit)
    ]
    return conditional_json(popular, request)


@router.get("/trending/list", response_model=list[schemas.TrendingPost])
async def get_trending_posts(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    days: Annotated[int, Query(ge=1, le=30)] = 7,
    limit: Annotated[int, Query(ge=1, le=50)] = 5,
):
    """Public time-windowed top posts.

    Fresh-content discovery by in-window views from the ``post_views_daily``
    analytics table — /popular/list (all-time) cannot surface a new-but-already-
    read post. Each item carries ``views_window`` (the in-window sum). An empty
    window returns ``[]`` (fresh installs track forward only).
    """
    trending = [
        schemas.TrendingPost.model_validate(p).model_dump(mode="json")
        for p in await posts_service.get_trending_posts(db, days=days, limit=limit)
    ]
    return conditional_json(trending, request)


@router.get("/{post_id}/related", response_model=list[schemas.PostList])
async def get_related_posts(
    request: Request,
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=50)] = 5,
):
    """Get related posts based on category and tags."""
    # Uniform non-public guard like every other public read path (get_adjacent_posts,
    # list_comments, bookmarks...): an unknown post id must 404, and a draft's id
    # must not act as an oracle for that draft's category. Previously this
    # returned 200 with generic/category-scoped posts for both, leaking draft
    # existence (backend deep-dive review).
    source = await posts_service.get_post(db, post_id)
    if not source or not posts_service.is_publicly_visible(source):
        raise HTTPException(status_code=404, detail="Post not found")
    related = [
        schemas.PostList.model_validate(p).model_dump(mode="json")
        for p in await posts_service.get_related_posts(db, post_id, limit=limit)
    ]
    return conditional_json(related, request)


@router.get("/{post_id}/adjacent", response_model=schemas.AdjacentPosts)
async def get_adjacent_posts(request: Request, post_id: IdInt, db: Annotated[AsyncSession, Depends(get_db)]):
    """Get the linear previous/next posts around a post, in public feed order.

    Returns ``{previous, next}`` (either may be null at the ends of the feed).
    A 404 is returned when the post does not exist or is not publicly visible.
    """
    if (existing := await posts_service.get_post(db, post_id)) is None or not posts_service.is_publicly_visible(
        existing
    ):
        raise HTTPException(status_code=404, detail="Post not found")
    previous, following = await posts_service.get_adjacent_posts(db, post_id)
    return conditional_json(schemas.AdjacentPosts(previous=previous, next=following).model_dump(mode="json"), request)


# ---------------------------------------------------------------------------
# Comment-thread subscription: a signed-in reader follows a
# post's discussion and gets a best-effort Web Push when a new comment is
# approved. The response is reader-specific, so these endpoints deliberately
# return plain Pydantic models — NOT conditional_json: the shared ETag cache
# would echo one reader's state to every other visitor.
# ---------------------------------------------------------------------------


@router.get("/{post_id}/subscription", response_model=PostSubscriptionStatus)
async def get_post_subscription_status(
    post_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    reader: Annotated[auth.ReaderAccount | None, Depends(auth.get_optional_reader)],
):
    """Whether the signed-in reader follows this post's comment thread.

    Anonymous visitors get ``subscribed: false``. Unknown or not-yet-visible
    posts are uniformly 404 (no draft-existence oracle, same guard as the
    public comment-create/bookmark paths).
    """
    post = await db.get(models.Post, post_id)
    if not post or not posts_service.is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    subscribed = (
        reader is not None and (await posts_service.get_comment_subscription(db, reader.id, post_id)) is not None
    )
    return PostSubscriptionStatus(post_id=post_id, subscribed=subscribed)


@router.put("/{post_id}/subscription", response_model=PostSubscriptionStatus, status_code=201)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def subscribe_to_post_thread(
    post_id: IdInt,
    request: Request,  # noqa: ARG001
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
):
    """Follow a post's comment thread. Idempotent: first subscribe returns 201,
    a re-subscribe returns 200 (mirrors the bookmark PUT contract). Readers can
    only follow posts they can see — private/scheduled/unknown are uniformly
    404."""
    post = await db.get(models.Post, post_id)
    if not post or not posts_service.is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    _, created = await posts_service.add_comment_subscription(db, reader.id, post_id)
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return PostSubscriptionStatus(post_id=post_id, subscribed=True)


@router.delete("/{post_id}/subscription", status_code=204)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def unsubscribe_from_post_thread(
    post_id: IdInt,
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
):
    """Unfollow a post's comment thread. Idempotent: deleting a follow that is
    not present (or a post no longer public) is still a 204 no-op."""
    await posts_service.remove_comment_subscription(db, reader.id, post_id)
    return None


class GuestThreadSubscribeBody(BaseModel):
    email: Annotated[NonNulStr, Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)]
    # True = weekly summary; False = per-comment email.
    digest_weekly: bool = False

    @field_validator("email", mode="before")
    @classmethod
    def strip_email(cls, value: object) -> object:
        # Whitespace-only / padded input is normalized before pattern+length
        # validation (mirrors the shared email writers / newsletter body).
        return schemas._strip_blank(value) if isinstance(value, str) else value


class GuestThreadTokenBody(BaseModel):
    token: Annotated[NonNulStr, Field(max_length=64)]


class GuestThreadDigestBody(BaseModel):
    token: Annotated[NonNulStr, Field(max_length=64)]
    digest_weekly: bool


class GuestThreadSubscribeResponse(BaseModel):
    subscribed: bool
    message: str


class GuestThreadConfirmResponse(BaseModel):
    confirmed: bool
    digest_weekly: bool


class GuestThreadDigestResponse(BaseModel):
    digest_weekly: bool
    updated: bool


class GuestThreadUnsubscribeResponse(BaseModel):
    unsubscribed: bool


@router.post("/{post_id}/comment-subscription/guest", response_model=GuestThreadSubscribeResponse, status_code=202)
@limiter.limit(f"{RATE_LIMIT_NEWSLETTER}/minute")
async def guest_subscribe_to_post_thread(
    request: Request,  # noqa: ARG001 — slowapi injects for the rate-limit key
    post_id: IdInt,
    body: GuestThreadSubscribeBody,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Guest thread-follow: an anonymous visitor subscribes
    to a post's discussion by email, no account needed.

    Records the (email, post) row and emails a double opt-in confirmation link
    — the address receives no thread mail until the token link is clicked.
    One generic message regardless of outcome (no existence oracle). Unknown /
    not-publicly-visible posts are uniformly 404 (mirrors the public
    comment/bookmark guard).

    Anti-abuse (mirrors the newsletter): the confirmation email fires ONLY when
    a NEW row is created, so a single attacker cannot turn each of N subscribe
    calls into N outbound mails to a victim address; the unauthenticated entry
    is on the dedicated tight per-IP bucket (``RATE_LIMIT_NEWSLETTER``).
    """
    email = body.email.strip().lower()
    post = await db.get(models.Post, post_id)
    if not post or not posts_service.is_publicly_visible(post):
        raise HTTPException(status_code=404, detail="Post not found")
    row, _created, needs_opt_in = await posts_service.add_guest_comment_subscription(
        db, email, post_id, digest_weekly=body.digest_weekly
    )
    if needs_opt_in:
        # Exactly ONE confirmation email: a brand-new row, or a deliberately
        # UNSUBSCRIBED address re-subscribing (a fresh
        # token + fresh double-opt-in, so the old link can't re-activate it).
        # A pending/confirmed resubscribe is never re-emailed. Best-effort: a
        # failure is swallowed; SMTP unconfigured -> pending.
        try:
            await asyncio.to_thread(send_guest_thread_confirm_email, email, row.token, post.title or "")
        except Exception:
            logger.exception("guest thread confirm email failed for %s", email)
    return {"subscribed": True, "message": "If this email is new, a confirmation link is on its way"}


# Confirm / unsubscribe are TOKEN-only routes (mirroring the newsletter's
# /api/newsletter/confirm + /unsubscribe): the emailed links carry just the
# per-subscription token, and the token itself is the capability. They sit at
# static three-segment paths under /api/posts, so the dynamic /{post_id} routes
# never shadow them (FastAPI matches static paths first).


@router.post("/comment-subscription/guest/confirm", response_model=GuestThreadConfirmResponse, status_code=200)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def guest_confirm_post_thread(
    request: Request,  # noqa: ARG001
    body: GuestThreadTokenBody,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Activate a guest thread-follow after its confirmation link is clicked
    (idempotent; an unknown token is 404 — no enumeration oracle). Replaying
    the OLD link after an unsubscribe is a 400 (consent-restart gate,
    mirroring the newsletter). The stored cadence
    choice rides back so the confirm page can seed its weekly-summary toggle
    ."""
    try:
        confirmed = await posts_service.confirm_guest_comment_subscription(db, body.token)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not confirmed:
        raise HTTPException(status_code=404, detail="Invalid token")
    row = await posts_service.get_guest_comment_subscription_by_token(db, body.token)
    return {"confirmed": True, "digest_weekly": row.digest_weekly if row else False}


@router.post("/comment-subscription/guest/digest", response_model=GuestThreadDigestResponse, status_code=200)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def guest_set_post_thread_digest(
    request: Request,  # noqa: ARG001
    body: GuestThreadDigestBody,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Flip a guest thread-follow's cadence via its emailed token: weekly summary
    vs a mail per approved comment. Idempotent; an
    unknown token is 404 — the token is the capability, no credentials."""
    if not await posts_service.set_guest_thread_digest(db, body.token, body.digest_weekly):
        raise HTTPException(status_code=404, detail="Invalid token")
    return {"digest_weekly": body.digest_weekly, "updated": True}


@router.post("/comment-subscription/guest/unsubscribe", response_model=GuestThreadUnsubscribeResponse, status_code=200)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def guest_unsubscribe_post_thread(
    request: Request,  # noqa: ARG001
    body: GuestThreadTokenBody,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Flip a guest thread-follow's consent off via its emailed token
    (idempotent; an unknown token is 404). Row + token stay, so a stale link
    keeps working and the address is not re-emailed."""
    if not await posts_service.unsubscribe_guest_comment_subscription(db, body.token):
        raise HTTPException(status_code=404, detail="Invalid token")
    return {"unsubscribed": True}
