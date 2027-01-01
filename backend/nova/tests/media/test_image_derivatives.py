"""Tests for responsive image derivative generation and the backfill command."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from PIL import Image

from app.media import image_derivatives
from app.media.image_derivatives import (
    backfill_image_derivatives,
    derivative_path,
    generate_derivatives,
    is_derivative_filename,
    list_derivative_files,
    remove_derivatives,
)


def _png(path: Path, width: int, height: int, mode: str = "RGB") -> None:
    color = (40, 120, 200) if mode == "RGB" else (40, 120, 200, 128)
    Image.new(mode, (width, height), color).save(path, format="PNG")


def _animated(path: Path, image_format: str = "GIF", width: int = 600, height: int = 300) -> None:
    frames = [
        Image.new("RGB", (width, height), (200, 40, 40)),
        Image.new("RGB", (width, height), (40, 200, 40)),
    ]
    frames[0].save(path, format=image_format, save_all=True, append_images=frames[1:], duration=50, loop=0)


def test_generate_derivatives_deterministic_idempotent_and_preserves_original(tmp_path: Path):
    original = tmp_path / "11111111-2222-4333-8444-555555555555.png"
    _png(original, 1200, 600)
    original_bytes = original.read_bytes()

    first = generate_derivatives(original)
    assert (first.created, first.skipped, first.failed) == (4, 0, 0)
    assert all(path.parent == tmp_path for path in first.created_paths)
    expected_paths = {
        derivative_path(original, width, image_format) for width in (480, 960) for image_format in ("webp", "avif")
    }
    assert set(first.created_paths) == expected_paths
    assert expected_paths == {d.path for d in list_derivative_files(original)}
    assert is_derivative_filename(original.name) is False
    assert all(is_derivative_filename(path.name) for path in expected_paths)
    assert original.read_bytes() == original_bytes

    for derivative in list_derivative_files(original):
        with Image.open(derivative.path) as image:
            assert image.width == derivative.width
            assert image.format == derivative.format.upper()

    second = generate_derivatives(original)
    assert (second.created, second.skipped, second.failed) == (0, 4, 0)
    assert original.read_bytes() == original_bytes

    # Removing one variant and rerunning creates only that missing variant.
    missing = derivative_path(original, 960, "avif")
    missing.unlink()
    third = generate_derivatives(original)
    assert (third.created, third.skipped, third.failed) == (1, 3, 0)
    assert third.created_paths == [missing]
    assert missing.is_file()
    assert not list(tmp_path.glob("*.tmp"))


def test_generate_derivatives_never_upscales(tmp_path: Path):
    original = tmp_path / "aaaa0000-0000-4000-8000-000000000001.png"
    _png(original, 400, 200)
    stats = generate_derivatives(original)
    assert (stats.created, stats.skipped, stats.failed) == (0, 1, 0)
    assert list_derivative_files(original) == []
    assert list(tmp_path.iterdir()) == [original]


def test_generate_derivatives_skips_animated_and_preserves_bytes(tmp_path: Path):
    original = tmp_path / "aaaa0000-0000-4000-8000-000000000002.webp"
    _animated(original, "WEBP")
    original_bytes = original.read_bytes()
    stats = generate_derivatives(original)
    assert (stats.created, stats.skipped, stats.failed) == (0, 1, 0)
    assert list_derivative_files(original) == []
    assert original.read_bytes() == original_bytes


def test_generate_derivatives_applies_exif_orientation(tmp_path: Path):
    original = tmp_path / "bbbb0000-0000-4000-8000-000000000004.jpg"
    image = Image.new("RGB", (1600, 800), (20, 40, 60))
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 CW on display: displayed size 800x1600
    image.save(original, format="JPEG", exif=exif)

    stats = generate_derivatives(original)
    assert stats.created > 0
    derivative = derivative_path(original, 480, "webp")
    with Image.open(derivative) as derived:
        assert derived.size == (480, 960)


def test_generate_derivatives_preserves_alpha(tmp_path: Path):
    original = tmp_path / "aaaa0000-0000-4000-8000-000000000003.png"
    _png(original, 600, 300, mode="RGBA")
    stats = generate_derivatives(original)
    assert (stats.created, stats.skipped, stats.failed) == (2, 0, 0)
    for derivative in list_derivative_files(original):
        with Image.open(derivative.path) as image:
            assert "A" in image.mode
            assert image.getchannel("A").getextrema() == (128, 128)


def test_remove_derivatives_only_touches_matching_original(tmp_path: Path):
    original = tmp_path / "bbbb0000-0000-4000-8000-000000000001.png"
    other = tmp_path / "bbbb0000-0000-4000-8000-000000000002.png"
    _png(original, 600, 300)
    _png(other, 600, 300)
    generate_derivatives(original)
    generate_derivatives(other)
    removed = remove_derivatives(original)
    assert removed == 2
    assert list_derivative_files(original) == []
    assert len(list_derivative_files(other)) == 2
    assert original.is_file() and other.is_file()


def test_backfill_creates_missing_and_skips_existing_idempotently(tmp_path: Path):
    root = tmp_path / "uploads"
    month = root / "2026" / "07"
    month.mkdir(parents=True)
    big = month / "cccc0000-0000-4000-8000-000000000001.png"
    medium = month / "cccc0000-0000-4000-8000-000000000002.png"
    _png(big, 1200, 600)
    _png(medium, 600, 300)
    big_bytes, medium_bytes = big.read_bytes(), medium.read_bytes()

    first = backfill_image_derivatives(root).as_dict()
    assert first == {"created": 6, "skipped": 0, "failed": 0}
    assert len(list_derivative_files(big)) == 4
    assert len(list_derivative_files(medium)) == 2
    assert big.read_bytes() == big_bytes and medium.read_bytes() == medium_bytes

    second = backfill_image_derivatives(root).as_dict()
    assert second == {"created": 0, "skipped": 6, "failed": 0}
    assert big.read_bytes() == big_bytes and medium.read_bytes() == medium_bytes

    missing = derivative_path(big, 960, "avif")
    missing.unlink()
    third = backfill_image_derivatives(root).as_dict()
    assert third == {"created": 1, "skipped": 5, "failed": 0}
    assert missing.is_file()
    # Only originals plus derivatives exist — no staging temp files.
    assert not list(root.rglob("*.tmp"))
    assert not list(root.rglob(".*.tmp"))


def test_backfill_continues_past_corrupt_non_image_and_ineligible(tmp_path: Path):
    root = tmp_path / "uploads"
    month = root / "2026" / "07"
    month.mkdir(parents=True)
    valid = month / "dddd0000-0000-4000-8000-000000000001.png"
    corrupt = month / "dddd0000-0000-4000-8000-000000000002.png"
    non_image = month / "notes.txt"
    tiny = month / "dddd0000-0000-4000-8000-000000000003.png"
    animated = month / "dddd0000-0000-4000-8000-000000000004.gif"
    _png(valid, 2000, 1000)
    corrupt.write_bytes(b"not a valid image at all")
    non_image.write_bytes(b"plain text")
    _png(tiny, 400, 200)
    _animated(animated, "GIF")
    corrupt_bytes = corrupt.read_bytes()
    animated_bytes = animated.read_bytes()

    report = backfill_image_derivatives(root).as_dict()
    # valid: 3 widths x 2 formats = 6 created; tiny + animated each skipped;
    # corrupt + non-image each failed.
    assert report == {"created": 6, "skipped": 2, "failed": 2}
    assert len(list_derivative_files(valid)) == 6
    assert corrupt.read_bytes() == corrupt_bytes
    assert animated.read_bytes() == animated_bytes
    assert list_derivative_files(tiny) == []
    assert list_derivative_files(animated) == []
    # The corrupt/non-image files did not stop other originals from processing.
    assert list_derivative_files(valid)


def test_backfill_encode_failure_does_not_corrupt_existing_files(tmp_path: Path, monkeypatch):
    root = tmp_path / "uploads"
    month = root / "2026" / "07"
    month.mkdir(parents=True)
    original = month / "eeee0000-0000-4000-8000-000000000001.png"
    _png(original, 600, 300)
    original_bytes = original.read_bytes()
    existing_avif = derivative_path(original, 480, "avif")
    existing_avif.write_bytes(b"pre-existing-avif-sentinel")

    def failing_encode(_image, image_format):
        raise RuntimeError(f"cannot encode {image_format}")

    monkeypatch.setattr(image_derivatives, "_encode_image", failing_encode)
    report = backfill_image_derivatives(root).as_dict()
    assert report == {"created": 0, "skipped": 1, "failed": 1}
    assert existing_avif.read_bytes() == b"pre-existing-avif-sentinel"
    assert original.read_bytes() == original_bytes
    assert not derivative_path(original, 480, "webp").exists()
    assert not list(root.rglob("*.tmp"))


def test_backfill_cli_prints_counts_and_exits_zero(tmp_path: Path):
    root = tmp_path / "uploads"
    month = root / "2026" / "07"
    month.mkdir(parents=True)
    _png(month / "ffff0000-0000-4000-8000-000000000001.png", 1200, 600)
    (month / "ffff0000-0000-4000-8000-000000000002.png").write_bytes(b"corrupt")
    backend_root = Path(__file__).resolve().parents[2]
    repo_root = backend_root.parents[1]
    result = subprocess.run(
        [
            sys.executable,
            str(backend_root / "scripts" / "backfill_image_derivatives.py"),
            "--root",
            str(root),
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"created": 4, "skipped": 0, "failed": 1}
    assert not list(root.rglob("*.tmp"))


def test_derivative_filename_pattern_cannot_match_original_shape():
    assert not is_derivative_filename("11111111-2222-4333-8444-555555555555.png")
    assert is_derivative_filename("11111111-2222-4333-8444-555555555555-w480.webp")
    assert is_derivative_filename("11111111-2222-4333-8444-555555555555-w1600.avif")
    assert not is_derivative_filename("11111111-2222-4333-8444-555555555555-w0.webp")
