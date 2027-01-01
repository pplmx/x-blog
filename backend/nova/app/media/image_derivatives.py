"""Responsive WebP/AVIF derivatives for uploaded images (issue #137).

Uploaded originals keep their existing path/URL (``YYYY/MM/<uuid>.<ext>``) and
bytes. Width-bounded derivatives are stored beside the original with
deterministic, non-colliding names::

    <original stem>-w<width>.<format>    # format is webp or avif

For a normal upload ``<uuid>.jpg``, the 480px WebP derivative is
``<uuid>-w480.webp``. The original filename contract is ``<uuid>.<ext>`` (the
delete routes reject anything else), so a derivative can never match an
original. Widest target first? No: targets are the fixed responsive widths at
or below the source width (never upscaling).

The module is deliberately filesystem-only (no database rows): media-library
metadata is derived by scanning the original's directory, which keeps existing
uploads valid and makes the backfill command idempotent without a migration.
"""

from __future__ import annotations

import contextlib
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from app.media.image_validation import MAX_IMAGE_PIXELS

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

logger = logging.getLogger(__name__)

# Responsive target widths. A derivative is only produced when
# target_width <= source_width, so small originals are never upscaled.
RESPONSIVE_WIDTHS: tuple[int, ...] = (480, 960, 1600)
DERIVATIVE_FORMATS: tuple[str, ...] = ("webp", "avif")

# Matches ``<stem>-w<width>.(webp|avif)``. Used both to recognise stored
# derivatives (so the media listing/backfill never treats them as originals)
# and to find every derivative belonging to an original on deletion.
_DERIVATIVE_NAME_RE = re.compile(r"^(?P<stem>.+)-w(?P<width>[1-9]\d*)\.(?P<format>webp|avif)$")

_FORMAT_SAVE_OPTIONS: dict[str, dict[str, int]] = {
    "webp": {"quality": 80, "method": 6},
    "avif": {"quality": 60},
}


@dataclass(frozen=True)
class DerivativeFile:
    """One derivative file found beside an original."""

    path: Path
    width: int
    format: str
    size: int


@dataclass
class DerivativeBuildStats:
    """Outcome counts for one original.

    ``created`` and ``skipped`` count derivative files; ``failed`` counts a
    source that could not be decoded or a variant whose encode/write failed.
    An animated source or one narrower than every target counts one skip.
    """

    created: int = 0
    skipped: int = 0
    failed: int = 0
    created_paths: list[Path] = field(default_factory=list)


def parse_derivative_filename(filename: str) -> tuple[str, int, str] | None:
    """Return ``(stem, width, format)`` for a derivative filename, else None."""
    match = _DERIVATIVE_NAME_RE.match(filename)
    if match is None:
        return None
    return match["stem"], int(match["width"]), match["format"]


def is_derivative_filename(filename: str) -> bool:
    """Whether ``filename`` is a stored responsive derivative."""
    return _DERIVATIVE_NAME_RE.match(filename) is not None


def derivative_path(original_path: Path, width: int, image_format: str) -> Path:
    """Deterministic path of one derivative stored beside ``original_path``."""
    return original_path.with_name(f"{original_path.stem}-w{width}.{image_format}")


def scaled_height(source_width: int, source_height: int, target_width: int) -> int:
    """Height preserving aspect ratio for a width-bounded derivative."""
    if source_width <= 0:
        return 1
    return max(1, round(source_height * target_width / source_width))


def scan_derivatives(directory: Path) -> dict[str, list[DerivativeFile]]:
    """Index derivative files in one month directory by their original stem.

    One directory pass serves a whole media-library page instead of rescanning
    the directory for every row.
    """
    by_stem: dict[str, list[DerivativeFile]] = {}
    if not directory.is_dir():
        return by_stem
    try:
        entries = list(directory.iterdir())
    except OSError:
        return by_stem
    for path in entries:
        if not path.is_file():
            continue
        parsed = parse_derivative_filename(path.name)
        if parsed is None:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        stem, width, image_format = parsed
        by_stem.setdefault(stem, []).append(DerivativeFile(path=path, width=width, format=image_format, size=size))
    for derivatives in by_stem.values():
        derivatives.sort(key=lambda item: (item.width, item.format))
    return by_stem


def list_derivative_files(original_path: Path) -> list[DerivativeFile]:
    """List existing derivatives for one original, sorted by width then format."""
    return list(scan_derivatives(original_path.parent).get(original_path.stem, []))


def remove_derivatives(original_path: Path) -> int:
    """Delete every derivative stored beside ``original_path``; return the count."""
    removed = 0
    for derivative in list_derivative_files(original_path):
        derivative.path.unlink(missing_ok=True)
        removed += 1
    return removed


