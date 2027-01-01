"""Default-off WebSub publisher for the main RSS topic.

When ``WEBSUB_HUB_URL`` is configured, the periodic worker announces newly
published posts to the hub by POSTing ``hub.mode=publish`` for the configured
topic (defaults to ``<SITE_URL>/rss/feed.xml``). Each post gets a durable
``websub_notified_at`` stamp only after the hub accepts the publish request,
so retries are safe and overlapping workers are guarded by a Postgres advisory
lock. With no hub configured the job is a cheap no-op and the feed is
unchanged apart from no WebSub discovery header.
"""

from __future__ import annotations

import asyncio
import os
import urllib.parse
import urllib.request
from datetime import datetime

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.core.config import settings
from app.infra.advisory_lock import acquire_advisory_lock, release_advisory_lock
from app.middleware.logging import get_logger
from app.repositories._base import utc_now_naive

__all__ = [
    "feed_link_header",
    "hub_url",
    "publish_websub",
    "send_publish_request",
    "topic_url",
]

_WEBSUB_LOCK_KEY = 0x78625742
_WEBSUB_LOCK_KEY_ENV = "X_BLOG_WEBSUB_LOCK_KEY"


def _enabled() -> bool:
    """Honor an explicit ``WEBSUB_ENABLED`` flag; unset keeps the legacy
    hub-URL-configured behavior (existing deployments only set the URL)."""
    raw = os.getenv("WEBSUB_ENABLED")
    if raw is None or not raw.strip():
        return True
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def hub_url() -> str:
    """The configured WebSub hub URL, or empty when disabled/invalid."""
    if not _enabled():
        return ""
    value = os.getenv("WEBSUB_HUB_URL", "").strip()
    if value.startswith(("http://", "https://")):
        return value
    return ""


def topic_url() -> str:
    """The topic URL announced to the hub (defaults to the main RSS feed)."""
    configured = os.getenv("WEBSUB_TOPIC_URL", "").strip()
    if configured:
        return configured
    return f"{settings.site_url.rstrip('/')}/rss/feed.xml"


def feed_link_header() -> str | None:
    """HTTP Link header advertising WebSub hub discovery on the main feed."""
    hub = hub_url()
    if not hub:
        return None
    return f'<{topic_url()}>; rel="self", <{hub}>; rel="hub"'


def send_publish_request(hub: str, topic: str, *, timeout: float = 10.0) -> None:
    """POST a WebSub publish notification to ``hub`` for ``topic``.

    Raises on transport or non-2xx responses so the caller keeps posts
    pending for the next periodic tick.
    """
    payload = urllib.parse.urlencode({"hub.mode": "publish", "hub.topic": topic}).encode("utf-8")
    request = urllib.request.Request(
        hub,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        status = int(getattr(response, "status", 200))
        if status < 200 or status >= 300:
            raise RuntimeError(f"WebSub hub returned HTTP {status}")


def _lock_key() -> int:
    return int(os.environ.get(_WEBSUB_LOCK_KEY_ENV, str(_WEBSUB_LOCK_KEY)))


def _dialect_name(db: AsyncSession) -> str:
    return db.get_bind().dialect.name


async def publish_websub(
    db: AsyncSession,
    *,
    now_naive: datetime | None = None,
    sender=None,
    logger=None,
) -> dict:
    """Announce pending published posts to the configured WebSub hub.

    Returns a summary with ``published`` (posts stamped), ``skipped`` and a
    machine-readable ``reason`` when nothing was sent. Best effort: hub
    transport failures leave posts pending and never raise to the worker.
    """
    log = logger or get_logger("websub")
    hub = hub_url()
    if not hub:
        return {"published": 0, "skipped": True, "reason": "not_configured"}
    now = now_naive or utc_now_naive()
    lease = await acquire_advisory_lock(db, _lock_key())
    if not lease.acquired:
        log.info("websub_publish_locked")
        return {"published": 0, "skipped": True, "reason": "locked"}
    try:
        pending = list(
            (
                await db.execute(
                    select(models.Post).where(
                        models.Post.published.is_(True),
                        models.Post.websub_notified_at.is_(None),
                        or_(
                            models.Post.publish_at.is_(None),
                            models.Post.publish_at <= now,
                        ),
                    )
                )
            ).scalars()
        )
        if not pending:
            return {"published": 0, "skipped": True, "reason": "no_posts"}
        topic = topic_url()
        # End the read transaction before the external hub request.
        await db.commit()
        try:
            await asyncio.to_thread(sender or send_publish_request, hub, topic)
        except Exception:  # best effort; retry next tick
            log.exception("websub publish failed")
            return {"published": 0, "skipped": True, "reason": "hub_error"}
        # Stamp conditionally: a concurrent draft/reschedule must not be
        # overwritten by a stale ORM assignment after the external POST.
        stamped = (
            (
                await db.execute(
                    update(models.Post)
                    .where(
                        models.Post.id.in_([post.id for post in pending]),
                        models.Post.websub_notified_at.is_(None),
                        models.Post.published.is_(True),
                        or_(
                            models.Post.publish_at.is_(None),
                            models.Post.publish_at <= now,
                        ),
                    )
                    .values(websub_notified_at=now, updated_at=models.Post.updated_at)
                    .returning(models.Post.id)
                    .execution_options(synchronize_session=False)
                )
            )
            .scalars()
            .all()
        )
        await db.commit()
        return {"published": len(stamped), "skipped": not stamped, "topic": topic}
    finally:
        await release_advisory_lock(lease, _lock_key())
