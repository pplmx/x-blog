"""Procrastinate worker entrypoint: periodic fan-out + weekly digest.

Run with ``python -m app.worker`` (see ``just worker``). The worker applies
Procrastinate's own schema on first start, then runs the periodic registry.
"""

from __future__ import annotations

import asyncio

import psycopg

from app.core.config import settings
from app.core.database import is_sqlite
from app.core.migrations import run_migrations
from app.middleware import setup_logging
from app.middleware.logging import get_logger
from app.ops.tasks import app, conninfo

# Periodic ticks succeed constantly (one per minute plus the weekly digest);
# retaining every successful row would grow procrastinate_jobs by ~525k rows a
# year. Failed jobs stay for inspection/retry.
DELETE_JOBS = "successful"


def _schema_present() -> bool:
    """Whether Procrastinate's job tables already exist in the target DB."""
    with psycopg.connect(conninfo(), connect_timeout=3) as conn:
        row = conn.execute("SELECT to_regclass('procrastinate_jobs')").fetchone()
    return bool(row and row[0])


async def main() -> None:
    setup_logging()
    logger = get_logger(__name__)
    if is_sqlite:
        raise SystemExit("Procrastinate requires PostgreSQL; set DATABASE_URL to a postgresql:// URL")
    # Apply the app's one-time scheduled-post stamp and other data migrations
    # before the periodic worker can claim a backlog. The backend applies the
    # same migrations on startup; both paths are idempotent.
    run_migrations()
    async with app.open_async():
        # Procrastinate's schema is not re-appliable (a second run raises
        # DuplicateObject), so apply it only on a fresh database. Upgrades are
        # an explicit `procrastinate schema --apply` step.
        if not _schema_present():
            await app.schema_manager.apply_schema_async()
        logger.info("worker_started", extra={"database": settings.database_url.split("@")[-1]})
        await app.run_worker_async(
            wait=True,
            concurrency=2,
            name="xblog-periodic",
            delete_jobs=DELETE_JOBS,
        )


def run() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    run()
