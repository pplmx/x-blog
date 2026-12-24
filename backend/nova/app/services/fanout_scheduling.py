"""Optional Procrastinate scheduling for notification fan-out jobs.

The synchronous fallback keeps SQLite tests and deployments without a worker
working; when ``NOTIFICATION_FANOUT_ASYNC=1`` (compose sets it), publish and
bulk-comment approval fan-out run in the periodic worker with retryable jobs so
SMTP/Web Push bursts never block an HTTP request.
"""

from __future__ import annotations

import os

from app.middleware.logging import get_logger

logger = get_logger(__name__)


def notifications_fanout_async_enabled() -> bool:
    return os.getenv("NOTIFICATION_FANOUT_ASYNC", "").strip().lower() in {"1", "true", "yes", "on"}


async def _defer(task_attribute: str, **kwargs) -> bool:
    if not notifications_fanout_async_enabled():
        return False
    try:
        from app.ops import tasks

        task = getattr(tasks, task_attribute)
        await task.defer_async(**kwargs)
        return True
    except Exception as exc:  # noqa: BLE001 — fall back to inline fan-out
        logger.warning(
            "fanout_job_enqueue_failed",
            extra={"task": task_attribute, "error": str(exc)[:300]},
        )
        return False


async def enqueue_publish_fanout(post_id: int) -> bool:
    return await _defer("publish_fanout", post_id=post_id)


async def enqueue_comment_approval_fanout(comment_ids: list[int]) -> bool:
    return await _defer("comment_approval_fanout", comment_ids=comment_ids)


async def enqueue_new_post_push_retry(post_id: int, endpoints: list[str]) -> bool:
    return await _defer("retry_new_post_push", post_id=post_id, endpoints=endpoints)
