"""Shared upload boundary for Markdown import endpoints (posts and pages)."""

from __future__ import annotations

from fastapi import HTTPException, UploadFile, status

from app.services.markdown_import import MAX_IMPORT_BYTES

_ALLOWED_MARKDOWN_TYPES = {
    "text/markdown",
    "text/x-markdown",
    "text/plain",
    "application/octet-stream",
    "",
}


async def read_markdown_upload(file: UploadFile) -> str:
    """Validate and decode an uploaded Markdown file before any parsing/DB work.

    Browsers append parameters (``text/markdown; charset=utf-8``); compare the
    media type alone. Both the extension and declared type must be
    Markdown-compatible (a .md file mislabeled as an image is rejected).
    """
    filename = (file.filename or "").strip().lower()
    content_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    if not filename.endswith((".md", ".markdown")) or content_type not in _ALLOWED_MARKDOWN_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Only Markdown files are supported",
        )
    raw = await file.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Markdown file is too large (max {MAX_IMPORT_BYTES} bytes)",
        )
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="Markdown file must be UTF-8") from exc
