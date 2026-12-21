#!/usr/bin/env python
"""Backfill responsive WebP/AVIF derivatives for existing image uploads.

Idempotent filesystem tool (issue #137) — no database or migration needed. It
walks ``static/uploads`` (or ``--root``), leaves every original untouched, and
writes any missing width-bounded derivatives beside each original:

    <original stem>-w<width>.<webp|avif>    # widths: 480, 960, 1600

Already-present variants are skipped, animated or narrower-than-target images
are skipped (the original remains the fallback), and corrupt/non-image files
are counted as failed without aborting the walk. Originals never get upscaled.

Prints a JSON report with ``created`` / ``skipped`` / ``failed`` counts and
exits 0 even when individual files failed (the counts are the audit trail).

Examples::

    # Backfill the default static/uploads directory.
    python scripts/backfill_image_derivatives.py

    # Backfill an explicit uploads directory (e.g. a mounted volume).
    python scripts/backfill_image_derivatives.py --root /app/static/uploads
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from app.media.image_derivatives import backfill_image_derivatives  # noqa: E402

DEFAULT_UPLOADS_ROOT = BACKEND_ROOT / "static" / "uploads"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill responsive image derivatives")
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_UPLOADS_ROOT,
        help="Uploads root to scan (default: backend/nova/static/uploads)",
    )
    args = parser.parse_args(argv)
    report = backfill_image_derivatives(args.root)
    print(json.dumps(report.as_dict(), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
