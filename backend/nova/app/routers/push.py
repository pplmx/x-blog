from __future__ import annotations

from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.auth import get_current_superuser
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_WRITE, client_rate_key, limiter
from app.infra.webpush import vapid_configured, vapid_public_key
from app.schemas import IdInt, NonNulStr
from app.services import push as push_service

router = APIRouter(prefix="/api/push", tags=["push"])


def _push_http_error(error: push_service.PushError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail=error.detail)


class SubscriptionKeys(BaseModel):
    p256dh: NonNulStr
    auth: NonNulStr


class PushSubscriptionCreate(BaseModel):
    # Endpoints are vendor push-service URLs (up to a few hundred chars);
    # match the PushSubscription.endpoint VARCHAR(500) column so over-length
    # input is rejected with 422 instead of an uncaught DataError -> 500.
    endpoint: Annotated[NonNulStr, Field(max_length=500)]
    keys: SubscriptionKeys
    # New-post notification opt-in: want_new_posts enables
    # new-post pushes for this browser; new_post_category_id narrows them to a
    # single followed category (None = all new posts). Omitting these fields
    # (e.g. re-stamping a reader binding) preserves recorded preferences.
    want_new_posts: bool | None = None
    new_post_category_id: IdInt | None = None

    @field_validator("endpoint")
    @classmethod
    def check_endpoint_scheme(cls, value: str) -> str:
        return push_service.validate_push_endpoint(value)


class PushSubscriptionResponse(BaseModel):
    id: int
    endpoint: str


class NotifyRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=2000)
    # Notification click targets a site page; restricted to same-site relative
    # paths so a compromised/inexperienced admin cannot push a link that
    # redirects every subscriber off-site (each reader sees a clickable link
    # served by them).
    url: str = Field(default="/", max_length=500)

    @field_validator("url")
    @classmethod
    def check_same_site_url(cls, value: str) -> str:
        if (
            not value.startswith("/")
            or value.startswith("//")
            or "\\" in value
            or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)
        ):
            raise ValueError("url must be a same-site relative path, e.g. /posts/my-post")
        parsed = urlsplit(value)
        if parsed.scheme or parsed.netloc:
            raise ValueError("url must be a same-site relative path, e.g. /posts/my-post")
        return value


class PushNotifyResponse(BaseModel):
    """Broadcast dispatch totals; dead endpoints are retired, not errors."""

    total: int
    sent: int
    failed: int
    removed: int
    skipped: int = 0


# ---------------------------------------------------------------------------
# Public key — the browser's pushManager.subscribe applicationServerKey.
# ---------------------------------------------------------------------------


class VapidPublicKeyResponse(BaseModel):
    public_key: str


@router.get("/vapid-public-key", response_model=VapidPublicKeyResponse)
async def get_vapid_public_key():
    """Return the VAPID public key browsers need to subscribe, or 503 unconfigured."""
    if not vapid_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Web Push is not configured (VAPID_PUBLIC_KEY/VAPID_PRIVATE_KEY unset)",
        )
    return {"public_key": vapid_public_key()}


# ---------------------------------------------------------------------------
# Reader subscription (public, unauthenticated) — the endpoint+keys the
# browser generated; we store them to deliver notifications later.
# ---------------------------------------------------------------------------


@router.post("/subscribe", response_model=PushSubscriptionResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def subscribe(
    request: Request,
    data: PushSubscriptionCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    reader: Annotated[auth.ReaderAccount | None, Depends(auth.get_optional_reader)],
):
    try:
        return await push_service.subscribe_reader(
            db,
            endpoint=data.endpoint,
            p256dh=data.keys.p256dh,
            auth=data.keys.auth,
            reader_id=reader.id if reader else None,
            want_new_posts=bool(data.want_new_posts),
            new_post_category_id=data.new_post_category_id,
            configured_fields=set(data.model_fields_set),
            ip_key=client_rate_key(request),
        )
    except push_service.PushError as exc:
        raise _push_http_error(exc) from exc


@router.post("/unsubscribe", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def unsubscribe(
    request: Request,  # noqa: ARG001
    data: PushSubscriptionCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove a subscription (idempotent: already-absent endpoints are a no-op).

    Deliberately POST, not DELETE: the (httpx2) backend client and several
    browser fetch stacks do not serialize bodies on DELETE, and the request
    carries the endpoint the way subscribe does.

    Proof-of-possession guard (security review): only the browser that holds
    the subscription's encryption keys may revoke it. Endpoints circulate
    (dispatch-failure logs, the reader's own list endpoint), so deleting by
    endpoint ALONE let anyone who captured one silently kill a target's
    subscriptions. The keys the browser sends back are high-entropy and known
    only to it — match on both.
    """
    await push_service.unsubscribe_reader(
        db,
        endpoint=data.endpoint,
        p256dh=data.keys.p256dh,
        auth=data.keys.auth,
    )


# ---------------------------------------------------------------------------
# Dispatch (superuser-only broadcast to all subscribers).
# ---------------------------------------------------------------------------


@router.post("/notify", response_model=PushNotifyResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def notify_subscribers(
    request: Request,  # noqa: ARG001
    data: NotifyRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    """Broadcast a notification to every stored subscription.

    Retires subscriptions the push service reports as gone (410/404) so the
    table does not accumulate dead endpoints, and never fails the request
    because one subscriber's endpoint is down. Uses the shared dispatch helper
    (same as targeted reader notifications).
    """
    try:
        return await push_service.broadcast_notification(
            db,
            title=data.title,
            body=data.body,
            url=data.url,
        )
    except push_service.PushError as exc:
        raise _push_http_error(exc) from exc
