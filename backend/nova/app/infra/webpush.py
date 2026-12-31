"""Web Push (RFC 8030) configuration and delivery helpers.

The blog subscribes readers' browsers via the Web Push protocol: the browser
registers against a vendor push service (FCM/Web Push protocol) and hands the
server an ``endpoint`` plus ``p256dh``/``auth`` encryption keys. The server
signs a VAPID JWT (ES256) so the push service accepts messages on the
subscriber's behalf, and encrypts the (JSON) payload with http-ece so only that
browser can read it.

VAPID keys are ES256 (P-256): the operator generates a keypair once and
provides the two halves as base64url-encoded env vars. The public half is the
65-byte uncompressed point (the ``applicationServerKey`` passed to
``pushManager.subscribe`` in the browser); the private half is the 32-byte raw
scalar used to sign the VAPID token.

All reads are lazy (per-call, not at import) so tests can vary the
configuration and a partially-configured deployment — exactly one of the two
key env vars set — fails closed instead of silently pushing with only half a
key.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import socket
import time
from typing import Any
from urllib.parse import urlparse

from pywebpush import webpush
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.auth import ReaderAccount, User
from app.core.config import settings
from app.core.encoding import b64url_decode
from app.repositories.saved_searches import matching_saved_search_reader_ids
from app.services.fanout_scheduling import enqueue_new_post_push_retry


def _b64url_decode(value: str) -> bytes | None:
    """Decode a base64url string (padding optional), None if malformed."""
    try:
        return b64url_decode(value)
    except ValueError:
        return None


def vapid_public_key() -> str | None:
    """The base64url 65-byte uncompressed EC point, or None when unconfigured."""
    return os.getenv("VAPID_PUBLIC_KEY") or None


def vapid_private_key() -> str | None:
    """The base64url 32-byte private scalar, or None when unconfigured."""
    return os.getenv("VAPID_PRIVATE_KEY") or None


def vapid_subject() -> str:
    """VAPID ``sub`` claim identifying the operator (mailto: or https URL)."""
    return os.getenv("VAPID_SUBJECT", "mailto:admin@x-blog.local")


def vapid_configured() -> bool:
    """Both halves of the keypair are present (fail closed on partial config)."""
    return bool(vapid_public_key() and vapid_private_key())


def send_push(
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    payload: dict[str, Any],
    ttl: int = 300,
    timeout: float = 10.0,
) -> None:
    """Deliver ``payload`` to one subscription via the Web Push protocol.

    Raises ``WebPushException`` on any failure (including a 410/404 from the
    push service, which the caller uses to retire a dead subscription).

    ``timeout`` bounds each endpoint's connect/read so a single dead or
    unreachable push service cannot stall a whole broadcast (without it,
    requests has no timeout and a hanging endpoint eats the app's 30s request
    budget, turning the admin notify into a 504).
    """
    # SSRF layer 2 (authoritative): resolve the hostname *now* and refuse
    # non-public destinations. The DNS resolution between subscribe and here is
    # attacker-controlled (rebinding); the request must only ever go to a public
    # push service. A non-public target raises so the dispatch loop counts it as
    # failed and never dials an internal address.
    if _endpoint_targets_internal(endpoint):
        raise ValueError("push endpoint resolves to a non-public address")
    if not endpoint_host_is_supported_provider(endpoint):
        raise ValueError("push endpoint is not a supported browser push service")
    webpush(
        subscription_info={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
        data=json.dumps(payload, ensure_ascii=False),
        vapid_private_key=vapid_private_key(),
        vapid_claims={"sub": vapid_subject()},
        ttl=ttl,
        timeout=timeout,
    )


def push_removed_status(exc: BaseException) -> int | None:
    """Return the push service status when the subscription is dead, else None.

    A 410/404 means the endpoint no longer exists on the push service (browser
    uninstalled, user cleared site data) — the caller should delete its row.
    Only pywebpush's ``WebPushException`` carries a ``.response``; any other
    error (network, timeout) has no HTTP status, so this returns None.
    """
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    return status if status in (404, 410) else None


# SSRF guard for attacker-supplied push endpoints:
# 1. reject internal-literal hostnames at subscribe and dispatch time;
# 2. resolve DNS at send time and reject non-public addresses (prevents
#    rebinding between subscribe and dispatch).

# Internal-named hosts never legitimately receive browser pushes: localhost,
# mDNS (.local), Windows (.localhost) and RFC 6762-style private suffixes.
_PRIVATE_HOST_SUFFIXES = (".local", ".localhost", ".internal")


def _addr_is_non_public(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for any address that is never a public Web Push service target."""
    return (
        addr.is_loopback
        or addr.is_link_local
        or addr.is_private
        or addr.is_reserved
        or addr.is_multicast
        or addr.is_unspecified
    )


