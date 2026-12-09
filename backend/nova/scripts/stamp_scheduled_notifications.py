"""Mark historical scheduled posts as already announced.

Run after applying migrations and before starting the Procrastinate worker for
the first time on a database that predates the scheduled-post fan-out stamp.
The default is a dry run; pass ``--apply`` to write.

    DATABASE_URL='postgresql://user:password@host:5432/xblog' \
        uv run python scripts/stamp_scheduled_notifications.py --before 2026-12-09T00:00:00Z

Pick the deploy cutover time (not "now" repeatedly): posts with
``publish_at`` at or before it are suppressed; later crossings fan out normally.
"""

import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime

sys.path.insert(0, ".")

os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("JWT_SECRET_KEY", "scheduled-notification-cutover")

from app.database import AsyncSessionLocal  # noqa: E402
from app.repositories.notifications import stamp_due_scheduled_posts_before  # noqa: E402


def _parse_cutoff(raw: str) -> datetime:
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid ISO timestamp: {raw!r}") from exc
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


async def _run(cutoff: datetime, apply: bool) -> int:
    async with AsyncSessionLocal() as db:
        count = await stamp_due_scheduled_posts_before(db, cutoff, dry_run=not apply)
        if apply:
            print(f"stamped {count} scheduled post(s) at or before {cutoff.isoformat()}Z")
        else:
            print(f"would stamp {count} scheduled post(s) at or before {cutoff.isoformat()}Z (pass --apply)")
        return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", required=True, type=_parse_cutoff, help="ISO timestamp cutoff")
    parser.add_argument("--apply", action="store_true", help="write the stamp; default is a dry run")
    args = parser.parse_args()
    asyncio.run(_run(args.before, args.apply))


if __name__ == "__main__":
    main()
