"""Web Push subscription lifecycle, validation and broadcast dispatch.

Reader and admin push rows live in separate tables, but the endpoint/key
contract, source caps, ownership guards and browser subscription validation are
shared. Keeping them here keeps the two routers as thin HTTP shells and gives
both surfaces the same SSRF/validation rules.
"""

from __future__ import annotations

from secrets import compare_digest
from urllib.parse import urlparse

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.infra.webpush import (
    MAX_PUSH_SUBSCRIPTIONS_PER_SOURCE,
    _b64url_decode,
    _endpoint_host_is_internal_literal,
    dispatch_to_subscriptions,
    endpoint_host_is_supported_provider,
    vapid_configured,
)
from app.middleware.logging import get_logger
from app.repositories import push as push_repo
from app.services import admin as admin_service

logger = get_logger(__name__)

VAPID_UNCONFIGURED_DETAIL = "Web Push is not configured (VAPID_PUBLIC_KEY/VAPID_PRIVATE_KEY unset)"

__all__ = [
    "VAPID_UNCONFIGURED_DETAIL",
    "PushError",
    "broadcast_notification",
    "list_admin_subscriptions",
    "subscribe_admin",
    "subscribe_reader",
    "unsubscribe_admin",
    "unsubscribe_reader",
    "validate_push_endpoint",
    "validate_subscription_keys",
]


class PushError(Exception):
    """Domain failure the routers map to a consistent HTTP error."""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def validate_push_endpoint(value: str) -> str:
    """Validate an absolute HTTPS browser push endpoint (pydantic validator)."""
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("endpoint must be an absolute https URL")
    # SSRF guard, DNS-free layer (security review): reject hosts that are
    # inherently internal literals — localhost, mDNS (.local), private suffixes,
    # and bare private/loopback/link-local IPs — and require a known browser
    # push-service host. Restricting the host to vendor services removes the
    # attacker-controlled DNS rebinding surface rather than relying on a
    # check-then-connect race in pywebpush.
    if _endpoint_host_is_internal_literal(value):
        raise ValueError("endpoint must be a public push-service URL")
    if not endpoint_host_is_supported_provider(value):
        raise ValueError("endpoint must be a supported browser push-service URL")
    return value


def validate_subscription_keys(p256dh: str, auth: str) -> None:
    """p256dh must be 65-byte uncompressed EC point; auth 16-byte salt."""
    p256dh_bytes = _b64url_decode(p256dh)
    if p256dh_bytes is None or len(p256dh_bytes) != 65:
        raise PushError("keys.p256dh must be a 65-byte base64url EC point", status_code=422)
    auth_bytes = _b64url_decode(auth)
    if auth_bytes is None or len(auth_bytes) != 16:
        raise PushError("keys.auth must be a 16-byte base64url value", status_code=422)


def _ensure_vapid_configured() -> None:
    if not vapid_configured():
        raise PushError(VAPID_UNCONFIGURED_DETAIL, status_code=503)


def _same_subscription_keys(
    existing: models.PushSubscription | models.AdminPushSubscription,
    *,
    p256dh: str,
    auth: str,
) -> bool:
    """Constant-time proof-of-possession check for an existing endpoint row."""
    return compare_digest(existing.p256dh, p256dh) and compare_digest(existing.auth, auth)


def _check_reader_endpoint_ownership(
    existing: models.PushSubscription,
    reader_id: int | None,
    *,
    p256dh: str,
    auth: str,
) -> None:
    # Ownership guard (security review): re-subscribing must not let one reader
    # silently repoint another reader's subscription to themselves — the row is
    # that reader's device binding, and the attacker needs only the (logged)
    # endpoint + keys to steal and revoke it. Only bind when the row belongs to
    # this reader, or is unclaimed and the caller proves possession of the
    # stored keys; an anonymous caller must never overwrite a reader-bound row.
    if existing.reader_id is not None:
        if existing.reader_id != reader_id:
            raise PushError("This push endpoint is already bound to another account", status_code=409)
        return
    if not _same_subscription_keys(existing, p256dh=p256dh, auth=auth):
        raise PushError("This push endpoint is already registered with different keys", status_code=409)


def _apply_reader_subscription(
    sub: models.PushSubscription,
    *,
    p256dh: str,
    auth: str,
    reader_id: int | None,
    want_new_posts: bool,
    new_post_category_id: int | None,
) -> None:
    sub.p256dh = p256dh
    sub.auth = auth
    sub.reader_id = reader_id or sub.reader_id
    sub.want_new_posts = want_new_posts
    sub.new_post_category_id = new_post_category_id


