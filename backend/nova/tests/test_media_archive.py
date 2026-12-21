"""Portable media archive export/restore tests (issue #140).

Uses the shared temp upload root (``isolated_upload_dir``) so every test runs
against its own storage. Covers auth tiers, archive export contents/manifest,
restore validation (manifest/version, traversal/absolute paths, symlinks,
unexpected entries, checksums, size/count caps), staging cleanup, 409 conflict
no-partial-writes, idempotent re-restore, upload-reference cache invalidation,
media-library visibility, and backfill of missing derivatives.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import stat
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app.infra import cache
from app.media.image_derivatives import backfill_image_derivatives
from app.routers import upload as upload_module
from app.services import media_archive

pytestmark = pytest.mark.usefixtures("isolated_upload_dir")

UUID_A = "11111111-2222-4333-8444-555555555555"
UUID_B = "22222222-3333-4444-8555-666666666666"
ORIGINAL = f"uploads/2026/12/{UUID_A}.png"
DERIVATIVE = f"uploads/2026/12/{UUID_A}-w480.webp"
SECOND = f"uploads/2026/12/{UUID_B}.jpg"

MISSING = object()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest_for(data_files: dict[str, bytes], **overrides: object) -> dict[str, object]:
    manifest: dict[str, object] = {
        "format": media_archive.MEDIA_ARCHIVE_FORMAT,
        "version": media_archive.MEDIA_ARCHIVE_VERSION,
        "exported_at": "2026-12-16T05:00:00",
        "files": [
            {"path": path, "size": len(data), "sha256": _sha256(data)} for path, data in sorted(data_files.items())
        ],
    }
    manifest.update(overrides)
    return manifest


def _write_member(zf: zipfile.ZipFile, name: str, data: bytes, mode: int = stat.S_IFREG | 0o600) -> None:
    info = zipfile.ZipInfo(name)
    info.external_attr = mode << 16
    zf.writestr(info, data)


def _archive(
    files: dict[str, bytes] | None = None,
    *,
    manifest: object = MISSING,
    extra_files: dict[str, bytes] | None = None,
    symlinks: dict[str, bytes] | None = None,
    duplicate: tuple[str, bytes] | None = None,
) -> bytes:
    files = files or {}
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        manifest_value = _manifest_for(files) if manifest is MISSING else manifest
        if manifest_value != "__missing__":
            raw_manifest = (
                manifest_value if isinstance(manifest_value, bytes) else json.dumps(manifest_value).encode("utf-8")
            )
            _write_member(zf, "manifest.json", raw_manifest)
        for path, data in sorted(files.items()):
            _write_member(zf, path, data)
        if duplicate is not None:
            _write_member(zf, duplicate[0], duplicate[1])
        for path, data in sorted((extra_files or {}).items()):
            _write_member(zf, path, data)
        for path, data in sorted((symlinks or {}).items()):
            _write_member(zf, path, data, mode=stat.S_IFLNK | 0o777)
    return buf.getvalue()


async def _post_archive(client, headers: dict[str, str], data: bytes, filename: str = "media.zip"):
    return await client.post(
        "/api/admin/backup/media/restore",
        headers=headers,
        files={"file": (filename, data, "application/zip")},
    )


def _uploads_root() -> Path:
    return Path(upload_module.STATIC_DIR) / "uploads"


def _seed(relative_path: str, data: bytes) -> Path:
    path = _uploads_root() / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _sized_png(width: int = 600, height: int = 300) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), (40, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


class TestMediaArchiveAuth:
    async def test_anonymous_and_reader_rejected(self, client):
        from app.auth import create_reader_token

        reader_headers = {"Authorization": f"Bearer {create_reader_token({'sub': 1})}"}
        archive = _archive({ORIGINAL: b"orig"})
        for headers in ({}, reader_headers):
            assert (await client.get("/api/admin/backup/media", headers=headers)).status_code == 401
            response = await _post_archive(client, headers, archive)
            assert response.status_code == 401

    async def test_editor_rejected_from_both_endpoints(self, client, editor_headers):
        archive = _archive({ORIGINAL: b"orig"})
        assert (await client.get("/api/admin/backup/media", headers=editor_headers)).status_code == 403
        response = await _post_archive(client, editor_headers, archive)
        assert response.status_code == 403
        if _uploads_root().exists():
            assert not list(_uploads_root().glob("*"))


class TestMediaArchiveExport:
    async def test_download_includes_manifest_originals_and_derivatives(self, client, auth_headers, tmp_path):
        static_dir = Path(upload_module.STATIC_DIR)
        original_bytes = b"original-image-bytes"
        derivative_bytes = b"derivative-webp-bytes"
        _seed(ORIGINAL.removeprefix("uploads/"), original_bytes)
        _seed(DERIVATIVE.removeprefix("uploads/"), derivative_bytes)
        # Unrelated static data and non-managed files inside uploads are excluded.
        (static_dir / "avatars").mkdir(parents=True, exist_ok=True)
        (static_dir / "avatars" / "avatar.png").write_bytes(b"avatar")
        _seed("2026/12/unrelated.txt", b"not media")
        _seed("2026/12/.hidden.png", b"temp")
        outside = tmp_path / "outside.txt"
        outside.write_bytes(b"outside")
        (_uploads_root() / "2026" / "12" / f"{UUID_B}.jpg").symlink_to(outside)

        response = await client.get("/api/admin/backup/media", headers=auth_headers)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/zip"
        assert "attachment" in response.headers["content-disposition"]
        assert "x-blog-media-" in response.headers["content-disposition"]

        with zipfile.ZipFile(BytesIO(response.content)) as zf:
            assert set(zf.namelist()) == {"manifest.json", ORIGINAL, DERIVATIVE}
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["format"] == media_archive.MEDIA_ARCHIVE_FORMAT
            assert manifest["version"] == media_archive.MEDIA_ARCHIVE_VERSION
            entries = {entry["path"]: entry for entry in manifest["files"]}
            assert set(entries) == {ORIGINAL, DERIVATIVE}
            for path, expected in ((ORIGINAL, original_bytes), (DERIVATIVE, derivative_bytes)):
                assert zf.read(path) == expected
                assert entries[path]["size"] == len(expected)
                assert entries[path]["sha256"] == _sha256(expected)
            # No unrelated data leaks into the archive bytes.
            raw = response.content
            for forbidden in (b"avatar", b"unrelated.txt", b"outside.txt"):
                assert forbidden not in raw

    async def test_empty_upload_tree_still_yields_valid_archive(self, client, auth_headers):
        response = await client.get("/api/admin/backup/media", headers=auth_headers)
        assert response.status_code == 200
        with zipfile.ZipFile(BytesIO(response.content)) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["format"] == media_archive.MEDIA_ARCHIVE_FORMAT
            assert manifest["version"] == 1
            assert manifest["files"] == []
            assert zf.namelist() == ["manifest.json"]


class TestMediaArchiveRestoreRoundTrip:
    async def test_round_trip_idempotent_cache_invalidation_and_library_visibility(
        self,
        client,
        auth_headers,
        monkeypatch,
        tmp_path,
    ):
        upload_response = await client.post(
            "/api/upload",
            files={"file": ("large.png", _sized_png(1200, 600), "image/png")},
            headers=auth_headers,
        )
        assert upload_response.status_code == 200, upload_response.text
        uploaded = upload_response.json()
        original_url = uploaded["url"]
        derivative_urls = {item["url"] for item in uploaded["derivatives"]}
        assert derivative_urls

        archive_response = await client.get("/api/admin/backup/media", headers=auth_headers)
        assert archive_response.status_code == 200
        archive_bytes = archive_response.content

        stored = [path for path in _uploads_root().rglob("*") if path.is_file()]
        assert len(stored) == 1 + len(derivative_urls)
        shutil.rmtree(_uploads_root())

        # Warm the reference cache so the restore's invalidation is observable.
        cache.upload_refs_cache["all"] = {"stale": []}

        staging_root = tmp_path / "staging"
        staging_root.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(staging_root))

        response = await _post_archive(client, auth_headers, archive_bytes)
        assert response.status_code == 200, response.text
        expected_total = 1 + len(derivative_urls)
        assert response.json() == {"restored": expected_total, "skipped": 0, "total": expected_total}
        assert "all" not in cache.upload_refs_cache
        # Temporary staging is always removed.
        assert list(staging_root.iterdir()) == []

        # Restored bytes match the archive and the media library derives the
        # same original + derivative URLs (served through /static/uploads).
        listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
        item = next(entry for entry in listing["items"] if entry["url"] == original_url)
        assert {derivative["url"] for derivative in item["derivatives"]} == derivative_urls
        for url in [original_url, *derivative_urls]:
            relative = url.removeprefix("/static/uploads/")
            assert (_uploads_root() / relative).is_file()
            assert (Path(upload_module.STATIC_DIR) / "uploads" / relative).read_bytes()

        second = await _post_archive(client, auth_headers, archive_bytes)
        assert second.status_code == 200, second.text
        assert second.json() == {"restored": 0, "skipped": expected_total, "total": expected_total}
        assert list(staging_root.iterdir()) == []

    async def test_identical_existing_skipped_and_missing_written(self, client, auth_headers):
        _seed(ORIGINAL.removeprefix("uploads/"), b"same")
        archive = _archive({ORIGINAL: b"same", SECOND: b"new"})
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 200, response.text
        assert response.json() == {"restored": 1, "skipped": 1, "total": 2}
        assert (_uploads_root() / ORIGINAL.removeprefix("uploads/")).read_bytes() == b"same"
        assert (_uploads_root() / SECOND.removeprefix("uploads/")).read_bytes() == b"new"

    async def test_missing_derivatives_can_be_backfilled_after_restore(self, client, auth_headers):
        original_data = _sized_png(600, 300)
        archive = _archive({ORIGINAL: original_data})
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 200, response.text
        assert response.json() == {"restored": 1, "skipped": 0, "total": 1}

        listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
        item = next(entry for entry in listing["items"] if entry["url"] == f"/static/uploads/2026/12/{UUID_A}.png")
        assert item["derivatives"] == []

        report = backfill_image_derivatives(_uploads_root())
        assert report.created > 0
        listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
        item = next(entry for entry in listing["items"] if entry["url"] == f"/static/uploads/2026/12/{UUID_A}.png")
        assert item["derivatives"]
        assert (_uploads_root() / ORIGINAL.removeprefix("uploads/")).read_bytes() == original_data


class TestMediaArchiveConflict:
    async def test_conflicting_existing_file_aborts_whole_restore_with_no_partial_writes(
        self,
        client,
        auth_headers,
    ):
        _seed(ORIGINAL.removeprefix("uploads/"), b"old")
        archive = _archive({ORIGINAL: b"new", SECOND: b"new-file"})
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 409, response.text
        detail = response.json()["error"]["message"]
        assert ORIGINAL in detail
        assert (_uploads_root() / ORIGINAL.removeprefix("uploads/")).read_bytes() == b"old"
        assert not (_uploads_root() / SECOND.removeprefix("uploads/")).exists()
        assert list(_uploads_root().rglob("*.tmp")) == []

        # Removing the conflict lets the same archive restore cleanly.
        (_uploads_root() / ORIGINAL.removeprefix("uploads/")).unlink()
        retry = await _post_archive(client, auth_headers, archive)
        assert retry.status_code == 200, retry.text
        assert retry.json() == {"restored": 2, "skipped": 0, "total": 2}

    async def test_destination_symlink_conflict_is_not_followed(self, client, auth_headers, tmp_path):
        outside = tmp_path / "outside.jpg"
        outside.write_bytes(b"outside")
        target = _uploads_root() / ORIGINAL.removeprefix("uploads/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(outside)
        archive = _archive({ORIGINAL: b"payload"})
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 409, response.text
        assert outside.read_bytes() == b"outside"
        assert target.is_symlink()


class TestMediaArchiveValidation:
    @pytest.mark.parametrize(
        "archive",
        [
            pytest.param(b"not a zip", id="not-zip"),
            pytest.param(_archive({}, manifest="__missing__"), id="missing-manifest"),
            pytest.param(_archive({}, manifest=b"{not json"), id="malformed-manifest"),
            pytest.param(_archive({}, manifest=_manifest_for({}, format="other")), id="bad-format"),
            pytest.param(_archive({}, manifest=_manifest_for({}, version=2)), id="bad-version"),
            pytest.param(_archive({}, manifest=[]), id="manifest-not-object"),
            pytest.param(_archive({}, manifest=_manifest_for({}, files="nope")), id="files-not-list"),
        ],
    )
    async def test_rejects_invalid_zip_or_manifest(self, client, auth_headers, archive):
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 422, response.text
        assert not _uploads_root().exists() or not any(_uploads_root().rglob("*"))

    @pytest.mark.parametrize(
        "bad_path",
        [
            "/etc/passwd.png",
            "uploads/../outside.png",
            "uploads/2026/12/../../../etc/passwd.png",
            "uploads\\2026\\12\\11111111-2222-4333-8444-555555555555.png",
            "uploads/2026/12/nested/11111111-2222-4333-8444-555555555555.png",
            "uploads/2026/12/not-a-uuid.png",
            "uploads/2026/12/11111111-2222-4333-8444-555555555555.exe",
            "/static/avatars/x.png",
        ],
    )
    async def test_rejects_absolute_and_traversal_paths(self, client, auth_headers, bad_path):
        archive = _archive({bad_path: b"evil"})
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 422, response.text
        assert not _uploads_root().exists() or not any(_uploads_root().rglob("*"))

    async def test_rejects_symlink_archive_entry(self, client, auth_headers):
        archive = _archive(
            files={},
            manifest=_manifest_for({ORIGINAL: b"target"}),
            symlinks={ORIGINAL: b"/etc/passwd"},
        )
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 422, response.text
        assert "Symlink" in response.json()["error"]["message"]
        assert not _uploads_root().exists() or not any(_uploads_root().rglob("*"))

    async def test_rejects_unexpected_and_missing_entries(self, client, auth_headers):
        unexpected = _archive({ORIGINAL: b"ok"}, extra_files={SECOND: b"extra"})
        response = await _post_archive(client, auth_headers, unexpected)
        assert response.status_code == 422, response.text
        assert "Unexpected" in response.json()["error"]["message"]

        manifest = _manifest_for({ORIGINAL: b"ok", SECOND: b"missing"})
        missing = _archive({ORIGINAL: b"ok"}, manifest=manifest)
        response = await _post_archive(client, auth_headers, missing)
        assert response.status_code == 422, response.text
        assert "missing" in response.json()["error"]["message"]

    async def test_rejects_duplicate_archive_entries(self, client, auth_headers):
        archive = _archive({ORIGINAL: b"ok"}, duplicate=(ORIGINAL, b"again"))
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 422, response.text
        assert "Duplicate" in response.json()["error"]["message"]

    async def test_rejects_bad_checksum_without_writing(self, client, auth_headers):
        manifest = _manifest_for({ORIGINAL: b"payload"})
        assert isinstance(manifest["files"], list)
        manifest["files"][0]["sha256"] = "0" * 64
        response = await _post_archive(client, auth_headers, _archive({ORIGINAL: b"payload"}, manifest=manifest))
        assert response.status_code == 422, response.text
        assert "Checksum" in response.json()["error"]["message"]
        assert not _uploads_root().exists() or not any(_uploads_root().rglob("*"))

    async def test_rejects_declared_size_mismatch(self, client, auth_headers):
        manifest = _manifest_for({ORIGINAL: b"payload"})
        assert isinstance(manifest["files"], list)
        manifest["files"][0]["size"] = 3
        response = await _post_archive(client, auth_headers, _archive({ORIGINAL: b"payload"}, manifest=manifest))
        assert response.status_code == 422, response.text
        assert not _uploads_root().exists() or not any(_uploads_root().rglob("*"))

    async def test_rejects_oversized_archive_before_staging(self, client, auth_headers, monkeypatch):
        monkeypatch.setattr(media_archive, "MAX_MEDIA_ARCHIVE_BYTES", 64)
        archive = _archive({ORIGINAL: b"x" * 200})
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 413, response.text
        assert not _uploads_root().exists() or not any(_uploads_root().rglob("*"))

    async def test_rejects_too_many_files_and_expanded_bytes(self, client, auth_headers, monkeypatch):
        original_max_files = media_archive.MAX_MEDIA_ARCHIVE_FILES
        monkeypatch.setattr(media_archive, "MAX_MEDIA_ARCHIVE_FILES", 1)
        archive = _archive({ORIGINAL: b"a", SECOND: b"b"})
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 422, response.text
        assert "Too many" in response.json()["error"]["message"]

        monkeypatch.setattr(media_archive, "MAX_MEDIA_ARCHIVE_FILES", original_max_files)
        monkeypatch.setattr(media_archive, "MAX_MEDIA_ARCHIVE_UNCOMPRESSED_BYTES", 4)
        response = await _post_archive(client, auth_headers, _archive({ORIGINAL: b"12345"}))
        assert response.status_code == 422, response.text
        assert "expands" in response.json()["error"]["message"]

    async def test_bad_member_in_archive_means_no_valid_members_written(self, client, auth_headers):
        good = _archive({ORIGINAL: b"good"})
        with zipfile.ZipFile(BytesIO(good)) as zf:
            files = {name: zf.read(name) for name in zf.namelist() if name != "manifest.json"}
        manifest = _manifest_for({**files, "../escape": b"bad"})
        archive = _archive({**files, "../escape": b"bad"}, manifest=manifest)
        response = await _post_archive(client, auth_headers, archive)
        assert response.status_code == 422, response.text
        assert not _uploads_root().exists() or not any(_uploads_root().rglob("*"))

    async def test_temporary_staging_is_removed_on_validation_failure(
        self,
        client,
        auth_headers,
        monkeypatch,
        tmp_path,
    ):
        staging_root = tmp_path / "staging"
        staging_root.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(staging_root))
        manifest = _manifest_for({ORIGINAL: b"payload"})
        assert isinstance(manifest["files"], list)
        manifest["files"][0]["sha256"] = "0" * 64
        response = await _post_archive(client, auth_headers, _archive({ORIGINAL: b"payload"}, manifest=manifest))
        assert response.status_code == 422, response.text
        assert list(staging_root.iterdir()) == []
