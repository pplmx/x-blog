"""Conditional-response helper: strong ETag, If-None-Match 304, Cache-Control.

Public GET endpoints opt out of the global ``no-store`` default
(``middleware/cache.py``) by building their responses through here: a
strong ETag lets revalidating clients (feed readers, crawlers, browsers) get a
cheap 304 instead of a re-downloaded body, and ``Cache-Control`` bounds how long
browsers and shared caches may serve the payload before revalidating —
so a post write is visible within that window via the changed ETag.

The feeds/sitemap used an inline version of this (``rss._feed_response``);
this is now the single implementation for both feeds and the public
JSON list endpoints. Write-on-read and private endpoints keep the ``no-store``
default on purpose.
"""

from __future__ import annotations

import json
import os
from hashlib import sha1, sha256

from fastapi import Request
from fastapi.responses import Response

# Cache-Control for cacheable public payloads. ``max-age=60`` bounds how long a
# response may be served without revalidation after a write (~60s staleness
# window for a blog); beyond that a conditional GET revalidates with
# If-None-Match and, if unchanged, returns a 304 instead of the body.
PUBLIC_CACHE_CONTROL = "public, max-age=60"
_GZIP_MINIMUM_SIZE = int(os.getenv("GZIP_MINIMUM_SIZE", "500"))


def _accepts_gzip(request: Request) -> bool:
    for part in request.headers.get("accept-encoding", "").split(","):
        pieces = [p.strip().lower() for p in part.split(";")]
        if not pieces or pieces[0] != "gzip":
            continue
        if any(p.split("=", 1)[0].strip() == "q" and p.split("=", 1)[-1].strip() == "0" for p in pieces[1:]):
            continue
        return True
    return False


def _etag_for(body: bytes, request: Request, digest=sha1) -> str:
    """Strong ETag keyed by the selected content-coding as well as the body."""
    encoded = body + (b"|gzip" if len(body) >= _GZIP_MINIMUM_SIZE and _accepts_gzip(request) else b"")
    return f'"{digest(encoded).hexdigest()}"'


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    """RFC 9110 weak comparison: ignore ``W/`` prefixes and honor ``*``."""
    if not if_none_match:
        return False
    target = etag.strip()
    if target.startswith("W/"):
        target = target[2:]
    for candidate in if_none_match.split(","):
        value = candidate.strip()
        if value == "*":
            return True
        if value.startswith("W/"):
            value = value[2:]
        if value == target:
            return True
    return False


def conditional_response(
    body: str,
    media_type: str,
    request: Request,
    cache_control: str = PUBLIC_CACHE_CONTROL,
) -> Response:
    """Build a 200 with a strong ETag + Cache-Control, or a 304 on a revalidate.

    The ETag is a stable hash of the serialized body: it only changes when the
    underlying data changes, so ``If-None-Match`` revalidation gets a 304 while
    the content is unchanged. A 304 carries the same Cache-Control so the stored
    copy's freshness window is refreshed instead of becoming unusable.
    """
    etag = _etag_for(body.encode("utf-8"), request)
    headers = {"ETag": etag, "Cache-Control": cache_control, "Vary": "Accept-Encoding"}
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type=media_type, headers=headers)


def conditional_bytes(
    body: bytes,
    media_type: str,
    request: Request,
    cache_control: str = PUBLIC_CACHE_CONTROL,
) -> Response:
    """Binary variant of conditional_response (EPUB/archive downloads)."""
    etag = _etag_for(body, request, digest=sha256)
    headers = {"ETag": etag, "Cache-Control": cache_control, "Vary": "Accept-Encoding"}
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type=media_type, headers=headers)


def conditional_json(
    serialized: object,
    request: Request,
    cache_control: str = PUBLIC_CACHE_CONTROL,
) -> Response:
    """Serialize an already-validated payload to JSON and wrap it conditionally.

    Uses compact separators so the hash input is deterministic; the same
    function is used for both the 200 body and the 304 ETag computation.
    """
    body = json.dumps(serialized, ensure_ascii=False, separators=(",", ":"))
    return conditional_response(body, "application/json", request, cache_control)
