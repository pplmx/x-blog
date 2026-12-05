"""Procrastinate worker entrypoint: periodic fan-out + weekly digest.

Run with ``python -m app.worker`` (see ``just worker``). The worker applies
Procrastinate's own schema on first start, then runs the periodic registry.
"""

from __future__ import annotations

import asyncio

from app.config import settings
from app.database import is_sqlite
from app.middleware import setup_logging
from app.middleware.logging import get_logger
from app.tasks import app

# Periodic ticks succeed constantly (one per minute plus the weekly digest);
# retaining every successful row would grow procrastinate_jobs by ~525k rows a
# year. Failed jobs stay for inspection/retry.
DELETE_JOBS = "successful"


async def main() -> None:
    setup_logging()
    logger = get_logger(__name__)
    if is_sqlite:
        raise SystemExit("Procrastinate requires PostgreSQL; set DATABASE_URL to a postgresql:// URL")
    async with app.open_async():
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
