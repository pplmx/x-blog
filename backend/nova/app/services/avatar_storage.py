"""Avatar image validation and file storage shared by reader and admin profiles.

Both surfaces store avatars as ``{uuid4}.{ext}`` in a caller-owned
static/avatars directory and apply the same defense-in-depth image pipeline
(content-type whitelist, size cap, magic bytes, full Pillow decode,
never-larger re-encode that strips EXIF). Keeping validation and filename
whitelist here guarantees the two upload/delete paths cannot drift apart.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from uuid import uuid4

from PIL import UnidentifiedImageError

from app.media.image_validation import (
    ALLOWED_TYPES,
    ALLOWED_TYPES_MAP,
    MAX_SIZE,
    has_matching_magic_bytes,
    optimize_image,
    verify_image_decodes,
)

logger = logging.getLogger(__name__)

# Stored as `{uuid4}.{ext}` (same shape as media uploads); delete whitelists
# this exact shape so a DB value can never become a filesystem path outside
# the avatar directory (mirrors upload.py's _FILENAME_RE).
_AVATAR_FILENAME_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.(jpg|jpeg|png|gif|webp)$"
)


def validate_and_optimize_avatar(content_type: str | None, contents: bytes) -> bytes:
    """Validate avatar bytes and return the optimized image bytes."""
    if content_type not in ALLOWED_TYPES:
        raise ValueError("Unsupported file type")
    if len(contents) > MAX_SIZE:
        raise ValueError("File too large (max 5MB)")
    if not has_matching_magic_bytes(contents, content_type):
        raise ValueError("File content does not match the declared image type")
    try:
        verify_image_decodes(contents)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError("File is not a valid image") from exc
    return optimize_image(contents, content_type)


def write_avatar_file(avatar_dir: Path, content_type: str | None, contents: bytes) -> str:
    """Write an already-validated avatar and return its public /static URL."""
    ext = ALLOWED_TYPES_MAP.get(content_type or "", "jpg")
    filename = f"{uuid4()}.{ext}"
    avatar_dir.mkdir(parents=True, exist_ok=True)
    (avatar_dir / filename).write_bytes(contents)
    return f"/static/avatars/{filename}"


def delete_avatar_file(avatar_dir: Path, avatar_url: str | None) -> None:
    """Best-effort delete of a stored avatar file, given its /static URL.

    Only ever removes a file whose name matches the exact avatar shape so a
    corrupted/foreign avatar_url value cannot escape ``avatar_dir``. A missing
    file is fine — the URL is the source of truth and a stale row must not
    fail the write that cleans it up.
    """
    if not avatar_url:
        return
    name = avatar_url.rsplit("/", 1)[-1]
    if not _AVATAR_FILENAME_RE.match(name):
        return
    path = avatar_dir / name
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("could not remove stale avatar file %s", path)