def is_animated_image(image: Image.Image) -> bool:
    """Whether an opened Pillow image has multiple frames."""
    try:
        return bool(getattr(image, "is_animated", False)) or int(getattr(image, "n_frames", 1)) > 1
    except Exception:  # noqa: BLE001 — malformed frame tables fall back to still
        return False


def _prepare_for_export(image: Image.Image) -> Image.Image:
    """Normalise a decoded source to RGB or RGBA for WebP/AVIF encoding."""
    has_alpha = image.mode in {"RGBA", "LA", "PA", "RGBa", "La"} or "transparency" in image.info
    return image.convert("RGBA" if has_alpha else "RGB")


def _encode_image(image: Image.Image, image_format: str) -> bytes:
    """Encode an already-normalised/resized image in ``image_format``."""
    out = BytesIO()
    image.save(out, format=image_format.upper(), **_FORMAT_SAVE_OPTIONS[image_format])
    return out.getvalue()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write bytes beside the target and atomically replace, cleaning up on error."""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        tmp.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def generate_derivatives(
    original_path: Path,
    *,
    widths: Sequence[int] = RESPONSIVE_WIDTHS,
    formats: Sequence[str] = DERIVATIVE_FORMATS,
    skip_existing: bool = True,
) -> DerivativeBuildStats:
    """Generate missing responsive derivatives for one stored original.

    Never raises for an unreadable/corrupt source or a failed encode: callers
    (the upload route and the backfill tool) must keep the original usable.
    Existing derivative files are skipped when ``skip_existing`` is true (the
    idempotent backfill contract); writes are atomic so a failed encode can
    never leave a truncated derivative.
    """
    stats = DerivativeBuildStats()
    try:
        with Image.open(original_path) as source:
            if is_animated_image(source):
                # Re-encoding animated frames through the still-image pipeline
                # would flatten/corrupt them; keep the original as the fallback.
                stats.skipped += 1
                return stats
            source.load()
            source = ImageOps.exif_transpose(source) or source
            source_width, source_height = source.size
            if source_width <= 0 or source_height <= 0:
                stats.failed += 1
                return stats
            eligible_widths = [width for width in widths if width <= source_width]
            if not eligible_widths:
                # Never upscale: an original narrower than every target simply
                # has no responsive derivatives.
                stats.skipped += 1
                return stats
            prepared = _prepare_for_export(source)
            for target_width in eligible_widths:
                target_height = scaled_height(source_width, source_height, target_width)
                resized = (
                    prepared
                    if (target_width, target_height) == prepared.size
                    else prepared.resize((target_width, target_height), Image.Resampling.LANCZOS)
                )
                for image_format in formats:
                    destination = derivative_path(original_path, target_width, image_format)
                    if skip_existing and destination.is_file():
                        stats.skipped += 1
                        continue
                    try:
                        encoded = _encode_image(resized, image_format)
                        _atomic_write_bytes(destination, encoded)
                    except Exception:
                        logger.warning(
                            "image_derivative_encode_failed original=%s format=%s width=%d",
                            original_path,
                            image_format,
                            target_width,
                            exc_info=True,
                        )
                        stats.failed += 1
                        continue
                    stats.created += 1
                    stats.created_paths.append(destination)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        logger.warning("image_derivative_source_unreadable path=%s: %s", original_path, exc)
        stats.failed += 1
    except Exception:
        logger.warning("image_derivative_generation_failed path=%s", original_path, exc_info=True)
        stats.failed += 1
    return stats


@dataclass(frozen=True)
class BackfillReport:
    """Aggregate counts printed by the backfill command."""

    created: int
    skipped: int
    failed: int

    def as_dict(self) -> dict[str, int]:
        return {"created": self.created, "skipped": self.skipped, "failed": self.failed}


def iter_upload_originals(uploads_root: Path) -> list[Path]:
    """Find stored originals under ``uploads_root`` (skipping derivatives/hidden temp files)."""
    if not uploads_root.is_dir():
        return []
    originals: list[Path] = []
    for path in sorted(uploads_root.rglob("*")):
        if not path.is_file():
            continue
        if path.name.startswith(".") or is_derivative_filename(path.name):
            continue
        originals.append(path)
    return originals


def backfill_image_derivatives(
    uploads_root: Path,
    *,
    widths: Sequence[int] = RESPONSIVE_WIDTHS,
    formats: Sequence[str] = DERIVATIVE_FORMATS,
) -> BackfillReport:
    """Backfill missing derivatives for every original under ``uploads_root``.

    Idempotent: existing variants are skipped, corrupt/non-image files count as
    failed and never abort the walk, and animated/too-small originals are
    skipped with their original bytes untouched.
    """
    created = skipped = failed = 0
    for original in iter_upload_originals(uploads_root):
        stats = generate_derivatives(original, widths=widths, formats=formats, skip_existing=True)
        created += stats.created
        skipped += stats.skipped
        failed += stats.failed
    return BackfillReport(created=created, skipped=skipped, failed=failed)