def _endpoint_host_is_internal_literal(endpoint: str) -> bool:
    """True when the endpoint host is an inherent internal literal (DNS-free)."""
    parsed = urlparse(endpoint)
    host = (parsed.hostname or "").lower()
    if not host:
        return True
    if host == "localhost" or host.endswith(_PRIVATE_HOST_SUFFIXES):
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False  # a hostname — DNS-free check can't classify it
    return _addr_is_non_public(addr)


# Browser push subscriptions are issued only by these vendor push services.
# An allowlist (plus HTTPS) removes the attacker-controlled-hostname DNS
# rebinding surface entirely: even a DNS TOCTOU inside the HTTP client cannot
# reach an internal address when the host itself must be a trusted provider.
_ALLOWED_PUSH_HOSTS = frozenset(
    {
        "fcm.googleapis.com",
        "updates.push.services.mozilla.com",
        "web.push.apple.com",
    }
)
_ALLOWED_PUSH_HOST_SUFFIX = ".notify.windows.com"


def endpoint_host_is_supported_provider(endpoint: str) -> bool:
    """True for HTTPS browser push-service endpoints on known vendor hosts."""
    parsed = urlparse(endpoint)
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False
    if host in _ALLOWED_PUSH_HOSTS:
        return True
    return host.startswith("wns") and host.endswith(_ALLOWED_PUSH_HOST_SUFFIX)


def _endpoint_targets_internal(endpoint: str) -> bool:
    """True when the endpoint hostname resolves to a non-public address now.

    The authoritative dispatch-time check (DNS rebinding protection). DNS
    failures are treated as internal: an endpoint that cannot resolve cannot
    be delivered and is conservatively retired. Callers that must stay
    offline-safe should use ``_endpoint_host_is_internal_literal`` instead.
    """
    parsed = urlparse(endpoint)
    host = parsed.hostname
    if not host:
        return True
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return True
    for info in infos:
        try:
            addr = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if _addr_is_non_public(addr):
            return True
    return False


# A global wall-clock budget for one dispatch: with a per-endpoint 10s timeout,
# N poisoned/hanging endpoints could serially stall a broadcast past the app's
# 30s request budget (504). Stop dialling once the budget is spent — the
# remaining rows stay for the next publish, so no subscriber is permanently
# skipped.
DISPATCH_TIME_BUDGET_SECONDS = float(os.getenv("PUSH_DISPATCH_TIME_BUDGET_SECONDS", "20"))

# Per-source subscription cap (security review): unbounded rows driven by
# anonymous input grew the table without limit and amplified the dispatch loop.
# One browser = one endpoint; a source (reader account, or anonymous IP) needs
# only a handful of devices, so hard-cap per source at subscribe.
MAX_PUSH_SUBSCRIPTIONS_PER_SOURCE = int(os.getenv("MAX_PUSH_SUBSCRIPTIONS_PER_SOURCE", "10"))
PUSH_DISPATCH_CONCURRENCY = max(1, int(os.getenv("PUSH_DISPATCH_CONCURRENCY", "4")))
_DEFAULT_BUDGET = object()


