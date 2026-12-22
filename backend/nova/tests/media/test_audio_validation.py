"""Validation and enclosure metadata helpers for post audio."""

from uuid import uuid4

from app.media import media_paths
from app.media.audio_validation import (
    audio_enclosure_metadata,
    has_matching_audio_magic_bytes,
    resolve_audio_format,
)


def test_resolve_audio_format_accepts_supported_types_and_extensions():
    assert resolve_audio_format("audio/mpeg", "episode.mp3") == ("mp3", "audio/mpeg")
    assert resolve_audio_format("audio/mp4", "episode.m4a") == ("m4a", "audio/mp4")
    assert resolve_audio_format("audio/ogg", "episode.ogg") == ("ogg", "audio/ogg")
    assert resolve_audio_format("audio/wav", "episode.wav") == ("wav", "audio/wav")
    # Generic browser MIME still resolves from the filename suffix.
    assert resolve_audio_format("application/octet-stream", "episode.mp3") == ("mp3", "audio/mpeg")
    assert resolve_audio_format("audio/mpeg", "episode") == ("mp3", "audio/mpeg")


def test_resolve_audio_format_rejects_unknown_or_mismatched_types():
    assert resolve_audio_format("audio/mpeg", "episode.wav") is None
    assert resolve_audio_format("text/plain", "episode.txt") is None
    assert resolve_audio_format("audio/flac", "episode.mp3") is None
    assert resolve_audio_format("audio/mpeg", "episode.exe") is None


def test_audio_magic_bytes_reject_disguised_payloads():
    assert has_matching_audio_magic_bytes(b"ID3" + b"\x00" * 16, "mp3")
    assert has_matching_audio_magic_bytes(b"\xff\xfb" + b"\x00" * 16, "mp3")
    assert has_matching_audio_magic_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 8, "m4a")
    assert has_matching_audio_magic_bytes(b"OggS" + b"\x00" * 16, "ogg")
    assert has_matching_audio_magic_bytes(b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * 8, "wav")
    assert not has_matching_audio_magic_bytes(b"not audio", "mp3")
    assert not has_matching_audio_magic_bytes(b"", "mp3")
    assert not has_matching_audio_magic_bytes(b"RIFF\x00\x00\x00\x00AVI ", "wav")


def test_audio_enclosure_metadata_reads_uploaded_file_size(monkeypatch, tmp_path):
    monkeypatch.setattr(media_paths, "STATIC_DIR", tmp_path)
    filename = f"{uuid4()}.mp3"
    path = tmp_path / "audio" / "2026" / "12" / filename
    path.parent.mkdir(parents=True)
    path.write_bytes(b"ID3" + b"x" * 123)
    mime, size = audio_enclosure_metadata(f"/static/audio/2026/12/{filename}")
    assert mime == "audio/mpeg"
    assert size == 126


def test_audio_enclosure_metadata_falls_back_for_external_or_missing_urls(monkeypatch, tmp_path):
    monkeypatch.setattr(media_paths, "STATIC_DIR", tmp_path)
    assert audio_enclosure_metadata("https://cdn.example.com/episode.ogg") == ("audio/ogg", 0)
    assert audio_enclosure_metadata("https://cdn.example.com/episode") == ("audio/mpeg", 0)
    assert audio_enclosure_metadata("/static/audio/2026/12/does-not-exist.mp3") == (
        "audio/mpeg",
        0,
    )
