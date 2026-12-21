"""Responsive image metadata for Markdown read payloads.

Kept in the media layer so post/page/preview routers can describe uploaded
images without importing the upload HTTP router (``app.routers.upload``).
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from app.media import media_paths
from app.media.image_derivatives import (
    DerivativeFile,
    list_derivative_files,
    scaled_height,
)
from app.media.media_metadata import parse_media_original_path
from app.schemas import UploadDerivativeInfo, UploadImageMetadata


def derivative_infos(
    full_path: Path,
    year: str,
    month: str,
    width: int | None,
    height: int | None,
    derivatives: list[DerivativeFile] | None = None,
) -> list[UploadDerivativeInfo]:
    """Describe the derivatives stored beside one upload (filesystem-derived)."""
    infos: list[UploadDerivativeInfo] = []
    for derivative in derivatives if derivatives is not None else list_derivative_files(full_path):
        derivative_height: int | None = None
        if width and height:
            derivative_height = scaled_height(width, height, derivative.width)
        else:
            try:
                with Image.open(derivative.path) as image:
                    derivative_height = image.height
            except OSError:
                pass
        infos.append(
            UploadDerivativeInfo(
                url=f"/static/uploads/{year}/{month}/{derivative.path.name}",
                format=derivative.format,
                width=derivative.width,
                height=derivative_height,
                size=derivative.size,
            )
        )
    return infos


def image_metadata_for_content(content: str | None) -> dict[str, UploadImageMetadata]:
    """Resolve local uploaded-image metadata for Markdown content.

    Read payloads (posts, pages, previews) carry this map so the renderer can
    emit responsive ``<picture>`` sources from derivatives that actually exist
    on disk — without exposing nonexistent URLs or guessing original
    dimensions. Only strict upload paths under ``media_paths.STATIC_DIR/uploads``
    are resolved; external URLs never appear and simply fall back to the
    original image in the renderer.
    """
    if not content:
        return {}
    metadata: dict[str, UploadImageMetadata] = {}
    for year, month, filename in media_paths.UPLOAD_URL_RE.findall(content):
        if parse_media_original_path(year, month, filename) is None:
            continue
        url = f"/static/uploads/{year}/{month}/{filename}"
        if url in metadata:
            continue
        filepath = media_paths.STATIC_DIR / "uploads" / year / month / filename
        if not filepath.is_file():
            continue
        width = height = None
        try:
            with Image.open(filepath) as image:
                width, height = image.size
        except OSError, ValueError:
            pass  # best-effort dimensions; still expose any derivatives on disk
        metadata[url] = UploadImageMetadata(
            url=url,
            width=width,
            height=height,
            derivatives=derivative_infos(filepath, year, month, width, height),
        )
    return metadata