async def subscribe_reader(
    db: AsyncSession,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    reader_id: int | None,
    want_new_posts: bool,
    new_post_category_id: int | None,
    configured_fields: set[str] | None = None,
    ip_key: str,
) -> models.PushSubscription:
    _ensure_vapid_configured()
    validate_subscription_keys(p256dh, auth)
    fields = configured_fields if configured_fields is not None else {"want_new_posts", "new_post_category_id"}
    # A category-scoped new-post follow must reference an existing category:
    # the fan-out matches on the category id, so an unknown id would silently
    # never notify.
    if (
        new_post_category_id is not None
        and "new_post_category_id" in fields
        and await admin_service.get_category(db, new_post_category_id) is None
    ):
        raise PushError("Unknown new_post_category_id", status_code=422)

    existing = await push_repo.get_push_subscription_by_endpoint(db, endpoint)
    if existing is not None:
        _check_reader_endpoint_ownership(existing, reader_id, p256dh=p256dh, auth=auth)
        _apply_reader_subscription(
            existing,
            p256dh=p256dh,
            auth=auth,
            reader_id=reader_id,
            want_new_posts=want_new_posts if "want_new_posts" in fields else existing.want_new_posts,
            new_post_category_id=(
                new_post_category_id if "new_post_category_id" in fields else existing.new_post_category_id
            ),
        )
        await db.commit()
        await db.refresh(existing)
        return existing

    # Unbounded rows driven by anonymous input grew the table without limit and
    # amplified the (serial) dispatch loop; cap per source. One browser = one
    # endpoint, so a handful of subscriptions per source is generous: bound by
    # the subscribing reader when signed in, else by the client IP (stamped on
    # the row via ip_key additive) since anonymous subs have no reader identity.
    if reader_id is not None:
        existing_count = await push_repo.count_push_subscriptions_for_reader(db, reader_id)
        note = f"reader {reader_id}"
    else:
        existing_count = await push_repo.count_anonymous_push_subscriptions_for_ip(db, ip_key)
        note = f"IP {ip_key}"
    if existing_count >= MAX_PUSH_SUBSCRIPTIONS_PER_SOURCE:
        raise PushError(f"Too many push subscriptions ({note})", status_code=429)

    sub = models.PushSubscription(
        endpoint=endpoint,
        p256dh=p256dh,
        auth=auth,
        reader_id=reader_id,
        ip_key=ip_key if reader_id is None else None,
        want_new_posts=want_new_posts,
        new_post_category_id=new_post_category_id,
    )
    db.add(sub)
    try:
        await db.commit()
    except IntegrityError:
        # A concurrent subscribe for the same endpoint won the unique-key race:
        # roll back and treat this as the idempotent re-subscribe path.
        await db.rollback()
        existing = await push_repo.get_push_subscription_by_endpoint(db, endpoint)
        if existing is None:
            raise
        _check_reader_endpoint_ownership(existing, reader_id, p256dh=p256dh, auth=auth)
        _apply_reader_subscription(
            existing,
            p256dh=p256dh,
            auth=auth,
            reader_id=reader_id,
            want_new_posts=want_new_posts if "want_new_posts" in fields else existing.want_new_posts,
            new_post_category_id=(
                new_post_category_id if "new_post_category_id" in fields else existing.new_post_category_id
            ),
        )
        await db.commit()
        await db.refresh(existing)
        return existing
    await db.refresh(sub)
    return sub


async def unsubscribe_reader(
    db: AsyncSession,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
) -> None:
    """Remove a subscription only when the browser proves key possession."""
    await push_repo.delete_push_subscription_by_proof(
        db,
        endpoint=endpoint,
        p256dh=p256dh,
        auth=auth,
    )
    await db.commit()


async def broadcast_notification(
    db: AsyncSession,
    *,
    title: str,
    body: str,
    url: str,
) -> dict[str, int]:
    """Broadcast to every stored subscription, retiring dead endpoints."""
    _ensure_vapid_configured()
    payload = {"title": title, "body": body, "url": url}
    subscriptions = await push_repo.list_push_subscriptions(db)
    result = await dispatch_to_subscriptions(subscriptions, payload, db, logger)
    return {"total": len(subscriptions), **result}


async def list_admin_subscriptions(
    db: AsyncSession,
    user_id: int,
) -> list[models.AdminPushSubscription]:
    return await push_repo.list_admin_push_subscriptions(db, user_id)


def _check_admin_endpoint_ownership(
    existing: models.AdminPushSubscription,
    user_id: int,
    *,
    p256dh: str,
    auth: str,
) -> None:
    if existing.user_id == user_id:
        return
    if not _same_subscription_keys(existing, p256dh=p256dh, auth=auth):
        raise PushError("This push endpoint is already registered with different keys", status_code=409)


async def subscribe_admin(
    db: AsyncSession,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    user_id: int,
) -> models.AdminPushSubscription:
    _ensure_vapid_configured()
    validate_subscription_keys(p256dh, auth)
    # Upsert by endpoint (a browser+origin yields one endpoint). Re-subscribing
    # the same admin may rotate keys; rebinding an existing endpoint to another
    # admin requires the stored subscription keys (physical-browser possession)
    # so knowing an endpoint URL alone cannot steal or DoS another admin's
    # moderation pushes.
    existing = await push_repo.get_admin_push_subscription_by_endpoint(db, endpoint)
    if existing is not None:
        _check_admin_endpoint_ownership(existing, user_id, p256dh=p256dh, auth=auth)
        existing.p256dh = p256dh
        existing.auth = auth
        existing.user_id = user_id
        await db.commit()
        await db.refresh(existing)
        return existing
    sub = models.AdminPushSubscription(
        endpoint=endpoint,
        p256dh=p256dh,
        auth=auth,
        user_id=user_id,
    )
    db.add(sub)
    try:
        await db.commit()
    except IntegrityError:
        # A concurrent subscribe for the same endpoint won the unique-key race.
        await db.rollback()
        existing = await push_repo.get_admin_push_subscription_by_endpoint(db, endpoint)
        if existing is None:
            raise
        _check_admin_endpoint_ownership(existing, user_id, p256dh=p256dh, auth=auth)
        existing.p256dh = p256dh
        existing.auth = auth
        existing.user_id = user_id
        await db.commit()
        await db.refresh(existing)
        return existing
    await db.refresh(sub)
    return sub


async def unsubscribe_admin(
    db: AsyncSession,
    *,
    endpoint: str,
    user_id: int,
) -> None:
    await push_repo.delete_admin_push_subscription(db, endpoint=endpoint, user_id=user_id)
    await db.commit()