async def dispatch_to_subscriptions(
    subscriptions,
    payload: dict[str, Any],
    db: AsyncSession | None,
    logger,
    *,
    concurrency: int = PUSH_DISPATCH_CONCURRENCY,
    time_budget: float | object | None = _DEFAULT_BUDGET,
    skipped_out: list[Any] | None = None,
) -> dict[str, int]:
    """Send ``payload`` to a set of subscriptions, retiring dead ones.

    Shared by the superuser broadcast and targeted reader notifications: sends
    to each endpoint, treats 404/410 as "subscription gone" (deletes the row,
    stays invisible to the caller), and tolerates individual failures so one
    dead endpoint cannot fail the whole dispatch or the triggering request.
    """
    sent = failed = removed = skipped = 0
    subscribers = list(subscriptions)
    if time_budget is _DEFAULT_BUDGET:
        budget: float | None = DISPATCH_TIME_BUDGET_SECONDS
    elif time_budget is None:
        budget = None
    elif isinstance(time_budget, (int, float)):
        budget = float(time_budget)
    else:
        budget = None
    deadline = time.monotonic() + budget if budget is not None else None
    batch_size = max(1, int(concurrency))

    async def deliver(sub) -> tuple[str, Any, BaseException | None]:
        # Dispatch-time SSRF layer 1 (DNS-free): a poisoned row registered
        # before the subscribe guard is retired without ever being dialled.
        if _endpoint_host_is_internal_literal(sub.endpoint):
            return ("blocked", sub, None)
        try:
            # pywebpush performs synchronous DNS + HTTPS I/O (bounded by its
            # own timeout). Keep that off the event loop so a slow push vendor
            # cannot stall every request or periodic job sharing this loop.
            await asyncio.to_thread(
                send_push,
                endpoint=sub.endpoint,
                p256dh=sub.p256dh,
                auth=sub.auth,
                payload=payload,
            )
            return ("sent", sub, None)
        except Exception as exc:  # noqa: BLE001 — pywebpush raises typed+untyped per endpoint
            return ("failed", sub, exc)

    for start in range(0, len(subscribers), batch_size):
        if deadline is not None and time.monotonic() >= deadline:
            remaining = subscribers[start:]
            skipped += len(remaining)
            if skipped_out is not None:
                skipped_out.extend(remaining)
            break
        batch = subscribers[start : start + batch_size]
        outcomes = await asyncio.gather(*(deliver(sub) for sub in batch))
        for status, sub, exc in outcomes:
            if status == "sent":
                sent += 1
                continue
            if status == "blocked":
                if db is not None:
                    await db.delete(sub)
                removed += 1
                logger.warning(
                    "push_subscription_blocked",
                    extra={"endpoint": sub.endpoint, "reason": "internal literal host"},
                )
                continue
            removed_status = push_removed_status(exc) if exc is not None else None
            if removed_status is not None:
                if db is not None:
                    await db.delete(sub)
                removed += 1
                logger.warning(
                    "push_subscription_gone",
                    extra={"endpoint": sub.endpoint, "status": removed_status},
                )
            else:
                failed += 1
                logger.warning(
                    "push_dispatch_failed",
                    extra={"endpoint": sub.endpoint, "error": str(exc)[:300]},
                )
    if db is not None:
        await db.commit()
    return {"sent": sent, "failed": failed, "removed": removed, "skipped": skipped}


def new_post_push_payload(post: models.Post) -> dict[str, str]:
    """Shared payload builder for immediate and retried new-post pushes."""
    return {
        "title": settings.post_notification_title,
        # replace (not .format) so a { } in the post title can't raise and
        # break the publish — this path must stay best-effort.
        "body": settings.post_notification_body.replace("{post_title}", post.title or ""),
        "url": f"/posts/{post.slug}",
    }


