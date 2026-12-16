"""Media-library alt text/caption metadata API, deletion, and backup contract."""

from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import delete, select

from app import models
from app.media_metadata import MAX_ALT_TEXT_LENGTH, MAX_CAPTION_LENGTH
from app.routers import upload as upload_module

pytestmark = pytest.mark.usefixtures("isolated_upload_dir")


def _png_bytes(width: int = 2, height: int = 2) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


async def _upload(client, headers, *, width: int = 2, height: int = 2) -> dict:
    response = await client.post(
        "/api/upload",
        files={"file": ("media.png", _png_bytes(width, height), "image/png")},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _metadata_path(url: str) -> str:
    parts = url.split("/")
    year, month, filename = parts[-3], parts[-2], parts[-1]
    return f"/api/upload/files/{year}/{month}/{filename}/metadata"


async def _put_metadata(client, headers, url: str, payload: dict):
    return await client.put(_metadata_path(url), json=payload, headers=headers)


async def _delete_file(client, headers, url: str):
    parts = url.split("/")
    year, month, filename = parts[-3], parts[-2], parts[-1]
    return await client.delete(f"/api/upload/files/{year}/{month}/{filename}", headers=headers)


async def _metadata_rows(db_session) -> dict[str, tuple[str, str]]:
    rows = (await db_session.execute(select(models.MediaMetadata))).scalars().all()
    return {row.url: (row.alt_text, row.caption) for row in rows}


async def test_metadata_endpoints_require_admin_auth(client):
    assert (
        await client.get("/api/upload/files/2026/07/00000000-0000-0000-0000-000000000000.png/metadata")
    ).status_code == 401
    assert (
        await client.put(
            "/api/upload/files/2026/07/00000000-0000-0000-0000-000000000000.png/metadata",
            json={"alt_text": "x"},
        )
    ).status_code == 401

    from app.auth import create_reader_token

    reader_token = create_reader_token({"sub": 1})
    headers = {"Authorization": f"Bearer {reader_token}"}
    assert (
        await client.get(
            "/api/upload/files/2026/07/00000000-0000-0000-0000-000000000000.png/metadata",
            headers=headers,
        )
    ).status_code == 401


class TestMediaMetadataApi:
    async def test_read_update_and_listing(self, client, auth_headers):
        uploaded = await _upload(client, auth_headers)
        url = uploaded["url"]

        initial = await client.get(_metadata_path(url), headers=auth_headers)
        assert initial.status_code == 200, initial.text
        assert initial.json() == {"url": url, "alt_text": "", "caption": ""}

        saved = await _put_metadata(
            client,
            auth_headers,
            url,
            {"alt_text": "  A red square  ", "caption": "\tClose-up caption\n"},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json() == {
            "url": url,
            "alt_text": "A red square",
            "caption": "Close-up caption",
        }

        read_back = await client.get(_metadata_path(url), headers=auth_headers)
        assert read_back.status_code == 200
        assert read_back.json() == saved.json()

        listing = await client.get("/api/upload/files", headers=auth_headers)
        assert listing.status_code == 200
        item = next(entry for entry in listing.json()["items"] if entry["url"] == url)
        assert item["alt_text"] == "A red square"
        assert item["caption"] == "Close-up caption"

        # Partial update keeps the other field intact.
        patched = await _put_metadata(client, auth_headers, url, {"alt_text": " Updated alt "})
        assert patched.status_code == 200, patched.text
        assert patched.json()["alt_text"] == "Updated alt"
        assert patched.json()["caption"] == "Close-up caption"
        via_patch = await client.patch(_metadata_path(url), json={"caption": "Patched caption"}, headers=auth_headers)
        assert via_patch.status_code == 200, via_patch.text
        assert via_patch.json()["alt_text"] == "Updated alt"
        assert via_patch.json()["caption"] == "Patched caption"

        # Whitespace-only clears both fields.
        cleared = await _put_metadata(client, auth_headers, url, {"alt_text": "   ", "caption": "  "})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json() == {"url": url, "alt_text": "", "caption": ""}

    async def test_clearing_metadata_removes_stored_row(self, client, db_session, auth_headers):
        uploaded = await _upload(client, auth_headers)
        url = uploaded["url"]
        assert (
            await _put_metadata(client, auth_headers, url, {"alt_text": "Alt", "caption": "Cap"})
        ).status_code == 200
        assert url in await _metadata_rows(db_session)

        cleared = await _put_metadata(client, auth_headers, url, {"alt_text": "", "caption": ""})
        assert cleared.status_code == 200
        assert url not in await _metadata_rows(db_session)

    async def test_trims_before_bounding_length(self, client, auth_headers):
        uploaded = await _upload(client, auth_headers)
        url = uploaded["url"]
        long_alt = "a" * MAX_ALT_TEXT_LENGTH
        long_caption = "c" * MAX_CAPTION_LENGTH
        response = await _put_metadata(
            client,
            auth_headers,
            url,
            {"alt_text": f"   {long_alt}   ", "caption": f" {long_caption} "},
        )
        assert response.status_code == 200, response.text
        assert len(response.json()["alt_text"]) == MAX_ALT_TEXT_LENGTH
        assert len(response.json()["caption"]) == MAX_CAPTION_LENGTH

    @pytest.mark.parametrize(
        "payload",
        [
            {"alt_text": "x" * (MAX_ALT_TEXT_LENGTH + 1)},
            {"caption": "x" * (MAX_CAPTION_LENGTH + 1)},
            {"alt_text": "nul\x00byte"},
            {"caption": "bell\x07here"},
            {"alt_text": "line\nbreak"},
            {"caption": "tab\there"},
            {"alt_text": 42},
        ],
    )
    async def test_rejects_invalid_metadata_text(self, client, auth_headers, payload):
        uploaded = await _upload(client, auth_headers)
        url = uploaded["url"]
        response = await _put_metadata(client, auth_headers, url, payload)
        assert response.status_code == 422, response.text
        read_back = await client.get(_metadata_path(url), headers=auth_headers)
        assert read_back.json() == {"url": url, "alt_text": "", "caption": ""}

    @pytest.mark.parametrize(
        ("year", "month", "filename"),
        [
            ("2026", "7", "00000000-0000-0000-0000-000000000000.png"),
            ("2026", "07", "not-a-uuid.png"),
            ("2026", "07", "00000000-0000-0000-0000-000000000000.exe"),
            ("2026", "07", "00000000-0000-0000-0000-000000000000-w480.webp"),
        ],
    )
    async def test_rejects_non_original_or_malformed_paths(self, client, auth_headers, year, month, filename):
        response = await client.get(f"/api/upload/files/{year}/{month}/{filename}/metadata", headers=auth_headers)
        assert response.status_code == 400, response.text
        put = await client.put(
            f"/api/upload/files/{year}/{month}/{filename}/metadata",
            json={"alt_text": "x"},
            headers=auth_headers,
        )
        assert put.status_code == 400, put.text

    async def test_rejects_derivative_missing_and_non_original_files(self, client, auth_headers):
        uploaded = await _upload(client, auth_headers, width=1000, height=500)
        assert uploaded["derivatives"], "expected responsive derivatives for a 1000px upload"
        derivative_url = uploaded["derivatives"][0]["url"]
        derivative_path = _metadata_path(derivative_url)
        assert (await client.get(derivative_path, headers=auth_headers)).status_code == 400
        assert (await client.put(derivative_path, json={"alt_text": "x"}, headers=auth_headers)).status_code == 400

        month_dir = Path(upload_module.STATIC_DIR) / "uploads" / "2026" / "07"
        month_dir.mkdir(parents=True, exist_ok=True)
        (month_dir / "not-an-original.png").write_bytes(_png_bytes())
        non_original = "/api/upload/files/2026/07/not-an-original.png/metadata"
        assert (await client.get(non_original, headers=auth_headers)).status_code == 400
        assert (await client.put(non_original, json={"alt_text": "x"}, headers=auth_headers)).status_code == 400

        missing = "/api/upload/files/2026/07/00000000-0000-0000-0000-000000000000.png/metadata"
        assert (await client.get(missing, headers=auth_headers)).status_code == 404
        assert (await client.put(missing, json={"alt_text": "x"}, headers=auth_headers)).status_code == 404

    async def test_editor_admin_can_edit_metadata(self, client, editor_headers):
        uploaded = await _upload(client, editor_headers)
        response = await _put_metadata(client, editor_headers, uploaded["url"], {"alt_text": "Editor alt"})
        assert response.status_code == 200, response.text
        assert response.json()["alt_text"] == "Editor alt"


class TestMediaMetadataDeletion:
    async def test_single_delete_removes_only_its_metadata(self, client, db_session, auth_headers):
        deleted = await _upload(client, auth_headers)
        survivor = await _upload(client, auth_headers)
        for uploaded, alt in ((deleted, "Deleted alt"), (survivor, "Surviving alt")):
            assert (
                await _put_metadata(client, auth_headers, uploaded["url"], {"alt_text": alt, "caption": "cap"})
            ).status_code == 200

        response = await _delete_file(client, auth_headers, deleted["url"])
        assert response.status_code == 204, response.text
        rows = await _metadata_rows(db_session)
        assert deleted["url"] not in rows
        assert rows[survivor["url"]] == ("Surviving alt", "cap")

        listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
        item = next(entry for entry in listing["items"] if entry["url"] == survivor["url"])
        assert item["alt_text"] == "Surviving alt"
        assert item["caption"] == "cap"

    async def test_batch_delete_removes_metadata_and_keeps_survivor(self, client, db_session, auth_headers):
        first = await _upload(client, auth_headers)
        second = await _upload(client, auth_headers)
        survivor = await _upload(client, auth_headers)
        for uploaded, alt in (
            (first, "First"),
            (second, "Second"),
            (survivor, "Survivor"),
        ):
            assert (await _put_metadata(client, auth_headers, uploaded["url"], {"alt_text": alt})).status_code == 200

        response = await client.post(
            "/api/upload/files/batch-delete",
            json={"urls": [first["url"], second["url"]]},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"deleted": 2}
        rows = await _metadata_rows(db_session)
        assert first["url"] not in rows
        assert second["url"] not in rows
        assert rows[survivor["url"]] == ("Survivor", "")

    async def test_reference_guard_preserves_metadata(self, client, db_session, auth_headers):
        uploaded = await _upload(client, auth_headers)
        url = uploaded["url"]
        assert (await _put_metadata(client, auth_headers, url, {"alt_text": "Protected"})).status_code == 200
        db_session.add(
            models.Post(
                title="Uses media",
                slug="uses-media-metadata",
                content=f"![alt]({url})",
                published=False,
            )
        )
        await db_session.commit()

        single = await _delete_file(client, auth_headers, url)
        assert single.status_code == 409
        batch = await client.post("/api/upload/files/batch-delete", json={"urls": [url]}, headers=auth_headers)
        assert batch.status_code == 409
        assert (await _metadata_rows(db_session))[url] == ("Protected", "")


class TestMediaMetadataBackup:
    async def test_v2_export_and_restore_round_trip(self, client, db_session, auth_headers):
        first = await _upload(client, auth_headers)
        second = await _upload(client, auth_headers)
        for uploaded, alt, caption in (
            (second, "Second alt", "Second caption"),
            (first, "First alt", ""),
        ):
            assert (
                await _put_metadata(client, auth_headers, uploaded["url"], {"alt_text": alt, "caption": caption})
            ).status_code == 200

        snapshot = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        expected = sorted(
            [
                {"url": first["url"], "alt_text": "First alt", "caption": ""},
                {"url": second["url"], "alt_text": "Second alt", "caption": "Second caption"},
            ],
            key=lambda item: item["url"],
        )
        assert snapshot["media_metadata"] == expected

        await db_session.execute(delete(models.MediaMetadata))
        await db_session.commit()
        assert await _metadata_rows(db_session) == {}

        restored = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        assert restored.json()["media_metadata_restored"] == 2
        rows = await _metadata_rows(db_session)
        assert rows[first["url"]] == ("First alt", "")
        assert rows[second["url"]] == ("Second alt", "Second caption")

        # Idempotent re-import stays at two rows and still reports them.
        again = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
        assert again.status_code == 200, again.text
        assert again.json()["media_metadata_restored"] == 2
        assert await _metadata_rows(db_session) == rows

    async def test_restore_upserts_existing_and_clears_empty_entry(self, client, db_session, auth_headers):
        uploaded = await _upload(client, auth_headers)
        url = uploaded["url"]
        assert (
            await _put_metadata(client, auth_headers, url, {"alt_text": "Old", "caption": "Old caption"})
        ).status_code == 200

        update = {
            "format": "x-blog-backup",
            "version": 2,
            "media_metadata": [{"url": url, "alt_text": " New alt ", "caption": "New caption"}],
        }
        response = await client.post("/api/admin/backup/restore", json=update, headers=auth_headers)
        assert response.status_code == 200, response.text
        assert (await _metadata_rows(db_session))[url] == ("New alt", "New caption")

        clear = {
            "format": "x-blog-backup",
            "version": 2,
            "media_metadata": [{"url": url, "alt_text": "", "caption": ""}],
        }
        cleared = await client.post("/api/admin/backup/restore", json=clear, headers=auth_headers)
        assert cleared.status_code == 200, cleared.text
        assert url not in await _metadata_rows(db_session)

    async def test_old_v2_and_v1_snapshots_preserve_existing_metadata(self, client, db_session, auth_headers):
        uploaded = await _upload(client, auth_headers)
        url = uploaded["url"]
        assert (await _put_metadata(client, auth_headers, url, {"alt_text": "Keep me"})).status_code == 200

        old_v2 = {"format": "x-blog-backup", "version": 2, "posts": []}
        assert (await client.post("/api/admin/backup/restore", json=old_v2, headers=auth_headers)).status_code == 200
        assert (await _metadata_rows(db_session))[url] == ("Keep me", "")

        # v1 ignores v2 sections, including media_metadata.
        v1 = {
            "format": "x-blog-backup",
            "version": 1,
            "posts": [],
            "media_metadata": [{"url": url, "alt_text": "Ignored", "caption": "Ignored"}],
        }
        response = await client.post("/api/admin/backup/restore", json=v1, headers=auth_headers)
        assert response.status_code == 200, response.text
        assert response.json()["media_metadata_restored"] == 0
        assert (await _metadata_rows(db_session))[url] == ("Keep me", "")

    @pytest.mark.parametrize(
        "entries",
        [
            [{"url": "https://example.com/x.png", "alt_text": "External"}],
            [{"url": "/static/uploads/2026/07/00000000-0000-0000-0000-000000000000-w480.webp"}],
            [
                {"url": "/static/uploads/2026/07/00000000-0000-0000-0000-000000000000.png", "alt_text": "a"},
                {"url": "/static/uploads/2026/07/00000000-0000-0000-0000-000000000000.png", "caption": "b"},
            ],
            [
                {
                    "url": "/static/uploads/2026/07/00000000-0000-0000-0000-000000000000.png",
                    "alt_text": "bad\x00text",
                }
            ],
            [
                {
                    "url": "/static/uploads/2026/07/00000000-0000-0000-0000-000000000000.png",
                    "caption": "x" * (MAX_CAPTION_LENGTH + 1),
                }
            ],
            [{"url": "/static/uploads/2026/07/00000000-0000-0000-0000-000000000000.png", "alt_text": 7}],
        ],
    )
    async def test_restore_rejects_invalid_media_metadata_before_writes(
        self, client, db_session, auth_headers, entries
    ):
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            "pages": [{"slug": "valid-page", "title": "Valid", "content": "body", "published": True}],
            "site_settings": [{"key": "auto_approve_reader_comments", "value": "true"}],
            "media_metadata": entries,
            "posts": [],
        }
        response = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
        assert response.status_code == 422, response.text
        assert await _metadata_rows(db_session) == {}
        assert (await db_session.execute(select(models.Page))).scalars().all() == []
        assert (await db_session.execute(select(models.SiteSetting))).scalars().all() == []

    async def test_restore_cap_enforced(self, client, auth_headers, monkeypatch):
        from app.routers import backup as backup_router

        monkeypatch.setattr(backup_router, "MAX_RESTORE_MEDIA_METADATA", 1)
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            "media_metadata": [
                {"url": "/static/uploads/2026/07/00000000-0000-0000-0000-000000000001.png", "alt_text": "a"},
                {"url": "/static/uploads/2026/07/00000000-0000-0000-0000-000000000002.png", "alt_text": "b"},
            ],
        }
        response = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
        assert response.status_code == 422, response.text
        assert "Too many" in response.json()["error"]["message"]
