"""Docker healthcheck for the Procrastinate worker.

Checks that some worker wrote a heartbeat recently. Procrastinate updates the
heartbeat every 10 seconds; a 120-second window tolerates a slow tick without
reporting a live worker as healthy long after it stopped.
"""

from __future__ import annotations

import os
import sys

import psycopg

HEARTBEAT_WINDOW = "120 seconds"


def _conninfo() -> str:
    url = os.getenv("DATABASE_URL", "")
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg2://", "postgresql+psycopg://"):
        if url.startswith(prefix):
            return "postgresql://" + url.split("://", 1)[1]
    return url


def check() -> bool:
    """True when the Procrastinate worker table has a recent heartbeat."""
    url = _conninfo()
    if not url.startswith(("postgresql://", "postgres://")):
        return False
    with psycopg.connect(url, connect_timeout=3) as conn:
        row = conn.execute(
            f"SELECT count(*) FROM procrastinate_workers WHERE last_heartbeat > now() - interval '{HEARTBEAT_WINDOW}'"
        ).fetchone()
    return bool(row and row[0])


def main() -> None:
    try:
        healthy = check()
    except Exception as exc:  # noqa: BLE001 — a healthcheck must report, not traceback
        print(f"worker healthcheck failed: {exc}", file=sys.stderr)
        healthy = False
    sys.exit(0 if healthy else 1)


if __name__ == "__main__":
    main()
