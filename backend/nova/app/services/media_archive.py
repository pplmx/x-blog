"""Portable media archive export and restore (issue #140).

A media archive is a deterministic, self-describing ZIP containing every
managed upload file (originals plus responsive derivatives) under
``static/uploads/YYYY/MM/``. The archive never contains database rows,
credentials, avatars, or any other static asset:

    manifest.json
    uploads/YYYY/MM/<uuid>.<ext>
    uploads/YYYY/MM/<uuid>-w<width>.<webp|avif>

``manifest.json`` is ``{"format": "x-blog-media-archive", "version": 1,
"exported_at": ..., "files": [{"path", "size", "sha256"}, ...]}``.

Restore treats the archive as untrusted input. It validates the manifest and
every member path/type/size/checksum in temporary staging before touching the
upload tree, rejects absolute/traversal/symlink/unexpected files, skips files
already present with identical bytes, and aborts the whole restore with a 409
conflict if any existing file differs (no partial writes). Missing responsive
derivatives remain eligible for the existing ``just media-backfill`` command.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

MEDIA_ARCHIVE_FORMAT = "x-blog-media-archive"
MEDIA_ARCHIVE_VERSION = 1
MANIFEST_NAME = "manifest.json"

# Bounded acceptance guards: reject absurd archives/counts before extraction or
# any target filesystem write. The route raises its own HTTP body cap above the
# app-wide 6 MiB attachment/import cap, while the archive-size check below owns
# the real media-archive limit (and is monkeypatchable in tests).
MAX_MEDIA_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_MEDIA_ARCHIVE_FILES = 20_000
MAX_MEDIA_ARCHIVE_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
CHUNK_SIZE = 64 * 1024

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_ORIGINAL_FILENAME_RE = re.compile(rf"^{_UUID}\.(?:jpg|jpeg|png|gif|webp)$")
_DERIVATIVE_FILENAME_RE = re.compile(rf"^{_UUID}-w[1-9]\d*\.(?:webp|avif)$")
_ARCHIVE_PATH_RE = re.compile(r"^uploads/(?P<year>20\d{2})/(?P<month>0[1-9]|1[0-2])/(?P<filename>[^/]+)$")


def _is_valid_filename(filename: str) -> bool:
    return bool(_ORIGINAL_FILENAME_RE.match(filename) or _DERIVATIVE_FILENAME_RE.match(filename))


def is_valid_archive_path(path: str) -> bool:
    """Whether ``path`` is an exact managed upload path (relative archive root).

    The persisted/filesystem path is ``uploads/YYYY/MM/<name>``, with the
    filename constrained to the original ``<uuid>.<ext>`` contract or a
    responsive derivative ``<uuid>-w<width>.<webp|avif>``. This rejects
    absolute paths, ``..`` segments, backslashes, NULs, nested subdirectories,
    hidden/temp files, and unrelated static assets.
    """
    if not isinstance(path, str) or len(path) > 512 or "\x00" in path:
        return False
    match = _ARCHIVE_PATH_RE.match(path)
    if match is None:
        return False
    return _is_valid_filename(match["filename"])


class MediaArchiveValidationError(ValueError):
    """The uploaded archive failed structural/manifest/checksum validation."""


class MediaArchiveConflictError(Exception):
    """One or more existing upload files differ from the archive."""

    def __init__(self, paths: list[str]):
        self.paths = paths
        shown = ", ".join(paths[:10])
        if len(paths) > 10:
            shown += f" (+{len(paths) - 10} more)"
        super().__init__(f"Media archive conflicts with existing file(s): {shown}")


@dataclass(frozen=True)
class MediaArchiveRestoreResult:
    restored: int
    skipped: int
    total: int

    def as_dict(self) -> dict[str, int]:
        return {"restored": self.restored, "skipped": self.skipped, "total": self.total}


class _ManifestFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    path: str
    size: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class _Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    format: str
    version: int
    exported_at: str | None = None
    files: list[_ManifestFile] = Field(default_factory=list)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def iter_managed_uploads(static_dir: Path) -> list[tuple[str, Path]]:
    """Return sorted ``(archive_path, filesystem_path)`` for managed upload files.

    Walks only ``static/uploads/YYYY/MM`` and accepts exactly the original and
    responsive-derivative filename contracts. Symlinks, hidden temp files, and
    unrelated static data (avatars, arbitrary files) are deliberately excluded.
    """
    uploads_root = static_dir / "uploads"
    if uploads_root.is_symlink() or not uploads_root.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for year_dir in sorted(uploads_root.iterdir(), key=lambda p: p.name):
        if year_dir.is_symlink() or not year_dir.is_dir() or not re.fullmatch(r"20\d{2}", year_dir.name):
            continue
        for month_dir in sorted(year_dir.iterdir(), key=lambda p: p.name):
            if month_dir.is_symlink() or not month_dir.is_dir() or not re.fullmatch(r"0[1-9]|1[0-2]", month_dir.name):
                continue
            for path in sorted(month_dir.iterdir(), key=lambda p: p.name):
                if path.is_symlink() or not path.is_file() or not _is_valid_filename(path.name):
                    continue
                archive_path = f"uploads/{year_dir.name}/{month_dir.name}/{path.name}"
                if is_valid_archive_path(archive_path):
                    found.append((archive_path, path))
    found.sort(key=lambda pair: pair[0])
    return found


def _manifest_bytes(entries: list[dict[str, object]], *, exported_at: datetime | None = None) -> bytes:
    timestamp = (exported_at or datetime.now(UTC).replace(tzinfo=None)).isoformat()
    payload = {
        "format": MEDIA_ARCHIVE_FORMAT,
        "version": MEDIA_ARCHIVE_VERSION,
        "exported_at": timestamp,
        "files": entries,
    }
    return (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def write_media_archive(static_dir: Path, destination: Path) -> int:
    """Write a versioned media archive for ``static_dir/uploads`` to ``destination``.

    Returns the number of upload files included (originals + derivatives). The
    manifest carries each path, exact byte size, and SHA-256 checksum; members
    are stored (not re-encoded) so restored bytes match originals exactly.
    """
    managed = iter_managed_uploads(static_dir)
    manifest_entries: list[dict[str, object]] = []
    for archive_path, path in managed:
        manifest_entries.append(
            {
                "path": archive_path,
                "size": path.stat().st_size,
                "sha256": _sha256_file(path),
            }
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", allowZip64=True) as archive:
        manifest_info = zipfile.ZipInfo(MANIFEST_NAME)
        manifest_info.compress_type = zipfile.ZIP_DEFLATED
        manifest_info.external_attr = (stat.S_IFREG | 0o600) << 16
        archive.writestr(manifest_info, _manifest_bytes(manifest_entries))
        for archive_path, path in managed:
            info = zipfile.ZipInfo(archive_path)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            with path.open("rb") as source, archive.open(info, "w", force_zip64=False) as target:
                shutil.copyfileobj(source, target, CHUNK_SIZE)
    return len(managed)


def _reject_zip_member(info: zipfile.ZipInfo) -> None:
    """Reject symlinks, directories, special files, and oversized/encrypted members."""
    name = info.filename
    if info.flag_bits & 0x1:
        raise MediaArchiveValidationError(f"Encrypted archive entry is not allowed: {name}")
    mode = stat.S_IFMT(info.external_attr >> 16)
    if mode == stat.S_IFLNK:
        raise MediaArchiveValidationError(f"Symlink archive entry is not allowed: {name}")
    if info.is_dir() or name.endswith("/"):
        raise MediaArchiveValidationError(f"Directory archive entry is not allowed: {name}")
    if mode not in (0, stat.S_IFREG):
        raise MediaArchiveValidationError(f"Non-regular archive entry is not allowed: {name}")
    if name != MANIFEST_NAME and not is_valid_archive_path(name):
        raise MediaArchiveValidationError(f"Invalid or unexpected archive path: {name}")


def _read_limited(member: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    if info.file_size > limit:
        raise MediaArchiveValidationError(f"Archive entry is too large: {info.filename}")
    try:
        with member.open(info) as source:
            data = source.read(limit + 1)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, OSError) as exc:
        raise MediaArchiveValidationError(f"Corrupt or unreadable archive entry: {info.filename}") from exc
    if len(data) > limit:
        raise MediaArchiveValidationError(f"Archive entry is too large: {info.filename}")
    return data


def _parse_manifest(raw: bytes) -> _Manifest:
    try:
        decoded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MediaArchiveValidationError("manifest.json is not valid UTF-8 JSON") from exc
    if not isinstance(decoded, dict):
        raise MediaArchiveValidationError("manifest.json must be a JSON object")
    if decoded.get("format") != MEDIA_ARCHIVE_FORMAT:
        raise MediaArchiveValidationError(f"Unsupported media archive format: {decoded.get('format')!r}")
    if decoded.get("version") != MEDIA_ARCHIVE_VERSION:
        raise MediaArchiveValidationError(
            f"Unsupported media archive version: {decoded.get('version')!r} (expected {MEDIA_ARCHIVE_VERSION})"
        )
    try:
        manifest = _Manifest.model_validate(decoded)
    except ValidationError as exc:
        message = exc.errors()[0].get("msg", "invalid manifest")
        raise MediaArchiveValidationError(f"Invalid media archive manifest: {message}") from exc
    if len(manifest.files) > MAX_MEDIA_ARCHIVE_FILES:
        raise MediaArchiveValidationError(
            f"Too many files in media archive (max {MAX_MEDIA_ARCHIVE_FILES})",
        )
    total_size = sum(entry.size for entry in manifest.files)
    if total_size > MAX_MEDIA_ARCHIVE_UNCOMPRESSED_BYTES:
        raise MediaArchiveValidationError(
            f"Media archive expands to too many bytes (max {MAX_MEDIA_ARCHIVE_UNCOMPRESSED_BYTES})",
        )
    seen: set[str] = set()
    for entry in manifest.files:
        if not is_valid_archive_path(entry.path):
            raise MediaArchiveValidationError(f"Invalid manifest path: {entry.path!r}")
        if entry.path in seen:
            raise MediaArchiveValidationError(f"Duplicate manifest path: {entry.path}")
        seen.add(entry.path)
    return manifest


def _validate_structure(
    archive: zipfile.ZipFile,
    infos: list[zipfile.ZipInfo],
) -> tuple[zipfile.ZipInfo, dict[str, zipfile.ZipInfo], _Manifest]:
    if len(infos) > MAX_MEDIA_ARCHIVE_FILES + 1:
        raise MediaArchiveValidationError(
            f"Too many entries in media archive (max {MAX_MEDIA_ARCHIVE_FILES} files plus manifest)",
        )
    by_name: dict[str, zipfile.ZipInfo] = {}
    for info in infos:
        _reject_zip_member(info)
        if info.filename in by_name:
            raise MediaArchiveValidationError(f"Duplicate archive entry: {info.filename}")
        by_name[info.filename] = info
    manifest_info = by_name.get(MANIFEST_NAME)
    if manifest_info is None:
        raise MediaArchiveValidationError("Media archive is missing manifest.json")
    manifest = _parse_manifest(_read_limited(archive, manifest_info, MAX_MANIFEST_BYTES))
    file_infos = {name: info for name, info in by_name.items() if name != MANIFEST_NAME}
    manifest_paths = {entry.path for entry in manifest.files}
    unexpected = sorted(set(file_infos) - manifest_paths)
    if unexpected:
        raise MediaArchiveValidationError(f"Unexpected file in media archive: {unexpected[0]}")
    missing = sorted(manifest_paths - set(file_infos))
    if missing:
        raise MediaArchiveValidationError(f"Manifest lists missing archive file: {missing[0]}")
    for entry in manifest.files:
        info = file_infos[entry.path]
        if info.file_size != entry.size:
            raise MediaArchiveValidationError(
                f"Size mismatch for {entry.path}: manifest {entry.size}, archive {info.file_size}",
            )
    return manifest_info, file_infos, manifest


def _has_symlink_parent(root: Path, relative: Path) -> bool:
    current = root
    for part in relative.parts[:-1]:
        current = current / part
        if current.is_symlink():
            return True
    return False


def _prune_empty_parents(path: Path, root: Path) -> None:
    current = path.parent
    while current != root and root in current.parents:
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def restore_media_archive(archive_bytes: bytes, static_dir: Path) -> MediaArchiveRestoreResult:
    """Validate, stage, and commit a media archive into ``static_dir/uploads``.

    All structural, manifest, path, type, size, and checksum checks complete
    before any file is written to the real upload tree. Identical existing
    files are skipped; differing existing files abort the restore with
    ``MediaArchiveConflictError`` and no writes. Staging always lives in a
    temporary directory that is removed on both success and failure.
    """
    if len(archive_bytes) > MAX_MEDIA_ARCHIVE_BYTES:
        raise MediaArchiveValidationError(
            f"Media archive is too large (max {MAX_MEDIA_ARCHIVE_BYTES} bytes)",
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(archive_bytes))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as exc:
        raise MediaArchiveValidationError("Not a valid ZIP media archive") from exc
    with archive:
        infos = archive.infolist()
        _, file_infos, manifest = _validate_structure(archive, infos)
        uploads_root = static_dir / "uploads"
        if uploads_root.is_symlink():
            raise MediaArchiveValidationError("Uploads destination is a symlink")
        by_path = {entry.path: entry for entry in manifest.files}
        to_write: list[tuple[str, Path]] = []
        skipped = 0
        conflicts: list[str] = []
        with tempfile.TemporaryDirectory(prefix="x-blog-media-restore-") as stage_name:
            stage_root = Path(stage_name)
            staged_by_path: dict[str, Path] = {}
            for archive_path in sorted(by_path):
                entry = by_path[archive_path]
                staged = stage_root / archive_path.removeprefix("uploads/")
                staged.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                written = 0
                try:
                    with archive.open(file_infos[archive_path]) as source, staged.open("wb") as target:
                        while chunk := source.read(CHUNK_SIZE):
                            written += len(chunk)
                            if written > entry.size:
                                raise MediaArchiveValidationError(
                                    f"Archive entry exceeds manifest size: {archive_path}"
                                )
                            digest.update(chunk)
                            target.write(chunk)
                except MediaArchiveValidationError:
                    raise
                except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, OSError) as exc:
                    raise MediaArchiveValidationError(f"Corrupt or unreadable archive entry: {archive_path}") from exc
                if written != entry.size:
                    raise MediaArchiveValidationError(
                        f"Size mismatch for {archive_path}: manifest {entry.size}, archive {written}",
                    )
                if digest.hexdigest() != entry.sha256:
                    raise MediaArchiveValidationError(f"Checksum mismatch for {archive_path}")
                staged_by_path[archive_path] = staged

            # Compare every staged file against the destination BEFORE writing
            # anything to the real upload tree.
            for archive_path in sorted(staged_by_path):
                entry = by_path[archive_path]
                relative = Path(archive_path.removeprefix("uploads/"))
                target = uploads_root / relative
                if _has_symlink_parent(uploads_root, relative) or target.is_symlink():
                    conflicts.append(archive_path)
                    continue
                if target.exists():
                    if not target.is_file():
                        conflicts.append(archive_path)
                        continue
                    if target.stat().st_size != entry.size or _sha256_file(target) != entry.sha256:
                        conflicts.append(archive_path)
                    else:
                        skipped += 1
                    continue
                to_write.append((archive_path, staged_by_path[archive_path]))

            if conflicts:
                raise MediaArchiveConflictError(conflicts)

            created: list[Path] = []
            pending_tmp: set[Path] = set()
            try:
                for archive_path, staged in to_write:
                    relative = Path(archive_path.removeprefix("uploads/"))
                    target = uploads_root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
                    pending_tmp.add(tmp)
                    shutil.copyfile(staged, tmp)
                    os.link(tmp, target)
                    created.append(target)
                    tmp.unlink()
                    pending_tmp.discard(tmp)
            except FileExistsError as exc:
                for tmp in pending_tmp:
                    tmp.unlink(missing_ok=True)
                for target in reversed(created):
                    target.unlink(missing_ok=True)
                    _prune_empty_parents(target, uploads_root)
                raise MediaArchiveConflictError([archive_path]) from exc
            except BaseException:
                for tmp in pending_tmp:
                    tmp.unlink(missing_ok=True)
                for target in reversed(created):
                    target.unlink(missing_ok=True)
                    _prune_empty_parents(target, uploads_root)
                raise
        return MediaArchiveRestoreResult(restored=len(to_write), skipped=skipped, total=len(manifest.files))


__all__ = [
    "MAX_MEDIA_ARCHIVE_BYTES",
    "MAX_MEDIA_ARCHIVE_FILES",
    "MAX_MEDIA_ARCHIVE_UNCOMPRESSED_BYTES",
    "MEDIA_ARCHIVE_FORMAT",
    "MEDIA_ARCHIVE_VERSION",
    "MediaArchiveConflictError",
    "MediaArchiveRestoreResult",
    "MediaArchiveValidationError",
    "is_valid_archive_path",
    "iter_managed_uploads",
    "restore_media_archive",
    "write_media_archive",
]
