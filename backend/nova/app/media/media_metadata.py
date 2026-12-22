"""Shared contract helpers for media-library alt text and caption metadata.

The metadata is stored in the ``media_metadata`` table keyed by the canonical
original upload URL (``/static/uploads/YYYY/MM/<uuid>.<ext>``). Both the admin
API and the v2 JSON backup restore validate entries through these helpers so
the trimmed-plain-text, length, control-character, and original-path rules
cannot drift between surfaces.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

MAX_ALT_TEXT_LENGTH = 500
MAX_CAPTION_LENGTH = 2000

MEDIA_ORIGINAL_URL_RE = re.compile(
    r"^/static/uploads/(?P<year>20\d{2})/(?P<month>0[1-9]|1[0-2])/"
    r"(?P<filename>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.(?:jpg|jpeg|png|gif|webp))$"
)
_YEAR_RE = re.compile(r"^20\d{2}$")
_MONTH_RE = re.compile(r"^(0[1-9]|1[0-2])$")
_FILENAME_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.(?:jpg|jpeg|png|gif|webp)$")


def parse_media_original_path(year: str, month: str, filename: str) -> tuple[str, str, str] | None:
    """Return ``(year, month, filename)`` when the path is an original upload."""
    if not (_YEAR_RE.fullmatch(year) and _MONTH_RE.fullmatch(month) and _FILENAME_RE.fullmatch(filename)):
        return None
    return year, month, filename


def parse_media_original_url(url: str) -> tuple[str, str, str] | None:
    """Return ``(year, month, filename)`` for a canonical original upload URL."""
    if not isinstance(url, str):
        return None
    match = MEDIA_ORIGINAL_URL_RE.fullmatch(url)
    if match is None:
        return None
    return match["year"], match["month"], match["filename"]


class UploadDerivativeInfo(BaseModel):
    """One width-bounded WebP/AVIF derivative stored beside an original upload."""

    url: str
    format: str
    width: int
    height: int | None = None
    size: int


class UploadImageMetadata(BaseModel):
    """Responsive sources and intrinsic size for one local uploaded image.

    Keyed in read payloads by the original's canonical ``/static/uploads/...``
    path so the Markdown renderer can emit ``<picture>`` sources without
    guessing at derivative existence or original dimensions.
    """

    url: str
    width: int | None = None
    height: int | None = None
    derivatives: list[UploadDerivativeInfo] = Field(default_factory=list)


def normalize_media_text(value: object, *, field: str, max_length: int) -> str:
    """Validate and normalize one metadata text field.

    Rejects non-strings, NUL/control characters (C0, DEL, and C1), trims
    surrounding whitespace, and bounds the trimmed length.
    """
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    trimmed = value.strip()
    if any(ord(ch) < 32 or 0x7F <= ord(ch) <= 0x9F for ch in trimmed):
        raise ValueError(f"{field} must not contain NUL or control characters")
    if len(trimmed) > max_length:
        raise ValueError(f"{field} must be at most {max_length} characters")
    return trimmed
