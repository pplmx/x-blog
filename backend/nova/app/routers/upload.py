from __future__ import annotations

import logging
import re
import uuid
from contextlib import suppress
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from PIL import Image, UnidentifiedImageError
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.auth import User, get_current_admin
from app.cache import upload_refs_cache
from app.database import get_db

# Image validation/optimization shared with the reader avatar uploader
# — the security surface lives in one place (app/image_validation.py).
# Private-name aliases keep the module's pre-existing API (used by tests) stable.
from app.image_derivatives import (
    DerivativeFile,
    generate_derivatives,
    is_derivative_filename,
    list_derivative_files,
    remove_derivatives,
    scaled_height,
    scan_derivatives,
)
from app.image_validation import (
    ALLOWED_EXTENSIONS,
    ALLOWED_TYPES,
    ALLOWED_TYPES_MAP,
    MAX_SIZE,
)
from app.image_validation import (
    has_matching_magic_bytes as _has_matching_magic_bytes,
)
from app.image_validation import (
    optimize_image as _optimize_image,
)
from app.image_validation import (
    verify_image_decodes as _verify_image_decodes,
)
from app.limiter import RATE_LIMIT_WRITE, limiter
from app.media_metadata import parse_media_original_path
from app.schemas import (
    MediaMetadata,
    MediaMetadataUpdate,
    PageInt,
    PaginationMeta,
    UploadBatchDeleteRequest,
    UploadCleanupResponse,
    UploadDerivativeInfo,
    UploadFileInfo,
    UploadImageMetadata,
    UploadImageResponse,
    UploadListResponse,
    UploadPostRef,
)
from app.services import audit as audit_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/upload", tags=["upload"])

# Upload filenames are `{uuid4}.{ext}` (see upload_image below); a month dir
# never holds anything else, so the delete route can whitelist the exact shape
# rather than defer to the filesystem.
_FILENAME_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.(jpg|jpeg|png|gif|webp)$")
_YEAR_RE = re.compile(r"^20\d{2}$")
_MONTH_RE = re.compile(r"^(0[1-9]|1[0-2])$")
# References to uploaded images inside post content/cover_image.
_UPLOAD_URL_RE = re.compile(r"/static/uploads/(\d{4})/(\d{2})/([0-9a-f-]{36}\.[a-z]+)")

STATIC_DIR = Path(__file__).parent.parent.parent / "static"