async def dispatch_new_post(
    db: AsyncSession,
    post: models.Post,
    logger,
    *,
    saved_search_reader_ids: set[int] | None = None,
    unbounded_push: bool = False,
    only_endpoints: set[str] | None = None,
) -> dict[str, int]:
    """Push 'a new post was published' to opted-in subscriptions.

    Target: every subscription with ``want_new_posts`` whose scope matches the
    post — a subscription pinned to a category receives only that category's
    posts; an all-posts subscription (``new_post_category_id`` NULL) receives
    everything. A post without a category only reaches all-posts subscribers.
    Best effort: unconfigured VAPID or no matches is a silent no-op, and the
    shared dispatch helper retires dead (404/410) endpoints without failing the
    publish. Callers fire this only after a write makes the post immediately
    visible (published, publish_at == None or passed) — scheduled (future
    publish_at) posts are not notified until they are actually published by a
    later write (this blog has no background scheduler today).
    """
    if not vapid_configured():
        return {"sent": 0, "failed": 0, "removed": 0}
    payload = new_post_push_payload(post)
    # Standard new-post recipients, deduped by push endpoint.
    stmt = select(models.PushSubscription).where(models.PushSubscription.want_new_posts.is_(True))
    if post.category_id is not None:
        stmt = stmt.where(
            or_(
                models.PushSubscription.new_post_category_id.is_(None),
                models.PushSubscription.new_post_category_id == post.category_id,
            )
        )
    else:
        stmt = stmt.where(models.PushSubscription.new_post_category_id.is_(None))
    by_endpoint = {sub.endpoint: sub for sub in (await db.scalars(stmt)).all()}

    # Also notify readers who follow this post's series ('new part' push):
    # any of their PushSubscriptions receive the same
    # notification. Unioned by endpoint so a series follower who also opted
    # into all/category new-post push gets exactly one notification.
    if post.series_id is not None:
        follower_reader_ids = [
            row.reader_id
            for row in (
                await db.execute(
                    select(models.SeriesFollow.reader_id).where(
                        models.SeriesFollow.series_id == post.series_id,
                        models.SeriesFollow.notify.is_(True),
                    )
                )
            ).all()
        ]
        if follower_reader_ids:
            for sub in (
                await db.scalars(
                    select(models.PushSubscription).where(models.PushSubscription.reader_id.in_(follower_reader_ids))
                )
            ).all():
                by_endpoint[sub.endpoint] = sub

    # Also notify readers who follow this post's category with notifications
    # on: durable reader-level intent, distinct from the
    # per-device new-post category pin. Unioned by endpoint so a category
    # follower already reached via all/category new-post push gets one push.
    if post.category_id is not None:
        cat_follower_reader_ids = [
            row.reader_id
            for row in (
                await db.execute(
                    select(models.CategoryFollow.reader_id).where(
                        models.CategoryFollow.category_id == post.category_id,
                        models.CategoryFollow.notify.is_(True),
                    )
                )
            ).all()
        ]
        if cat_follower_reader_ids:
            for sub in (
                await db.scalars(
                    select(models.PushSubscription).where(
                        models.PushSubscription.reader_id.in_(cat_follower_reader_ids)
                    )
                )
            ).all():
                by_endpoint[sub.endpoint] = sub

    # Also notify readers who follow any of this post's tags with notifications
    # on: tags are the fine-grained axis categories are too
    # coarse for. One query for the whole tag set; unioned by endpoint so a tag
    # follower already reached via all/category new-post push gets one push.
    tag_ids = [t.id for t in (post.tags or [])]
    if tag_ids:
        tag_follower_reader_ids = [
            row.reader_id
            for row in (
                await db.execute(
                    select(models.TagFollow.reader_id).where(
                        models.TagFollow.tag_id.in_(tag_ids),
                        models.TagFollow.notify.is_(True),
                    )
                )
            ).all()
        ]
        if tag_follower_reader_ids:
            for sub in (
                await db.scalars(
                    select(models.PushSubscription).where(
                        models.PushSubscription.reader_id.in_(tag_follower_reader_ids)
                    )
                )
            ).all():
                by_endpoint[sub.endpoint] = sub

    # Also notify readers who follow this post's author with notifications on
    # a writer follow is the person-shaped umbrella over the
    # topic-shaped category/series/tag follows. Unioned by endpoint so a writer
    # follower already reached via all/category/tag push gets one push.
    if post.author_id is not None:
        author_follower_reader_ids = [
            row.reader_id
            for row in (
                await db.execute(
                    select(models.AuthorFollow.reader_id).where(
                        models.AuthorFollow.author_id == post.author_id,
                        models.AuthorFollow.notify.is_(True),
                    )
                )
            ).all()
        ]
        if author_follower_reader_ids:
            for sub in (
                await db.scalars(
                    select(models.PushSubscription).where(
                        models.PushSubscription.reader_id.in_(author_follower_reader_ids)
                    )
                )
            ).all():
                by_endpoint[sub.endpoint] = sub

    # Readers whose saved searches match this post receive the same new-post
    # push through their registered devices; unioned by endpoint with the
    # follower paths above so one device never gets duplicate pushes.
    if saved_search_reader_ids is None:
        saved_search_reader_ids = await matching_saved_search_reader_ids(db, post)
    if saved_search_reader_ids:
        for sub in (
            await db.scalars(
                select(models.PushSubscription).where(models.PushSubscription.reader_id.in_(saved_search_reader_ids))
            )
        ).all():
            by_endpoint[sub.endpoint] = sub

    # Per-kind opt-out: drop push subscriptions whose reader
    # turned 'new_post' off — same reader-level intent as the inbox gating in
    # record_new_post_notifications, so an opted-out reader gets neither the
    # durable row nor the browser push. Anonymous subscriptions (reader_id NULL)
    # are unaffected.
    if by_endpoint:
        reader_ids = [s.reader_id for s in by_endpoint.values()]
        opt_out_reader_ids = {
            uid
            for (uid,) in (
                await db.execute(
                    select(models.ReaderNotificationPref.reader_id).where(
                        models.ReaderNotificationPref.reader_id.in_(reader_ids),
                        models.ReaderNotificationPref.new_post.is_(False),
                    )
                )
            ).all()
        }
        if opt_out_reader_ids:
            by_endpoint = {endpoint: s for endpoint, s in by_endpoint.items() if s.reader_id not in opt_out_reader_ids}

    # Deactivated readers must go silent on every channel: their follow rows still carry notify=True, so without this an
    # operator who disabled an account would still have its devices pushed.
    # Anonymous subscriptions (reader_id NULL) have no account to deactivate.
    linked_ids = [s.reader_id for s in by_endpoint.values() if s.reader_id is not None]
    if linked_ids:
        deactivated_ids = {
            rid
            for (rid,) in (
                await db.execute(
                    select(ReaderAccount.id).where(
                        ReaderAccount.id.in_(linked_ids),
                        ReaderAccount.is_active.is_(False),
                    )
                )
            ).all()
        }
        if deactivated_ids:
            by_endpoint = {endpoint: s for endpoint, s in by_endpoint.items() if s.reader_id not in deactivated_ids}

    if only_endpoints is not None:
        by_endpoint = {endpoint: s for endpoint, s in by_endpoint.items() if endpoint in only_endpoints}
    if not by_endpoint:
        return {"sent": 0, "failed": 0, "removed": 0}
    skipped_subscriptions: list[Any] = []
    result = await dispatch_to_subscriptions(
        list(by_endpoint.values()),
        payload,
        db,
        logger,
        time_budget=None if unbounded_push else _DEFAULT_BUDGET,
        skipped_out=skipped_subscriptions,
    )
    if skipped_subscriptions and post.id is not None and not unbounded_push:
        # The wall-clock budget cut this inline publish short; hand the
        # un-dialled endpoints to the worker to finish instead of silently
        # dropping them until the next publish.
        endpoints = [sub.endpoint for sub in skipped_subscriptions]
        if not await enqueue_new_post_push_retry(post.id, endpoints):
            logger.warning(
                "push_dispatch_skipped",
                extra={"post_id": post.id, "remaining": len(endpoints)},
            )
    return result


