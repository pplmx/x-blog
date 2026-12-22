"""Validation and feed metadata helpers for uploaded post audio.

Audio is stored under ``static/audio/{year}/{month}/{uuid}.{ext}``. Upload
validation never trusts the client Content-Type alone: it resolves the
canonical extension/MIME pair from both the filename suffix and declared type,
caps the bytes read, and checks container magic bytes before writing.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from app.media import media_paths

ALLOWED_AUDIO_TYPES = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
}
ALLOWED_AUDIO_EXTENSIONS = {"mp3": "mp3", "m4a": "m4a", "ogg": "ogg", "wav": "wav"}
AUDIO_MIME_BY_EXTENSION = {
    "mp3": "audio/mpeg",
    "m4a": "audio/mp4",
    "ogg": "audio/ogg",
    "wav": "audio/wav",
}
MAX_AUDIO_SIZE = 50 * 1024 * 1024  # 50MB


def resolve_audio_format(content_type: str | None, filename: str | None) -> tuple[str, str] | None:
    """Resolve ``(extension, mime)`` for an upload, rejecting mismatched hints."""
    suffix = Path(filename or "").suffix.lstrip(".").lower()
    raw_type = (content_type or "").split(";", 1)[0].strip().lower()
    declared = ALLOWED_AUDIO_TYPES.get(raw_type)
    neutral_type = not raw_type or raw_type == "application/octet-stream"
    if not neutral_type and declared is None:
        return None
    if suffix:
        by_suffix = ALLOWED_AUDIO_EXTENSIONS.get(suffix)
        if not by_suffix or (declared and declared != by_suffix):
            return None
        return by_suffix, AUDIO_MIME_BY_EXTENSION[by_suffix]
    if declared:
        return declared, AUDIO_MIME_BY_EXTENSION[declared]
    return None


def has_matching_audio_magic_bytes(contents: bytes, extension: str) -> bool:
    """Check the leading bytes match the resolved audio container."""
    if not contents:
        return False
    if extension == "mp3":
        if contents.startswith(b"ID3"):
            return True
        return len(contents) >= 2 and contents[0] == 0xFF and (contents[1] & 0xE0) == 0xE0
    if extension == "m4a":
        return len(contents) >= 12 and contents[4:8] == b"ftyp"
    if extension == "ogg":
        return contents.startswith(b"OggS")
    if extension == "wav":
        return len(contents) >= 12 and contents[:4] == b"RIFF" and contents[8:12] == b"WAVE"
    return False


def audio_enclosure_metadata(audio_url: str) -> tuple[str, int]:
    """Return ``(mime_type, size_bytes)`` for a Podcast RSS enclosure.

    Uploaded files are resolved from the canonical static/audio path; external
    URLs (or a vanished file) still yield a safe extension-derived MIME and a
    zero length fallback rather than failing the whole feed.
    """
    path = urlparse(audio_url).path
    extension = Path(path).suffix.lstrip(".").lower()
    mime = AUDIO_MIME_BY_EXTENSION.get(extension, "audio/mpeg")
    size = 0
    match = media_paths.AUDIO_URL_RE.fullmatch(path)
    if match:
        year, month, filename = match.groups()
        filepath = media_paths.STATIC_DIR / "audio" / year / month / filename
        try:
            size = filepath.stat().st_size
        except OSError:
            size = 0
    return mime, size
