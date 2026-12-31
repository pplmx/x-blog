"""Filesystem locations and URL patterns for uploaded media.

Kept free of router imports so services (content health, backup) can reference
the uploads convention without depending on the HTTP layer.
"""

from __future__ import annotations

import re
from pathlib import Path

# backend/nova/static (app/media/media_paths.py -> parents[2])
STATIC_DIR = Path(__file__).resolve().parents[2] / "static"

_UUID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"

# References to uploaded images inside post content/cover_image, including
# responsive derivative URLs (`<uuid>-w480.webp`). The captured third group is
# the full filename token; use upload_reference_key() to normalize it to the
# original's stem key shared by the original and all its derivatives.
UPLOAD_URL_RE = re.compile(rf"/static/uploads/(\d{{4}})/(\d{{2}})/({_UUID_PATTERN}(?:-w[1-9]\d*)?\.[a-z]+)")
_UPLOAD_URL_PATH_RE = re.compile(r"^/static/uploads/(\d{4})/(\d{2})/([^/]+)$")


def upload_reference_key(year: str, month: str, filename: str) -> str:
    """Stable stem key joining an original upload URL and its derivatives."""
    stem = filename.rsplit(".", 1)[0]
    if "-w" in stem:
        stem = stem.rsplit("-w", 1)[0]
    return f"/static/uploads/{year}/{month}/{stem}"


def upload_reference_key_from_url(url: str) -> str:
    """Normalize a canonical original or derivative URL to its stem key."""
    match = _UPLOAD_URL_PATH_RE.fullmatch(url)
    if match is None:
        return url
    return upload_reference_key(match.group(1), match.group(2), match.group(3))
