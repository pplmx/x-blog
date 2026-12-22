"""Tests for the admin podcast audio upload endpoint."""

from pathlib import Path

import pytest

from app.routers import upload as upload_module

pytestmark = pytest.mark.usefixtures("isolated_upload_dir")

MP3_BYTES = b"ID3" + b"\x00" * 64


async def test_upload_audio_success_stores_under_static_audio(client, auth_headers):
    response = await client.post(
        "/api/upload/audio",
        files={"file": ("episode.mp3", MP3_BYTES, "audio/mpeg")},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["url"].startswith("/static/audio/")
    assert data["mime_type"] == "audio/mpeg"
    assert data["size_bytes"] == len(MP3_BYTES)
    parts = data["url"].split("/")
    stored = Path(upload_module.STATIC_DIR) / "audio" / parts[-3] / parts[-2] / parts[-1]
    assert stored.read_bytes() == MP3_BYTES


async def test_upload_audio_requires_admin(client):
    response = await client.post(
        "/api/upload/audio",
        files={"file": ("episode.mp3", MP3_BYTES, "audio/mpeg")},
    )
    assert response.status_code == 401


async def test_upload_audio_rejects_unsupported_type_and_mismatched_payload(client, auth_headers):
    unsupported = await client.post(
        "/api/upload/audio",
        files={"file": ("episode.flac", b"fLaC", "audio/flac")},
        headers=auth_headers,
    )
    assert unsupported.status_code == 400

    mismatched = await client.post(
        "/api/upload/audio",
        files={"file": ("episode.mp3", b"not mp3", "audio/mpeg")},
        headers=auth_headers,
    )
    assert mismatched.status_code == 400


async def test_upload_audio_size_cap_is_checked_before_writing(client, auth_headers, monkeypatch):
    monkeypatch.setattr(upload_module, "MAX_AUDIO_SIZE", 4)
    response = await client.post(
        "/api/upload/audio",
        files={"file": ("episode.mp3", b"ID3" + b"x" * 8, "audio/mpeg")},
        headers=auth_headers,
    )
    assert response.status_code == 400