# Moderation-alert push copy is configured through Settings; the author's only
# discovery path was re-opening the moderation queue, so this push tells them a
# new comment is waiting, with a short preview to judge it before opening.
async def dispatch_moderation_pending(db: AsyncSession, post: models.Post, comment, logger) -> dict[str, int]:
    """Push 'a new comment awaits moderation' to opted-in admin accounts.

    Fired when a comment is CREATED (every comment starts pending in this blog —
    no auto-approve). Target: every admin (superuser or editor) who opted this
    browser in via /api/admin/push/subscribe. Consumer
    is the blog operator, whose one-sided push arc until now only went
    reader-ward (reply/new-post/thread).

    Deliberately queries ``AdminPushSubscription`` (not ``PushSubscription``):
    the two tables are separated so a moderation push can never leak into the
    reader fan-outs, mirroring the User/ReaderAccount audience separation
    . Best effort — unconfigured VAPID or no subscriptions is a silent
    no-op, and the shared dispatch helper retires dead (404/410) endpoints
    without failing the comment create.
    """
    if not vapid_configured():
        return {"sent": 0, "failed": 0, "removed": 0}
    subscriptions = (
        await db.scalars(
            select(models.AdminPushSubscription)
            .join(User, User.id == models.AdminPushSubscription.user_id)
            .where(User.role.in_(("superuser", "editor")))
        )
    ).all()
    if not subscriptions:
        return {"sent": 0, "failed": 0, "removed": 0}
    # A short single-line preview (commenter + up to 60 chars of content,
    # whitespace-collapsed) so the author can judge the comment before opening
    # the queue. Truncation keeps the os.environ override simple; replace (not
    # .format) so { } in user content can never raise and break the create.
    nickname = str(comment.nickname or "").strip()[:20]
    excerpt = " ".join(str(comment.content or "").split())[:60]
    payload = {
        "title": settings.moderation_notification_title,
        "body": (
            settings.moderation_notification_body.replace("{post_title}", post.title or "")
            .replace("{nickname}", nickname)
            .replace("{excerpt}", excerpt)
        ),
        # Deep-link to the moderation queue (the admin comments page defaults
        # to the "all" filter and highlights pending comments).
        "url": "/admin/comments",
    }
    return await dispatch_to_subscriptions(subscriptions, payload, db, logger)
