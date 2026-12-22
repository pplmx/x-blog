#!/usr/bin/env python
"""Digest CLI — the cron-friendly entrypoint for recurring reader emails.

The worker schedules the weekly new-posts digest and the monthly personal
reading recap; this standalone command lets operators trigger either one
manually or preview them with ``--dry-run`` (no SMTP send, no stamps).

Examples::

    # Deliver the weekly digest to today's eligible readers.
    python -m app.digest_cli send-weekly

    # Report who/what would go out without sending or stamping anything.
    python -m app.digest_cli send-weekly --dry-run

    # Deliver the previous-month reading recap to opted-in readers.
    python -m app.digest_cli send-monthly-recap --dry-run

Exit code 0 even when SMTP is not configured or delivery is skipped — the job
is best-effort and the cron log is the audit trail.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from app.core.database import AsyncSessionLocal
from app.services.digest import send_weekly_digest
from app.services.reading_recap import send_monthly_reading_recap

_COMMANDS = ("send-weekly", "send-monthly-recap")


async def main_async(command: str = "send-weekly", dry_run: bool = False) -> int:
    async with AsyncSessionLocal() as db:
        if command == "send-monthly-recap":
            summary = await send_monthly_reading_recap(db, dry_run=dry_run)
        else:
            summary = await send_weekly_digest(db, dry_run=dry_run)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="digest_cli", description="X-Blog recurring reader emails")
    parser.add_argument(
        "command",
        nargs="?",
        choices=_COMMANDS,
        default="send-weekly",
        help="which recurring email job to run (default: send-weekly)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build and report without sending any mail or stamping send markers.",
    )
    args = parser.parse_args(argv)
    return asyncio.run(main_async(args.command, args.dry_run))


if __name__ == "__main__":
    sys.exit(main())
