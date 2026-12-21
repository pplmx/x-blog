"""Shared base64url encoding helpers (unpadded, URL-safe alphabet)."""

from __future__ import annotations

import base64
import binascii


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    """Decode an unpadded/padded base64url string; malformed input raises ValueError."""
    if not value or any(ch.isspace() for ch in value):
        raise ValueError("Invalid base64url value")
    padded = value + "=" * (-len(value) % 4)
    try:
        return base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise ValueError("Invalid base64url value") from exc
