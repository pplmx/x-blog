"""Queue and worker gauges exposed for Prometheus scrapes."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import is_sqlite

_JOBS = text(
    """
    SELECT queue_name::text, status::text, count(*)::bigint
    FROM procrastinate_jobs
    GROUP BY queue_name, status
    """
)
_WORKERS = text(
    """
    SELECT count(*)::bigint,
           coalesce(max(extract(epoch FROM (now() - last_heartbeat))), 0)::float8
    FROM procrastinate_workers
    """
)
_STATUSES = ("todo", "doing", "succeeded", "failed", "cancelled", "aborting", "aborted")


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


async def render(db: AsyncSession) -> str:
    """Render the Procrastinate queue/worker state in Prometheus text format.

    The queue tables only exist in the PostgreSQL deployment (the worker uses
    that same database); SQLite is a local-only test/dev mode, so asking for
    these metrics there is a server error rather than a silently empty graph.
    """
    if is_sqlite:
        raise RuntimeError("queue metrics require PostgreSQL")

    jobs = (await db.execute(_JOBS)).all()
    worker_count, heartbeat_age = (await db.execute(_WORKERS)).one()

    counts: dict[tuple[str, str], int] = {}
    queues: set[str] = set()
    for queue, status, count in jobs:
        queues.add(queue)
        counts[(queue, status)] = int(count)

    lines = [
        "# HELP xblog_queue_jobs Procrastinate jobs by queue and status.",
        "# TYPE xblog_queue_jobs gauge",
    ]
    for queue in sorted(queues):
        for status in _STATUSES:
            lines.append(
                f'xblog_queue_jobs{{queue="{_escape_label(queue)}",status="{status}"}} {counts.get((queue, status), 0)}'
            )
    lines.extend(
        [
            "# HELP xblog_workers Procrastinate workers that have registered a heartbeat.",
            "# TYPE xblog_workers gauge",
            f"xblog_workers {int(worker_count)}",
            "# HELP xblog_worker_heartbeat_age_seconds Age of the newest worker heartbeat.",
            "# TYPE xblog_worker_heartbeat_age_seconds gauge",
            f"xblog_worker_heartbeat_age_seconds {float(heartbeat_age):.3f}",
        ]
    )
    return "\n".join(lines) + "\n"