@router.post("", response_model=UploadImageResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def upload_image(
    request: Request,  # noqa: ARG001
    _current_user: Annotated[User, Depends(get_current_admin)],
    file: Annotated[UploadFile, File()],
):
    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(400, detail="Unsupported file type")
    # Cap memory: read at most MAX_SIZE+1 bytes and reject before an oversized
    # body balloons RAM (reading the whole stream first would buffer it all).
    contents = await file.read(MAX_SIZE + 1)
    if len(contents) > MAX_SIZE:
        raise HTTPException(400, detail="File too large (max 5MB)")
    if not _has_matching_magic_bytes(contents, file.content_type):
        raise HTTPException(400, detail="File content does not match the declared image type")
    try:
        _verify_image_decodes(contents)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise HTTPException(400, detail="File is not a valid image") from exc

    # Re-encode in the same format to shrink + strip EXIF.
    # Never-larger + never-rejecting, and the extension/URL is untouched so the
    # media library and every existing post reference stay valid.
    contents = _optimize_image(contents, file.content_type)

    # Safely extract file extension — guards against path traversal via filename
    safe_ext = Path(file.filename or "").suffix.lstrip(".").lower()
    # Fall back to content-type-derived extension if suffix is missing or unsafe
    ext = ALLOWED_TYPES_MAP.get(file.content_type, "jpg") if safe_ext not in ALLOWED_EXTENSIONS else safe_ext
    filename = f"{uuid.uuid4()}.{ext}"

    # Directory keyed on naive-UTC now (the same clock the media listing uses
    # for uploaded_at via st_mtime → UTC) — datetime.now() (server-local) could
    # write into a month/year directory ahead of the timestamp the library
    # reports for the file on a non-UTC box near a boundary.
    now = datetime.now(UTC).replace(tzinfo=None)
    upload_dir = STATIC_DIR / "uploads" / str(now.year) / f"{now.month:02d}"
    upload_dir.mkdir(parents=True, exist_ok=True)

    filepath = upload_dir / filename
    filepath.write_bytes(contents)

    # Width-bounded WebP/AVIF derivatives live beside the original. This is
    # strictly best-effort: the original was already validated and written, so
    # an encoder failure (or an animated source) cannot fail the upload.
    try:
        generate_derivatives(filepath)
    except Exception:
        logger.warning("image_derivative_generation_failed path=%s", filepath, exc_info=True)

    # Return dimensions alongside the bare URL. The editor appends ?w=&h= to
    # the markdown URL so MarkdownContent can reserve the image box; the media
    # library and delete API keep using the bare canonical URL.
    width = height = None
    try:
        with Image.open(BytesIO(contents)) as image:
            width, height = image.size
    except OSError, ValueError:
        pass
    year, month = str(now.year), f"{now.month:02d}"
    return UploadImageResponse(
        url=f"/static/uploads/{year}/{month}/{filename}",
        width=width,
        height=height,
        derivatives=_derivative_infos(filepath, year, month, width, height),
    )


async def _collect_upload_references(db: AsyncSession) -> dict[str, list[tuple[int, str]]]:
    """Map `/static/uploads/...` URL -> [(post id, post title)] for every post
    whose content or cover_image embeds that URL.

    One pass over the posts table (substring scan of the stored markdown), so a
    media query never turns into an N+1 walk over the uploads directory. The
    scan is over the exact upload URL form, so a post counts as referencing an
    image whether it appears inline (content) or as the cover.
    """
    result = await db.execute(select(models.Post.id, models.Post.title, models.Post.content, models.Post.cover_image))
    refs: dict[str, list[tuple[int, str]]] = {}
    for post_id, title, content, cover_image in result.all():
        joined = " ".join(text for text in (content, cover_image) if text)
        for url in _UPLOAD_URL_RE.findall(joined):
            refs.setdefault(f"/static/uploads/{url[0]}/{url[1]}/{url[2]}", []).append((post_id, title))
    return refs


async def _get_upload_references(db: AsyncSession) -> dict[str, list[tuple[int, str]]]:
    """Cached media-library reference map.

    The listing used to run the full _collect_upload_references scan — a regex
    pass streaming every post's stored markdown — for EACH list render, filename
    search, and page turn. The map is stable between post writes, so serve it
    from a short-TTL cache: 30s as a safety net, and every post write already
    clears it via clear_posts_list_cache (content/cover_image are its sources).
    Display-only decoration — the delete/batch-delete guards probe the DB live
    through _referencing_posts, so a transiently stale badge can never bypass
    the reference check. The cached value is read-only to callers (built once,
    consumed via .get), so sharing the dict across requests is safe.
    """
    cached = upload_refs_cache.get("all")
    if cached is not None:
        return cached
    refs = await _collect_upload_references(db)
    upload_refs_cache["all"] = refs
    return refs


async def _referencing_posts(db: AsyncSession, url: str) -> list[tuple[int, str]]:
    """Posts whose content or cover_image embed ``url`` (targeted, bounded).

    The delete guards used to share the media-listing scan
    (``_collect_upload_references``) — a regex pass over EVERY post's stored
    markdown, run just to check one file (single delete) or a handful (batch).
    On a big content table each delete action paid the same O(total content)
    cost as the whole listing. A delete only cares about its own URL(s), so a
    targeted contains() probe streams just the matching rows instead of
    loading every body into Python. Every caller validates the URL against the
    exact upload shape (4-digit year / zero-padded month / uuid.ext), so it
    cannot contain LIKE wildcards and needs no escaping.
    """
    result = await db.execute(
        select(models.Post.id, models.Post.title).filter(
            or_(
                models.Post.content.contains(url),
                models.Post.cover_image.contains(url),
            )
        )
    )
    return [(post_id, title) for post_id, title in result.all()]


def _derivative_infos(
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
    dimensions. Only strict upload paths under ``STATIC_DIR/uploads`` are
    resolved; external URLs never appear and simply fall back to the original
    image in the renderer.
    """
    if not content:
        return {}
    metadata: dict[str, UploadImageMetadata] = {}
    for year, month, filename in _UPLOAD_URL_RE.findall(content):
        if not (_YEAR_RE.match(year) and _MONTH_RE.match(month) and _FILENAME_RE.match(filename)):
            continue
        url = f"/static/uploads/{year}/{month}/{filename}"
        if url in metadata:
            continue
        filepath = STATIC_DIR / "uploads" / year / month / filename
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
            derivatives=_derivative_infos(filepath, year, month, width, height),
        )
    return metadata


def _upload_file_info(
    full_path: Path,
    refs: dict[str, list[tuple[int, str]]],
    derivatives: list[DerivativeFile] | None = None,
    *,
    size: int | None = None,
    uploaded_at: datetime | None = None,
    metadata: models.MediaMetadata | None = None,
) -> UploadFileInfo:
    """Derive the media-library row for one stored upload.

    Filesystem metadata is best-effort: an unreadable/corrupt original still
    yields a row with null dimensions and its on-disk size, while a vanished
    file degrades to zero bytes rather than failing the whole listing. Stored
    alt text/caption defaults to empty when no metadata row exists.
    """
    year, month, filename = full_path.parent.parent.name, full_path.parent.name, full_path.name
    url = f"/static/uploads/{year}/{month}/{filename}"
    derivative_files = derivatives if derivatives is not None else list_derivative_files(full_path)
    # mtime is a UTC epoch; fromtimestamp without tz would render the server's
    # LOCAL wall clock (a UTC+8 host shows uploads 8h off from every other
    # timestamp in the same dashboard). Convert to naive UTC, matching the
    # app-wide naive-UTC wire contract deep-dive.
    if size is None or uploaded_at is None:
        try:
            stat = full_path.stat()
            if size is None:
                size = stat.st_size
            if uploaded_at is None:
                uploaded_at = datetime.fromtimestamp(stat.st_mtime, UTC).replace(tzinfo=None)
        except OSError:
            if size is None:
                size = 0
            if uploaded_at is None:
                uploaded_at = datetime.fromtimestamp(0, UTC).replace(tzinfo=None)
    width = height = None
    try:
        with Image.open(full_path) as image:
            width, height = image.size
    except OSError, ValueError:
        pass  # filesystem metadata only; dims are best-effort
    post_refs = [UploadPostRef(id=post_id, title=title) for post_id, title in refs.get(url, [])]
    derivative_infos = _derivative_infos(full_path, year, month, width, height, derivative_files)
    derivative_bytes = sum(derivative.size for derivative in derivative_files)
    return UploadFileInfo(
        url=url,
        year=int(year),
        month=int(month),
        filename=filename,
        size=size,
        total_size=size + derivative_bytes,
        width=width,
        height=height,
        available_widths=sorted({derivative.width for derivative in derivative_files}),
        available_formats=sorted({derivative.format for derivative in derivative_files}),
        derivatives=derivative_infos,
        uploaded_at=uploaded_at,
        referenced=bool(post_refs),
        referencing_posts=post_refs,
        alt_text=metadata.alt_text if metadata is not None else "",
        caption=metadata.caption if metadata is not None else "",
    )


@router.get("/files", response_model=UploadListResponse)
async def list_uploaded_files(
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
    q: Annotated[str | None, Query(max_length=200, description="Filename substring filter (case-insensitive)")] = None,
    page: PageInt = 1,
    page_size: Annotated[int, Query(ge=1, le=500)] = 100,
):
    """Admin media library: list stored uploads, newest first.

    Files live flat under static/uploads/YYYY/MM/ (see upload_image), so the
    listing is a bounded filesystem walk; reference status comes from one scan
    of the posts table rather than per-file queries. `q` narrows by filename
    substring (case-insensitive) so an author can locate a specific upload
    without scrolling a long library.
    """
    uploads_root = STATIC_DIR / "uploads"
    if not uploads_root.is_dir():
        return UploadListResponse(
            items=[],
            pagination=PaginationMeta(total=0, page=page, limit=page_size, total_pages=0),
            total_storage_bytes=0,
        )

    refs = await _get_upload_references(db)
    needle = q.lower() if q else None

    # One walk of static/uploads/YYYY/MM only: unrelated directories under
    # static/ (avatars) or malformed year/month entries are never scanned, and
    # hidden files/temp writes/derivatives are never listed as originals. The
    # library-wide storage total covers every original + its derivatives,
    # independent of the filename filter and pagination.
    files: list[tuple[datetime, Path, int, list[DerivativeFile]]] = []
    total_storage_bytes = 0
    for year_dir in uploads_root.iterdir():
        if not year_dir.is_dir() or not _YEAR_RE.match(year_dir.name):
            continue
        try:
            month_dirs = list(year_dir.iterdir())
        except OSError:
            continue
        for month_dir in month_dirs:
            if not month_dir.is_dir() or not _MONTH_RE.match(month_dir.name):
                continue
            by_stem = scan_derivatives(month_dir)
            try:
                entries = list(month_dir.iterdir())
            except OSError:
                continue
            for path in entries:
                if not path.is_file() or path.name.startswith(".") or is_derivative_filename(path.name):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                derivatives = by_stem.get(path.stem, [])
                total_storage_bytes += stat.st_size + sum(derivative.size for derivative in derivatives)
                if needle is not None and needle not in path.name.lower():
                    continue
                # Same naive-UTC interpretation as _upload_file_info (round
                # 276): the mtime epoch is UTC, not the server's local clock.
                uploaded_at = datetime.fromtimestamp(stat.st_mtime, UTC).replace(tzinfo=None)
                files.append((uploaded_at, path, stat.st_size, derivatives))
    # Deterministic tiebreak: two uploads created in the same second (a batch
    # insert, or filesystem mtime granularity) share st_mtime; with only mtime
    # as the sort key, offset pages could skip/duplicate a file at page
    # boundaries, and equal-mtime files would flip order between requests.
    files.sort(key=lambda entry: (entry[0], entry[1].name), reverse=True)

    total = len(files)
    total_pages = (total + page_size - 1) // page_size
    start = (page - 1) * page_size
    page_entries = files[start : start + page_size]
    page_urls = [
        f"/static/uploads/{path.parent.parent.name}/{path.parent.name}/{path.name}"
        for _uploaded_at, path, _size, _derivatives in page_entries
    ]
    metadata_by_url: dict[str, models.MediaMetadata] = {}
    if page_urls:
        result = await db.execute(select(models.MediaMetadata).where(models.MediaMetadata.url.in_(page_urls)))
        metadata_by_url = {row.url: row for row in result.scalars()}
    items = [
        _upload_file_info(
            path,
            refs,
            derivatives,
            size=size,
            uploaded_at=uploaded_at,
            metadata=metadata_by_url.get(f"/static/uploads/{path.parent.parent.name}/{path.parent.name}/{path.name}"),
        )
        for uploaded_at, path, size, derivatives in page_entries
    ]
    return UploadListResponse(
        items=items,
        pagination=PaginationMeta(total=total, page=page, limit=page_size, total_pages=total_pages),
        total_storage_bytes=total_storage_bytes,
    )


def _existing_original_upload(year: str, month: str, filename: str) -> str:
    """Validate an existing managed original path and return its canonical URL.

    Rejects malformed/derivative/non-original names (400) and missing files
    (404), so metadata can only be read/updated for existing originals.
    """
    if parse_media_original_path(year, month, filename) is None:
        raise HTTPException(status_code=400, detail="Invalid upload path")
    filepath = STATIC_DIR / "uploads" / year / month / filename
    if not filepath.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return f"/static/uploads/{year}/{month}/{filename}"


@router.get("/files/{year}/{month}/{filename}/metadata", response_model=MediaMetadata)
async def get_uploaded_file_metadata(
    year: str,
    month: str,
    filename: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
):
    """Read alt text and caption for one existing managed upload original."""
    url = _existing_original_upload(year, month, filename)
    row = (await db.execute(select(models.MediaMetadata).where(models.MediaMetadata.url == url))).scalars().first()
    if row is None:
        return MediaMetadata(url=url)
    return MediaMetadata(url=url, alt_text=row.alt_text, caption=row.caption)


@router.put("/files/{year}/{month}/{filename}/metadata", response_model=MediaMetadata)
@router.patch("/files/{year}/{month}/{filename}/metadata", response_model=MediaMetadata)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_uploaded_file_metadata(
    request: Request,  # noqa: ARG001
    year: str,
    month: str,
    filename: str,
    body: MediaMetadataUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    _current_user: Annotated[User, Depends(get_current_admin)],
):
    """Update alt text and/or caption for one existing managed upload original.

    Omitted fields keep their stored value; trimmed empty text clears a field.
    A row with both fields blank is removed so the table only holds metadata.
    """
    url = _existing_original_upload(year, month, filename)
    row = (await db.execute(select(models.MediaMetadata).where(models.MediaMetadata.url == url))).scalars().first()
    if not body.model_fields_set:
        if row is None:
            return MediaMetadata(url=url)
        return MediaMetadata(url=url, alt_text=row.alt_text, caption=row.caption)
    alt_text = row.alt_text if row is not None else ""
    caption = row.caption if row is not None else ""
    if "alt_text" in body.model_fields_set:
        alt_text = body.alt_text or ""
    if "caption" in body.model_fields_set:
        caption = body.caption or ""
    if not alt_text and not caption:
        if row is not None:
            await db.delete(row)
            await db.commit()
        return MediaMetadata(url=url, alt_text="", caption="")
    if row is None:
        db.add(models.MediaMetadata(url=url, alt_text=alt_text, caption=caption))
    else:
        row.alt_text = alt_text
        row.caption = caption
    await db.commit()
    return MediaMetadata(url=url, alt_text=alt_text, caption=caption)


@router.delete("/files/{year}/{month}/{filename}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_uploaded_file(
    request: Request,  # noqa: ARG001
    year: str,
    month: str,
    filename: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_admin)],
):
    """Delete one uploaded image.

    Refuses when any post still embeds the image (content or cover_image) with a
    409 listing the referencing posts — matching how category deletion is
    guarded. Path components are validated against the exact upload shape
    (4-digit year / zero-padded month / uuid.ext) so traversal is rejected at
    the boundary, before any filesystem access.
    """
    if not _YEAR_RE.match(year) or not _MONTH_RE.match(month) or not _FILENAME_RE.match(filename):
        raise HTTPException(status_code=400, detail="Invalid upload path")
    url = f"/static/uploads/{year}/{month}/{filename}"
    referencing = await _referencing_posts(db, url)
    if referencing:
        titles = ", ".join(title for _, title in referencing)
        raise HTTPException(
            status_code=409,
            detail=f"Cannot delete image: referenced by post(s): {titles}",
        )

    filepath = STATIC_DIR / "uploads" / year / month / filename
    if not filepath.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    # Delete the original, every responsive derivative stored beside it, and
    # the stored alt text/caption metadata for this URL.
    remove_derivatives(filepath)
    filepath.unlink()
    await db.execute(delete(models.MediaMetadata).where(models.MediaMetadata.url == url))
    await db.commit()
    # Prune now-empty month/year directories so the listing stays tidy.
    for dir_ in (filepath.parent, filepath.parent.parent):
        with suppress(OSError):
            dir_.rmdir()
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_MEDIA_DELETE,
        url,
        {"year": year, "month": month, "filename": filename},
    )


def _parse_upload_url(url: str) -> tuple[str, str, str] | None:
    """Split a /static/uploads/Y/M/F url into (year, month, filename) exactly.

    The same strict shape as the single-delete route (4-digit year /
    zero-padded month / uuid.ext) so a batch can never touch the filesystem
    with a malformed or traversing path — anything else parses to None.
    """
    prefix = "/static/uploads/"
    if not url.startswith(prefix):
        return None
    rest = url[len(prefix) :]
    if rest.count("/") != 2:
        return None
    year, month, filename = rest.split("/")
    if not (_YEAR_RE.match(year) and _MONTH_RE.match(month) and _FILENAME_RE.match(filename)):
        return None
    return year, month, filename


@router.post("/files/batch-delete", response_model=dict[str, int])
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_uploaded_files_batch(
    request: Request,  # noqa: ARG001
    body: UploadBatchDeleteRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_admin)],
):
    """Delete many uploaded images in one action (media bulk delete).

    The admin media library keeps hundreds of files with no way to clean up
    except one-by-one; this mirrors the comment batch-delete pattern:
    a capped request that validates every URL against the exact upload shape,
    then refuses the WHOLE batch with a 409 listing the referencing posts if
    ANY image is still embedded (fail-closed — same guard as the single delete,
    so bulk is never a way around the reference check). Missing files are
    skipped (idempotent) rather than failing the rest of the batch.
    """
    if not body.urls:
        return {"deleted": 0}

    parsed: list[tuple[str, str, str]] = []
    invalid: list[str] = []
    for url in body.urls:
        parts = _parse_upload_url(url)
        if parts is None:
            invalid.append(url)
        else:
            parsed.append(parts)
    if invalid:
        raise HTTPException(status_code=400, detail=f"Invalid upload path(s): {', '.join(invalid)}")

    # Per-URL targeted probes (batch capped at 50) instead of the full
    # _collect_upload_references scan for every batch action — a delete of N
    # unreferenced files used to pay the whole-content pass each time.
    referenced: dict[str, list[tuple[int, str]]] = {}
    for year, month, filename in parsed:
        url = f"/static/uploads/{year}/{month}/{filename}"
        posts = await _referencing_posts(db, url)
        if posts:
            referenced[url] = posts
    if referenced:
        block = "; ".join(f"{u} ({', '.join(t for _, t in posts)})" for u, posts in referenced.items())
        raise HTTPException(status_code=409, detail=f"Cannot delete images referenced by post(s): {block}")

    deleted = 0
    deleted_urls: list[str] = []
    for year, month, filename in parsed:
        filepath = STATIC_DIR / "uploads" / year / month / filename
        if not filepath.is_file():
            continue  # already gone — keep the batch idempotent
        remove_derivatives(filepath)
        filepath.unlink()
        for dir_ in (filepath.parent, filepath.parent.parent):
            with suppress(OSError):
                dir_.rmdir()
        deleted += 1
        deleted_urls.append(f"/static/uploads/{year}/{month}/{filename}")
    # A successful batch clears metadata for every requested valid URL — both
    # deleted originals and any already-missing file whose row is stale.
    urls = [f"/static/uploads/{year}/{month}/{filename}" for year, month, filename in parsed]
    await db.execute(delete(models.MediaMetadata).where(models.MediaMetadata.url.in_(urls)))
    if deleted:
        await audit_service.record_audit_event(
            db,
            current_user,
            audit_service.ACTION_MEDIA_BATCH_DELETE,
            ", ".join(deleted_urls),
            {"deleted": deleted, "urls": deleted_urls},
            commit=False,
        )
    await db.commit()
    return {"deleted": deleted}


async def _referenced_upload_urls(db: AsyncSession) -> set[str]:
    """Every upload URL referenced by post content/cover or page content.

    Cleanup uses the same reference sources as the content-health audit so a
    page-embedded image is never swept up as unreferenced.
    """
    referenced: set[str] = set()
    post_rows = (await db.execute(select(models.Post.content, models.Post.cover_image))).all()
    for content, cover_image in post_rows:
        joined = " ".join(text for text in (content, cover_image) if text)
        for year, month, filename in _UPLOAD_URL_RE.findall(joined):
            referenced.add(f"/static/uploads/{year}/{month}/{filename}")
    page_rows = (await db.execute(select(models.Page.content))).all()
    for (content,) in page_rows:
        if not content:
            continue
        for year, month, filename in _UPLOAD_URL_RE.findall(content):
            referenced.add(f"/static/uploads/{year}/{month}/{filename}")
    return referenced


@router.post("/files/cleanup-unreferenced", response_model=UploadCleanupResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def cleanup_unreferenced_uploads(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_admin)],
):
    """Delete every managed upload not referenced by any post or page.

    Only canonical originals under ``static/uploads/YYYY/MM/`` are considered;
    their responsive derivatives are removed with them. Files referenced by
    post content, post cover images, or page content are always kept.
    """
    referenced = await _referenced_upload_urls(db)
    uploads_root = STATIC_DIR / "uploads"
    deleted_urls: list[str] = []
    if uploads_root.is_dir():
        for year_dir in sorted(uploads_root.iterdir(), key=lambda path: path.name):
            if year_dir.is_symlink() or not year_dir.is_dir() or not _YEAR_RE.match(year_dir.name):
                continue
            for month_dir in sorted(year_dir.iterdir(), key=lambda path: path.name):
                if month_dir.is_symlink() or not month_dir.is_dir() or not _MONTH_RE.match(month_dir.name):
                    continue
                for filepath in sorted(month_dir.iterdir(), key=lambda path: path.name):
                    if filepath.is_symlink() or not filepath.is_file() or not _FILENAME_RE.match(filepath.name):
                        continue
                    url = f"/static/uploads/{year_dir.name}/{month_dir.name}/{filepath.name}"
                    if url in referenced:
                        continue
                    remove_derivatives(filepath)
                    filepath.unlink()
                    for dir_ in (filepath.parent, filepath.parent.parent):
                        with suppress(OSError):
                            dir_.rmdir()
                    deleted_urls.append(url)
    summary = ", ".join(deleted_urls[:5])
    if len(deleted_urls) > 5:
        summary += f" (+{len(deleted_urls) - 5} more)"
    if deleted_urls:
        await db.execute(delete(models.MediaMetadata).where(models.MediaMetadata.url.in_(deleted_urls)))
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_MEDIA_CLEANUP,
        summary or "no unreferenced media files",
        {"deleted": len(deleted_urls), "urls": deleted_urls},
        commit=False,
    )
    await db.commit()
    return UploadCleanupResponse(deleted=len(deleted_urls))
