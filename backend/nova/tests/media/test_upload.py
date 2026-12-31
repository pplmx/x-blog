"""Tests for file upload endpoint."""

from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app import models
from app.routers import upload as upload_module

# Media-library tests must not share the real static/uploads directory (every
# xdist worker + every test gets an isolated root via isolated_upload_dir in
# conftest, pointed at by monkeypatching upload.STATIC_DIR). Resolve STATIC_DIR
# through the module at call time so route writes and test assertions agree.
pytestmark = pytest.mark.usefixtures("isolated_upload_dir")


def _image_bytes(image_format: str) -> bytes:
    """Return a tiny, genuinely decodable image of the given format (Pillow)."""
    buf = BytesIO()
    Image.new("RGB", (2, 2), (200, 30, 30)).save(buf, format=image_format)
    return buf.getvalue()


PNG_BYTES = _image_bytes("PNG")
JPEG_BYTES = _image_bytes("JPEG")
WEBP_BYTES = _image_bytes("WEBP")


def _sized_image_bytes(width: int, height: int, image_format: str = "PNG") -> bytes:
    """Return a decodable image with a deliberate pixel size."""
    buf = BytesIO()
    Image.new("RGB", (width, height), (40, 120, 200)).save(buf, format=image_format)
    return buf.getvalue()


def _animated_image_bytes(image_format: str, width: int = 600, height: int = 300) -> bytes:
    """Return a genuinely animated GIF/WebP with two frames."""
    frames = [
        Image.new("RGB", (width, height), (200, 40, 40)),
        Image.new("RGB", (width, height), (40, 200, 40)),
    ]
    buf = BytesIO()
    frames[0].save(buf, format=image_format, save_all=True, append_images=frames[1:], duration=50, loop=0)
    return buf.getvalue()


def _stored_path(url: str) -> Path:
    parts = url.split("/")
    return Path(upload_module.STATIC_DIR) / "uploads" / parts[-3] / parts[-2] / parts[-1]


def _derivative_files_for(url: str) -> list[Path]:
    """All stored derivative files beside the original serving ``url``."""
    original = _stored_path(url)
    return sorted(p for p in original.parent.iterdir() if p.name.startswith(f"{original.stem}-w"))


async def test_upload_image_success(client, auth_headers):
    """Should successfully upload a valid image file."""
    response = await client.post(
        "/api/upload",
        files={"file": ("test.png", PNG_BYTES, "image/png")},
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()
    assert "url" in data
    assert data["url"].startswith("/static/uploads/")
    assert data["width"] == 2
    assert data["height"] == 2


async def test_upload_jpeg_success(client, auth_headers):
    """Should accept JPEG images."""
    response = await client.post(
        "/api/upload",
        files={"file": ("photo.jpg", JPEG_BYTES, "image/jpeg")},
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert "url" in response.json()


async def test_upload_webp_success(client, auth_headers):
    """Should accept WebP images."""
    response = await client.post(
        "/api/upload",
        files={"file": ("image.webp", WEBP_BYTES, "image/webp")},
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert "url" in response.json()


async def test_upload_content_type_mismatch_rejected(client, auth_headers):
    """A PNG file declared as JPEG must be rejected (issue #20)."""
    response = await client.post(
        "/api/upload",
        files={"file": ("fake.jpg", PNG_BYTES, "image/jpeg")},
        headers=auth_headers,
    )
    assert response.status_code == 400
    data = response.json()
    assert "does not match" in data["error"]["message"]


async def test_upload_fake_image_content_rejected(client, auth_headers):
    """Text bytes with an image Content-Type must be rejected (issue #20)."""
    response = await client.post(
        "/api/upload",
        files={"file": ("evil.png", b"not an image at all", "image/png")},
        headers=auth_headers,
    )
    assert response.status_code == 400
    data = response.json()
    assert "does not match" in data["error"]["message"]


def test_verify_image_rejects_pixel_bomb_from_header_only():
    """A tiny PNG that declares >40 MP is rejected before decoding pixels."""
    import struct
    import zlib

    from app.media.image_validation import verify_image_decodes

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    png = (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 9000, 5000, 8, 2, 0, 0, 0)) + chunk(b"IEND", b"")
    )
    with pytest.raises(ValueError):
        verify_image_decodes(png)


async def test_upload_corrupt_image_with_valid_magic_rejected(client, auth_headers):
    """Valid PNG magic bytes but corrupt content must be rejected.

    Magic bytes only prove the header; the Pillow decode check
    rejects files that have the right signature but are not decodable images.
    """
    file_content = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
    response = await client.post(
        "/api/upload",
        files={"file": ("broken.png", file_content, "image/png")},
        headers=auth_headers,
    )
    assert response.status_code == 400
    data = response.json()
    assert "not a valid image" in data["error"]["message"]


async def test_upload_unsupported_type(client, auth_headers):
    """Should reject files with unsupported content types."""
    file_content = b"fake pdf content"
    response = await client.post(
        "/api/upload",
        files={"file": ("document.pdf", file_content, "application/pdf")},
        headers=auth_headers,
    )
    assert response.status_code == 400
    # Error response is wrapped by HTTPException handler
    data = response.json()
    assert "Unsupported file type" in data["error"]["message"]


async def test_upload_file_too_large(client, auth_headers):
    """Should reject files exceeding 5MB limit."""
    # Create a 6MB file (over 5MB limit)
    file_content = b"\x00" * (6 * 1024 * 1024)
    response = await client.post(
        "/api/upload",
        files={"file": ("large.png", file_content, "image/png")},
        headers=auth_headers,
    )
    # FastAPI's 6MB app-level body cap may reject the multipart body before
    # the upload route's 5MB file check; both are valid refusals.
    assert response.status_code in (400, 413)
    if response.status_code == 400:
        data = response.json()
        assert "File too large" in data["error"]["message"]


async def test_upload_no_file(client, auth_headers):
    """Should return 422 when no file is provided."""
    response = await client.post("/api/upload", files={}, headers=auth_headers)
    assert response.status_code == 422


async def test_upload_filename_path_traversal(client, auth_headers):
    """Should strip path traversal characters from filename extensions."""
    # Filename with path traversal attempt in the extension
    response = await client.post(
        "/api/upload",
        files={"file": ("../../../etc/passwd.png", PNG_BYTES, "image/png")},
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()
    # The URL should be a safe UUID-based filename, not contain traversal chars
    assert data["url"].startswith("/static/uploads/")
    assert ".." not in data["url"]
    assert "/etc/" not in data["url"]


async def test_upload_filename_no_extension(client, auth_headers):
    """Should fall back to content-type-derived extension when filename has no ext."""
    response = await client.post(
        "/api/upload",
        files={"file": ("noextension", PNG_BYTES, "image/png")},
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()
    assert data["url"].endswith(".png")


async def test_upload_requires_auth(client):
    """Should return 401 when no auth token is provided."""
    response = await client.post(
        "/api/upload",
        files={"file": ("test.png", PNG_BYTES, "image/png")},
    )
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Ingest optimization: same-format re-encode, never-larger,
# EXIF stripped, GIF/fallback preserved.
# ---------------------------------------------------------------------------


def _jpeg_with_exif() -> bytes:
    """A small JPEG carrying EXIF (GPS) metadata, as a phone camera would."""
    from io import BytesIO as _BytesIO

    from PIL import Image as _Image

    buf = _BytesIO()
    image = _Image.new("RGB", (8, 8), (10, 200, 30))
    exif = _Image.Exif()
    exif[0x0131] = "Test Camera"
    exif[0x8825] = {1: "N", 2: (12.34,), 3: "W", 4: (56.78,)}  # GPS IFD
    image.save(buf, format="JPEG", quality=95, exif=exif)
    return buf.getvalue()


class TestIngestOptimization:
    async def test_stored_webp_dropped_exif_even_when_reencode_is_larger(self, client, auth_headers):
        import random

        rng = random.Random(42)
        pixels = bytes(rng.randrange(256) for _ in range(64 * 64 * 3))
        image = Image.frombytes("RGB", (64, 64), pixels)
        exif = Image.Exif()
        exif[0x8825] = {1: "N", 2: (12.34,), 3: "W", 4: (56.78,)}
        buf = BytesIO()
        image.save(buf, format="WEBP", quality=1, exif=exif)
        original = buf.getvalue()
        resp = await client.post(
            "/api/upload",
            files={"file": ("phone.webp", original, "image/webp")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        url = resp.json()["url"]
        try:
            stored = _stored_path(url)
            assert stored.read_bytes() != original
            with Image.open(stored) as result:
                assert not result.getexif(), "EXIF/GPS must be stripped even when re-encode grows the file"
                assert result.size == (64, 64)
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_animated_webp_strips_exif_while_keeping_frames(self, client, auth_headers):
        frames = [
            Image.new("RGB", (16, 16), (200, 40, 40)),
            Image.new("RGB", (16, 16), (40, 200, 40)),
        ]
        exif = Image.Exif()
        exif[0x8825] = {1: "N", 2: (12.34,), 3: "W", 4: (56.78,)}
        buf = BytesIO()
        frames[0].save(
            buf,
            format="WEBP",
            save_all=True,
            append_images=frames[1:],
            duration=50,
            loop=0,
            exif=exif,
        )
        original = buf.getvalue()
        resp = await client.post(
            "/api/upload",
            files={"file": ("anim-exif.webp", original, "image/webp")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        url = resp.json()["url"]
        try:
            stored = _stored_path(url)
            assert stored.read_bytes() != original
            with Image.open(stored) as result:
                assert not result.getexif()
                assert result.is_animated and result.n_frames == 2
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_stored_png_bakes_exif_orientation_into_pixels(self, client, auth_headers):
        image = Image.new("RGB", (4, 2))
        pixels = [
            [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)],
            [(0, 0, 0), (128, 128, 128), (255, 255, 0), (0, 255, 255)],
        ]
        for y, row in enumerate(pixels):
            for x, color in enumerate(row):
                image.putpixel((x, y), color)
        exif = Image.Exif()
        exif[0x0112] = 6
        buf = BytesIO()
        image.save(buf, format="PNG", exif=exif)
        resp = await client.post(
            "/api/upload",
            files={"file": ("rotated.png", buf.getvalue(), "image/png")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert (data["width"], data["height"]) == (2, 4)
        url = data["url"]
        try:
            with Image.open(_stored_path(url)) as stored:
                assert not stored.getexif()
                assert stored.size == (2, 4)
                assert stored.getpixel((0, 0)) == (0, 0, 0)
                assert stored.getpixel((1, 0)) == (255, 0, 0)
                assert stored.getpixel((0, 3)) == (0, 255, 255)
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_stored_jpeg_dropped_exif(self, client, auth_headers):
        """A JPEG with EXIF/GPS stores with the metadata stripped (privacy)."""
        jpeg_with_exif = _jpeg_with_exif()
        resp = await client.post(
            "/api/upload",
            files={"file": ("phone.jpg", jpeg_with_exif, "image/jpeg")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        url = resp.json()["url"]
        try:
            parts = url.split("/")
            stored = Path(upload_module.STATIC_DIR) / "uploads" / parts[-3] / parts[-2] / parts[-1]
            with Image.open(stored) as image:
                assert not image.getexif(), "EXIF metadata must be stripped at ingest"
                assert image.size == (8, 8)
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_never_larger_than_original(self, client, auth_headers):
        """Optimized output must not exceed the original's size (re-encode kept
        only if strictly smaller; otherwise the original bytes are stored)."""
        original = _jpeg_with_exif()
        resp = await client.post(
            "/api/upload",
            files={"file": ("phone.jpg", original, "image/jpeg")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        url = resp.json()["url"]
        try:
            parts = url.split("/")
            stored = Path(upload_module.STATIC_DIR) / "uploads" / parts[-3] / parts[-2] / parts[-1]
            assert stored.stat().st_size <= len(original)
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_gif_preserved_verbatim(self, client, auth_headers):
        """Animated GIFs are stored byte-identical (re-encoding risks frames)."""
        gif = _image_bytes("GIF")
        resp = await client.post(
            "/api/upload",
            files={"file": ("anim.gif", gif, "image/gif")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        url = resp.json()["url"]
        try:
            parts = url.split("/")
            stored = Path(upload_module.STATIC_DIR) / "uploads" / parts[-3] / parts[-2] / parts[-1]
            assert stored.read_bytes() == gif
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_webp_optimized(self, client, auth_headers):
        """WebP uploads re-encode in WebP (same format), still decodable."""
        resp = await client.post(
            "/api/upload",
            files={"file": ("img.webp", WEBP_BYTES, "image/webp")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        url = resp.json()["url"]
        try:
            parts = url.split("/")
            stored = Path(upload_module.STATIC_DIR) / "uploads" / parts[-3] / parts[-2] / parts[-1]
            assert stored.suffix == ".webp"
            with Image.open(stored) as image:
                image.load()
                assert image.size == (2, 2)
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_webp_transparency_preserved(self, client, auth_headers):
        """Transparent WebP must keep its alpha channel (alpha lives in the
        pixel data; the same-format re-encode must not flatten it)."""
        buf = BytesIO()
        transparent = Image.new("RGBA", (4, 4), (0, 0, 0, 0))  # fully transparent
        transparent.save(buf, format="WEBP")
        resp = await client.post(
            "/api/upload",
            files={"file": ("alpha.webp", buf.getvalue(), "image/webp")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        url = resp.json()["url"]
        try:
            parts = url.split("/")
            stored = Path(upload_module.STATIC_DIR) / "uploads" / parts[-3] / parts[-2] / parts[-1]
            with Image.open(stored) as image:
                image.load()
                # Pillow reports "RGBA" for an alpha-bearing WebP (not "RGB").
                assert "A" in image.mode, f"transparency lost: mode={image.mode}"
                alpha = image.getchannel("A").getextrema()
                assert max(alpha) == 0, f"alpha not preserved: {alpha}"
        finally:
            await _delete_file(client, auth_headers, url)

    def test_optimize_preserves_pixels_and_jpeg_rgb(self):
        """_optimize_image re-encodes a plain JPEG faithfully (mode stays RGB,
        opaque white pixels unchanged). The RGBA-composite branch cannot be
        reached by a real JPEG upload (magic bytes + JPEG's no-alpha format),
        so this guards the reachable default path."""
        from app.routers.upload import _optimize_image

        buf = BytesIO()
        Image.new("RGB", (4, 4), (255, 255, 255)).save(buf, format="JPEG", quality=95)
        optimized = _optimize_image(buf.getvalue(), "image/jpeg")
        with Image.open(BytesIO(optimized)) as image:
            assert image.mode == "RGB"
            assert image.convert("RGB").getpixel((1, 1)) == (255, 255, 255)


# ---------------------------------------------------------------------------
# Responsive WebP/AVIF derivatives (issue #137)
# ---------------------------------------------------------------------------


class TestImageDerivatives:
    @pytest.mark.parametrize(
        ("content_type", "ext", "fmt"),
        [
            ("image/png", "png", "PNG"),
            ("image/jpeg", "jpg", "JPEG"),
            ("image/webp", "webp", "WEBP"),
        ],
    )
    async def test_upload_generates_webp_and_avif_for_source_widths(self, client, auth_headers, content_type, ext, fmt):
        """JPEG/PNG/WebP uploads get 480/960 derivatives (source 1000px wide)."""
        source = _sized_image_bytes(1000, 500, fmt)
        response = await client.post(
            "/api/upload",
            files={"file": (f"photo.{ext}", source, content_type)},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["width"] == 1000
        assert data["height"] == 500
        assert data["url"].endswith(f".{ext}")
        assert len(data["derivatives"]) == 4
        assert {d["format"] for d in data["derivatives"]} == {"webp", "avif"}
        assert [d["width"] for d in data["derivatives"]] == [480, 480, 960, 960]
        assert sorted({d["width"] for d in data["derivatives"]}) == [480, 960]

        original = _stored_path(data["url"])
        assert original.is_file()
        for derivative in data["derivatives"]:
            path = _stored_path(derivative["url"])
            assert path.is_file()
            assert path.name == f"{original.stem}-w{derivative['width']}.{derivative['format']}"
            assert path != original
            assert derivative["height"] == round(500 * derivative["width"] / 1000)
            assert derivative["size"] == path.stat().st_size
            with Image.open(path) as image:
                assert image.size == (derivative["width"], derivative["height"])
                assert image.format == derivative["format"].upper()
        try:
            listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
            item = next(i for i in listing["items"] if i["url"] == data["url"])
            assert item["width"] == 1000 and item["height"] == 500
            assert item["derivatives"] == data["derivatives"]
            # Derivative files are metadata, never separate media-library rows.
            listed_urls = {i["url"] for i in listing["items"]}
            assert not (listed_urls & {d["url"] for d in data["derivatives"]})
        finally:
            await _delete_file(client, auth_headers, data["url"])

    async def test_upload_never_upscales_small_original(self, client, auth_headers):
        """A 600px source gets only the 480px targets, never 960/1600."""
        response = await client.post(
            "/api/upload",
            files={"file": ("small.png", _sized_image_bytes(600, 300), "image/png")},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert {d["width"] for d in data["derivatives"]} == {480}
        assert len(data["derivatives"]) == 2
        try:
            for derivative in data["derivatives"]:
                assert derivative["width"] <= 600
                with Image.open(_stored_path(derivative["url"])) as image:
                    assert image.width == 480
        finally:
            await _delete_file(client, auth_headers, data["url"])

    async def test_upload_too_narrow_has_no_derivatives(self, client, auth_headers):
        """A 400px-wide original is smaller than every responsive target."""
        response = await client.post(
            "/api/upload",
            files={"file": ("tiny-width.png", _sized_image_bytes(400, 200), "image/png")},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["derivatives"] == []
        try:
            assert _derivative_files_for(data["url"]) == []
        finally:
            await _delete_file(client, auth_headers, data["url"])

    async def test_upload_large_original_gets_1600_width(self, client, auth_headers):
        response = await client.post(
            "/api/upload",
            files={"file": ("large.png", _sized_image_bytes(2000, 1000), "image/png")},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert sorted({d["width"] for d in data["derivatives"]}) == [480, 960, 1600]
        assert len(data["derivatives"]) == 6
        try:
            for derivative in data["derivatives"]:
                assert derivative["format"] in {"webp", "avif"}
                with Image.open(_stored_path(derivative["url"])) as image:
                    assert image.width == derivative["width"]
        finally:
            await _delete_file(client, auth_headers, data["url"])

    @pytest.mark.parametrize(
        ("image_format", "content_type", "ext"),
        [
            ("GIF", "image/gif", "gif"),
            ("WEBP", "image/webp", "webp"),
        ],
    )
    async def test_animated_upload_keeps_original_without_derivatives(
        self, client, auth_headers, image_format, content_type, ext
    ):
        """Animated GIF/WebP stays byte-identical and uses the original fallback."""
        source = _animated_image_bytes(image_format)
        response = await client.post(
            "/api/upload",
            files={"file": (f"anim.{ext}", source, content_type)},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["derivatives"] == []
        try:
            original = _stored_path(data["url"])
            assert original.read_bytes() == source
            assert _derivative_files_for(data["url"]) == []
            with Image.open(original) as image:
                assert image.is_animated and image.n_frames == 2
        finally:
            await _delete_file(client, auth_headers, data["url"])

    async def test_derivative_encode_failure_keeps_upload_working(self, client, auth_headers, monkeypatch):
        """An encoder failure must not fail the upload or leave partial files."""
        from app.media import image_derivatives

        real_encode = image_derivatives._encode_image

        def flaky_encode(image, image_format):
            if image_format == "avif":
                raise RuntimeError("encoder unavailable")
            return real_encode(image, image_format)

        monkeypatch.setattr(image_derivatives, "_encode_image", flaky_encode)
        response = await client.post(
            "/api/upload",
            files={"file": ("encoding-fail.png", _sized_image_bytes(1000, 500), "image/png")},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert {d["format"] for d in data["derivatives"]} == {"webp"}
        try:
            original = _stored_path(data["url"])
            assert original.is_file()
            with Image.open(original) as image:
                image.load()
                assert image.size == (1000, 500)
            # No half-written AVIF or temp files remain beside the original.
            names = {p.name for p in original.parent.iterdir()}
            assert not any(name.endswith(".avif") or name.endswith(".tmp") for name in names)
        finally:
            await _delete_file(client, auth_headers, data["url"])

    async def test_single_delete_removes_original_and_derivatives(self, client, auth_headers):
        response = await client.post(
            "/api/upload",
            files={"file": ("delete.png", _sized_image_bytes(1000, 500), "image/png")},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        original = _stored_path(data["url"])
        derivatives = _derivative_files_for(data["url"])
        assert len(derivatives) == 4

        resp = await _delete_file(client, auth_headers, data["url"])
        assert resp.status_code == 204, resp.text
        assert not original.exists()
        assert all(not path.exists() for path in derivatives)
        assert not original.parent.exists() or not any(
            path.name.startswith(original.stem) for path in original.parent.iterdir()
        )

    async def test_batch_delete_removes_originals_and_derivatives(self, client, auth_headers):
        urls = []
        for _ in range(2):
            response = await client.post(
                "/api/upload",
                files={"file": ("batch.png", _sized_image_bytes(1000, 500), "image/png")},
                headers=auth_headers,
            )
            assert response.status_code == 200, response.text
            urls.append(response.json()["url"])
        originals = [_stored_path(url) for url in urls]
        derivatives = [_derivative_files_for(url) for url in urls]
        assert all(len(files) == 4 for files in derivatives)

        resp = await _batch_delete(client, auth_headers, urls)
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"deleted": 2}
        for original, files in zip(originals, derivatives, strict=True):
            assert not original.exists()
            assert all(not path.exists() for path in files)

    async def test_referenced_derivative_url_blocks_delete_and_cleanup(self, client, auth_headers, db_session):
        response = await client.post(
            "/api/upload",
            files={"file": ("derivative-ref.png", _sized_image_bytes(1000, 500), "image/png")},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        original = _stored_path(data["url"])
        derivatives = _derivative_files_for(data["url"])
        derivative_url = next(d["url"] for d in data["derivatives"] if d["width"] == 480 and d["format"] == "webp")
        db_session.add(
            models.Post(
                title="Embeds derivative URL",
                slug="embeds-derivative-url",
                content=f"![x]({derivative_url})",
                published=False,
            )
        )
        await db_session.commit()
        listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
        item = next(i for i in listing["items"] if i["url"] == data["url"])
        assert item["referenced"] is True
        single = await _delete_file(client, auth_headers, data["url"])
        assert single.status_code == 409, single.text
        batch = await _batch_delete(client, auth_headers, [data["url"]])
        assert batch.status_code == 409, batch.text
        cleanup = await client.post("/api/upload/files/cleanup-unreferenced", headers=auth_headers)
        assert cleanup.status_code == 200, cleanup.text
        assert original.exists()
        assert all(path.exists() for path in derivatives)

    async def test_template_body_reference_blocks_delete_and_cleanup(self, client, auth_headers, db_session):
        response = await client.post(
            "/api/upload",
            files={"file": ("template-ref.png", _sized_image_bytes(100, 50), "image/png")},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        url = response.json()["url"]
        original = _stored_path(url)
        db_session.add(models.PostTemplate(name="Template with image", body=f"![x]({url})"))
        await db_session.commit()

        listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
        item = next(i for i in listing["items"] if i["url"] == url)
        assert item["referenced"] is True
        assert any("Template with image" in p["title"] for p in item["referencing_posts"])

        single = await _delete_file(client, auth_headers, url)
        assert single.status_code == 409, single.text
        batch = await _batch_delete(client, auth_headers, [url])
        assert batch.status_code == 409, batch.text
        cleanup = await client.post("/api/upload/files/cleanup-unreferenced", headers=auth_headers)
        assert cleanup.status_code == 200, cleanup.text
        assert original.exists()

    async def test_referenced_upload_409_keeps_derivatives(self, client, auth_headers, db_session):
        response = await client.post(
            "/api/upload",
            files={"file": ("referenced.png", _sized_image_bytes(1000, 500), "image/png")},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        url = response.json()["url"]
        original = _stored_path(url)
        derivatives = _derivative_files_for(url)
        assert len(derivatives) == 4
        db_session.add(
            models.Post(
                title="Embeds derivatives source",
                slug="embeds-derivatives-source",
                content=f"![x]({url})",
                published=False,
            )
        )
        await db_session.commit()
        try:
            single = await _delete_file(client, auth_headers, url)
            assert single.status_code == 409, single.text
            batch = await _batch_delete(client, auth_headers, [url])
            assert batch.status_code == 409, batch.text
            assert original.exists()
            assert all(path.exists() for path in derivatives)
        finally:
            await _delete_file(client, auth_headers, url)


# ---------------------------------------------------------------------------
# Media library: GET /api/upload/files + DELETE.../files/{y}/{m}/{f}
# ---------------------------------------------------------------------------


async def _upload_and_get_url(client, auth_headers) -> str:
    """Upload a valid image and return its URL. Callers delete it via the API."""
    resp = await client.post(
        "/api/upload",
        files={"file": ("media.png", PNG_BYTES, "image/png")},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["url"]


async def _delete_file(client, auth_headers, url: str):
    """Delete a /static/uploads/Y/M/F url via the media API."""
    parts = url.split("/")
    year, month, filename = parts[-3], parts[-2], parts[-1]
    return await client.delete(f"/api/upload/files/{year}/{month}/{filename}", headers=auth_headers)


class TestMediaLibrary:
    """Admin media library: list, reference tracking, and reference-aware delete."""

    async def test_list_files_requires_auth(self, client):
        resp = await client.get("/api/upload/files")
        assert resp.status_code == 401

    async def test_list_after_upload_returns_entry(self, client, auth_headers):
        url = await _upload_and_get_url(client, auth_headers)
        try:
            resp = await client.get("/api/upload/files", headers=auth_headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["pagination"]["total"] >= 1
            found = [item for item in data["items"] if item["url"] == url]
            assert len(found) == 1, f"uploaded url {url} missing from listing: {data['items']}"
            item = found[0]
            assert item["referenced"] is False
            # The stored file is the optimized same-format re-encode,
            # never larger than the original PNG but not byte-identical to it.
            assert 0 < item["size"] <= len(PNG_BYTES)
            assert item["width"] == 2 and item["height"] == 2
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_list_editors_can_browse(self, client, editor_headers):
        """Editors (non-superuser admins) can use the media library too."""
        url = await _upload_and_get_url(client, editor_headers)
        try:
            resp = await client.get("/api/upload/files", headers=editor_headers)
            assert resp.status_code == 200
            assert any(item["url"] == url for item in resp.json()["items"])
        finally:
            await _delete_file(client, editor_headers, url)

    async def test_referenced_image_reported(self, client, auth_headers, db_session):
        url = await _upload_and_get_url(client, auth_headers)
        try:
            # A post embedding the image (markdown) makes it "referenced".
            post = models.Post(
                title="Uses upload",
                slug="uses-upload",
                content=f"![x]({url})",
                published=False,
            )
            db_session.add(post)
            await db_session.commit()

            resp = await client.get("/api/upload/files", headers=auth_headers)
            item = next(i for i in resp.json()["items"] if i["url"] == url)
            assert item["referenced"] is True
            assert [p["id"] for p in item["referencing_posts"]] == [post.id]
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_cover_image_reference_reported(self, client, auth_headers, db_session):
        url = await _upload_and_get_url(client, auth_headers)
        try:
            post = models.Post(
                title="Cover upload",
                slug="cover-upload",
                content="body",
                cover_image=url,
                published=False,
            )
            db_session.add(post)
            await db_session.commit()

            resp = await client.get("/api/upload/files", headers=auth_headers)
            item = next(i for i in resp.json()["items"] if i["url"] == url)
            assert item["referenced"] is True
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_delete_unreferenced_succeeds(self, client, auth_headers):
        url = await _upload_and_get_url(client, auth_headers)
        parts = url.split("/")
        year, month, filename = parts[-3], parts[-2], parts[-1]
        resp = await client.delete(f"/api/upload/files/{year}/{month}/{filename}", headers=auth_headers)
        assert resp.status_code == 204, resp.text
        # Gone from the listing and no longer on disk.
        listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
        assert all(item["url"] != url for item in listing["items"])
        assert not (Path(upload_module.STATIC_DIR) / "uploads" / year / month / filename).exists()

    async def test_delete_referenced_rejected(self, client, auth_headers, db_session):
        url = await _upload_and_get_url(client, auth_headers)
        try:
            post = models.Post(
                title="Ref post",
                slug="ref-post",
                content=f"![](/static/uploads{url.split('/static/uploads')[1]})",
                published=False,
            )
            db_session.add(post)
            await db_session.commit()
            resp = await _delete_file(client, auth_headers, url)
            assert resp.status_code == 409, resp.text
            assert "referenced by post" in resp.json()["error"]["message"]
            # Still present on disk after the refused delete.
            parts = url.split("/")
            assert (Path(upload_module.STATIC_DIR) / "uploads" / parts[-3] / parts[-2] / parts[-1]).exists()
        finally:
            await _delete_file(client, auth_headers, url)

    async def test_list_filename_search(self, client, auth_headers):
        """`q` narrows the listing to filename substrings (case-insensitive)."""
        a = await _upload_and_get_url(client, auth_headers)  # uuid1.png
        b = await _upload_and_get_url(client, auth_headers)  # uuid2.png
        try:
            # Search for an exact uuid (must hit exactly one).
            parts = a.split("/")
            needle = parts[-1][:10]
            resp = await client.get(f"/api/upload/files?q={needle}", headers=auth_headers)
            assert resp.status_code == 200
            assert [i["url"] for i in resp.json()["items"]] == [a]
            # No match -> empty list with total 0.
            resp = await client.get("/api/upload/files?q=zzzzzzzzzz", headers=auth_headers)
            assert resp.status_code == 200
            body = resp.json()
            assert body["items"] == [] and body["pagination"]["total"] == 0
            # Both .png uploads share the extension -> q=.png returns both.
            resp = await client.get("/api/upload/files?q=.png", headers=auth_headers)
            found = {i["url"] for i in resp.json()["items"]}
            assert {a, b}.issubset(found)
        finally:
            await _delete_file(client, auth_headers, a)
            await _delete_file(client, auth_headers, b)

    async def test_delete_requires_auth(self, client):
        resp = await client.delete("/api/upload/files/2026/07/00000000-0000-0000-0000-000000000000.png")
        assert resp.status_code == 401

    async def test_delete_invalid_path_rejected(self, client, auth_headers):
        # Path traversal / wrong shape must never reach the filesystem. The
        # `..` forms hit Starlette before routing (extra segments don't match
        # the 3-segment route) and 404; the wrong-shape forms reach the route
        # and are 400'd by the boundary regex. Either is a refusal.
        for bad in (
            "/api/upload/files/../../etc/passwd.png",
            "/api/upload/files/2026/07/../../passwd",
        ):
            resp = await client.delete(bad, headers=auth_headers)
            assert resp.status_code in (400, 404), f"{bad} -> {resp.status_code}"
        for bad in (
            "/api/upload/files/20/07/00000000-0000-0000-0000-000000000000.png",
            "/api/upload/files/2026/7/00000000-0000-0000-0000-000000000000.png",
            "/api/upload/files/2026/07/not-a-uuid.png",
            "/api/upload/files/2026/07/00000000-0000-0000-0000-000000000000.exe",
        ):
            resp = await client.delete(bad, headers=auth_headers)
            assert resp.status_code == 400, f"{bad} -> {resp.status_code}"

    async def test_delete_missing_file_404(self, client, auth_headers):
        resp = await client.delete(
            "/api/upload/files/2026/07/00000000-0000-0000-0000-000000000000.png",
            headers=auth_headers,
        )
        assert resp.status_code == 404

    async def test_list_orders_equal_mtime_files_by_name(self, client, auth_headers):
        """Two uploads landing in the same second (equal mtime) must still have a
        deterministic order — mtime-only sorting skipped/duplicated rows at page
        boundaries and flipped equal files between requests."""
        import os
        import time

        uploads_root = Path(upload_module.STATIC_DIR) / "uploads"
        month_dir = uploads_root / "2026" / "06"
        month_dir.mkdir(parents=True, exist_ok=True)
        now = int(time.time())
        files = []
        for name in ("alpha.png", "bravo.png", "charlie.png"):
            p = month_dir / name
            p.write_bytes(PNG_BYTES)
            os.utime(p, (now, now))  # identical mtimes
            files.append(p)
        try:
            resp = await client.get("/api/upload/files", headers=auth_headers)
            assert resp.status_code == 200
            names = [
                item["filename"] for item in resp.json()["items"] if item["url"].startswith("/static/uploads/2026/06/")
            ]
            # All three present (no skip/dup), newest-first by mtime then name desc.
            assert {"alpha.png", "bravo.png", "charlie.png"} <= set(names)
            expected = sorted(["alpha.png", "bravo.png", "charlie.png"], reverse=True)
            sub = [n for n in names if n in expected]
            assert sub == expected
        finally:
            for p in files:
                p.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Media library bulk delete: POST /api/upload/files/batch-delete
# ---------------------------------------------------------------------------


async def _batch_delete(client, auth_headers, urls: list[str]):
    return await client.post(
        "/api/upload/files/batch-delete",
        json={"urls": urls},
        headers=auth_headers,
    )


class TestMediaLibraryBulkDelete:
    """Batch delete: capped, shape-validated, fail-closed on references."""

    async def test_batch_delete_requires_auth(self, client):
        resp = await _batch_delete(client, {}, ["/static/uploads/2026/07/x.png"])
        assert resp.status_code == 401

    async def test_batch_delete_clean_batch(self, client, auth_headers):
        urls = [await _upload_and_get_url(client, auth_headers) for _ in range(3)]
        resp = await _batch_delete(client, auth_headers, urls)
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"deleted": 3}
        listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
        assert all(item["url"] not in urls for item in listing["items"])
        # Each file is gone from disk (month/year dirs are pruned when empty,
        # but the shared static dir may hold unrelated uploads from other runs,
        # so assert on the files themselves).
        for url in urls:
            parts = url.split("/")
            assert not (Path(upload_module.STATIC_DIR) / "uploads" / parts[-3] / parts[-2] / parts[-1]).exists()

    async def test_batch_delete_referenced_rejected_fail_closed(self, client, auth_headers, db_session):
        """Any referenced image blocks the WHOLE batch (nothing deleted)."""
        a = await _upload_and_get_url(client, auth_headers)
        b = await _upload_and_get_url(client, auth_headers)
        try:
            post = models.Post(
                title="Refs a",
                slug="refs-a",
                content=f"![x]({a})",
                published=False,
            )
            db_session.add(post)
            await db_session.commit()
            resp = await _batch_delete(client, auth_headers, [a, b])
            assert resp.status_code == 409, resp.text
            assert "referenced by post" in resp.json()["error"]["message"]
            # Neither file was deleted.
            listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
            assert {item["url"] for item in listing["items"]} >= {a, b}
        finally:
            await _delete_file(client, auth_headers, a)
            await _delete_file(client, auth_headers, b)

    async def test_batch_delete_invalid_path_rejected(self, client, auth_headers):
        resp = await _batch_delete(client, auth_headers, ["/static/uploads/etc/passwd.png"])
        assert resp.status_code == 400, resp.text
        resp = await _batch_delete(client, auth_headers, ["/static/uploads/2026/07/not-a-uuid.png"])
        assert resp.status_code == 400, resp.text

    async def test_batch_delete_missing_files_skipped(self, client, auth_headers):
        """Valid-shape but absent files are skipped, not errored (idempotent)."""
        present = await _upload_and_get_url(client, auth_headers)
        ghost = "/static/uploads/2026/07/00000000-0000-0000-0000-000000000999.png"
        resp = await _batch_delete(client, auth_headers, [present, ghost])
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"deleted": 1}
        listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
        assert all(item["url"] != present for item in listing["items"])

    async def test_batch_delete_empty_noop(self, client, auth_headers):
        resp = await _batch_delete(client, auth_headers, [])
        assert resp.status_code == 200
        assert resp.json() == {"deleted": 0}

    async def test_batch_delete_cap_enforced(self, client, auth_headers):
        urls = [f"/static/uploads/2026/07/{i:08d}-0000-0000-0000-000000000000.png" for i in range(51)]
        resp = await _batch_delete(client, auth_headers, urls)
        assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# Media library reference cache: the list render must not rescan
# every post body per request; a post write invalidates the cached map.
# ---------------------------------------------------------------------------


class TestMediaReferenceCache:
    async def test_reference_scan_runs_once_across_renders(self, client, auth_headers, monkeypatch):
        """Two list renders share ONE full-content scan — the second is a cache hit.

        Guard against regressing to the per-render _collect_upload_references
        pass (the pre behavior): every media render, search and page
        turn used to stream all post bodies. The uploads root must exist for the
        route to reach the reference computation at all.
        """
        from app.routers import upload as upload_module
        from app.services import media_library as media_library_service

        (upload_module.STATIC_DIR / "uploads").mkdir(parents=True, exist_ok=False)
        calls = 0
        original = media_library_service.collect_upload_references

        def counting_scan(db):
            nonlocal calls
            calls += 1
            return original(db)

        monkeypatch.setattr(media_library_service, "collect_upload_references", counting_scan)

        first = await client.get("/api/upload/files", headers=auth_headers)
        assert first.status_code == 200, first.text
        assert calls == 1
        second = await client.get("/api/upload/files", headers=auth_headers)
        assert second.status_code == 200, second.text
        assert calls == 1, "second render must be served from the reference cache"

    async def test_clear_posts_list_cache_drops_reference_map(self, client, auth_headers):
        """Every post write clears the reference map (wired through the shared
        clear_posts_list_cache, which all post create/update/delete paths call)."""
        from app.infra.cache import clear_posts_list_cache, upload_refs_cache
        from app.routers import upload as upload_module

        (upload_module.STATIC_DIR / "uploads").mkdir(parents=True, exist_ok=False)
        await client.get("/api/upload/files", headers=auth_headers)  # populates the map
        assert len(upload_refs_cache) > 0
        clear_posts_list_cache()
        assert len(upload_refs_cache) == 0

    async def test_post_write_reflected_on_next_render(self, client, auth_headers):
        """End-to-end: create a post embedding an image, then the next media
        render reports it referenced — the create invalidated the cached map."""
        url = await _upload_and_get_url(client, auth_headers)
        try:
            # Pre-warm the cache with a render showing the image unreferenced.
            render1 = (await client.get("/api/upload/files", headers=auth_headers)).json()
            assert next(i for i in render1["items"] if i["url"] == url)["referenced"] is False

            resp = await client.post(
                "/api/posts",
                json={
                    "title": "Embeds media",
                    "slug": "embeds-media",
                    "content": f"![inline]({url})",
                    "excerpt": "x",
                    "published": False,
                },
                headers=auth_headers,
            )
            assert resp.status_code == 201, resp.text

            render2 = (await client.get("/api/upload/files", headers=auth_headers)).json()
            item = next(i for i in render2["items"] if i["url"] == url)
            assert item["referenced"] is True, "post create must invalidate the ref map"
        finally:
            await _delete_file(client, auth_headers, url)


async def test_referencing_posts_matches_content_and_cover_only(db_session):
    """The targeted delete-guard probe finds a URL embedded
    in content OR cover_image, and ignores posts that reference neither —
    replacing the full _collect_upload_references regex pass over every body
    with a per-URL contains() probe on the delete paths."""
    from app.services.media_library import referencing_posts

    url = "/static/uploads/2026/07/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa.png"
    db_session.add_all(
        [
            models.Post(title="Inline", slug="inline", content=f"![alt]({url})", published=False),
            models.Post(title="Cover", slug="cover", content="no image", cover_image=url, published=False),
            models.Post(title="Clean", slug="clean", content="nothing here", published=False),
        ]
    )
    await db_session.commit()

    result = {title for _, title in await referencing_posts(db_session, url)}
    assert result == {"Inline", "Cover"}
    # A URL nothing references resolves to no rows, not a full scan answer.
    assert await referencing_posts(db_session, "/static/uploads/2026/07/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb.png") == []


async def test_comment_embedding_upload_blocks_delete_and_cleanup(client, auth_headers, db_session):
    """Comments are rendered markdown like posts; an embedded upload must be
    treated as referenced by listing, single/batch delete guards, and cleanup."""
    url = await _upload_and_get_url(client, auth_headers)
    post = models.Post(title="Commented post", slug="commented-upload-post", content="body", published=True)
    db_session.add(post)
    await db_session.flush()
    comment = models.Comment(
        post_id=post.id,
        nickname="Commenter",
        email="c@example.com",
        content=f"![comment image]({url})",
        is_approved=True,
    )
    db_session.add(comment)
    await db_session.commit()

    listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
    item = next(i for i in listing["items"] if i["url"] == url)
    assert item["referenced"] is True
    assert any("Comment by Commenter" in p["title"] for p in item["referencing_posts"])

    single = await _delete_file(client, auth_headers, url)
    assert single.status_code == 409, single.text
    assert "Comment by Commenter" in single.json()["error"]["message"]
    batch = await _batch_delete(client, auth_headers, [url])
    assert batch.status_code == 409, batch.text

    cleanup = await client.post("/api/upload/files/cleanup-unreferenced", headers=auth_headers)
    assert cleanup.status_code == 200, cleanup.text
    parts = url.split("/")
    assert (Path(upload_module.STATIC_DIR) / "uploads" / parts[-3] / parts[-2] / parts[-1]).exists()


async def test_referencing_posts_includes_page_content(client, auth_headers, db_session):
    """Pages embedding an upload must block media deletion just like posts."""
    url = await _upload_and_get_url(client, auth_headers)
    from app.services.media_library import referencing_posts, referencing_posts_batch

    page = models.Page(
        title="Uses upload page",
        slug="uses-upload-page",
        content=f"![page image]({url})",
        published=False,
    )
    db_session.add(page)
    await db_session.commit()

    assert "Uses upload page" in {title for _, title in await referencing_posts(db_session, url)}
    batch = await referencing_posts_batch(db_session, [url])
    assert "Uses upload page" in {title for _, title in batch[url]}

    resp = await _delete_file(client, auth_headers, url)
    assert resp.status_code == 409, resp.text
    assert "referenced by post" in resp.json()["error"]["message"]

    listing = (await client.get("/api/upload/files", headers=auth_headers)).json()
    item = next(i for i in listing["items"] if i["url"] == url)
    assert item["referenced"] is True


# ---------------------------------------------------------------------------
# Media storage/variant totals: per-item totals, available widths/formats,
# library-wide total, hidden/temp/unrelated-dir exclusion, reference status.
# ---------------------------------------------------------------------------


class TestMediaStorageTotals:
    async def test_item_and_library_storage_totals_include_originals_and_derivatives(self, client, auth_headers):
        """Per-item total = original + variants; library total sums all items
        and stays library-wide when search/pagination narrows the listing."""
        resp = await client.post(
            "/api/upload",
            files={"file": ("totals.png", _sized_image_bytes(1000, 500), "image/png")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        uploaded = resp.json()
        assert {d["width"] for d in uploaded["derivatives"]} == {480, 960}
        original_size = _stored_path(uploaded["url"]).stat().st_size
        expected_total = original_size + sum(d["size"] for d in uploaded["derivatives"])

        listing = await client.get("/api/upload/files", headers=auth_headers)
        assert listing.status_code == 200, listing.text
        body = listing.json()
        item = next(i for i in body["items"] if i["url"] == uploaded["url"])
        assert item["total_size"] == expected_total
        assert item["size"] + sum(d["size"] for d in item["derivatives"]) == item["total_size"]
        assert item["available_widths"] == [480, 960]
        assert item["available_formats"] == ["avif", "webp"]
        assert body["total_storage_bytes"] == expected_total

        # Narrowed search returns no items/pagination but still the whole
        # library's storage total.
        narrowed = (await client.get("/api/upload/files?q=zzzz-no-such-file", headers=auth_headers)).json()
        assert narrowed["items"] == []
        assert narrowed["pagination"]["total"] == 0
        assert narrowed["total_storage_bytes"] == expected_total

        # Pagination does not shrink the library-wide total either.
        paged = (await client.get("/api/upload/files?page=1&page_size=1", headers=auth_headers)).json()
        assert paged["total_storage_bytes"] == expected_total

    async def test_item_without_derivatives_reports_zero_variants_and_total_equals_original(self, client, auth_headers):
        resp = await client.post(
            "/api/upload",
            files={"file": ("small.png", _sized_image_bytes(400, 200), "image/png")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        uploaded = resp.json()
        assert uploaded["derivatives"] == []
        body = (await client.get("/api/upload/files", headers=auth_headers)).json()
        item = next(i for i in body["items"] if i["url"] == uploaded["url"])
        assert item["derivatives"] == []
        assert item["available_widths"] == []
        assert item["available_formats"] == []
        assert item["total_size"] == item["size"]
        assert body["total_storage_bytes"] == item["size"]

    async def test_library_total_ignores_temp_files_unrelated_dirs_and_keeps_reference_status(
        self, client, auth_headers, db_session
    ):
        """The storage walk stays inside static/uploads/YYYY/MM, skips hidden
        temp writes and unrelated trees (avatars/scratch), and reference status
        still comes from the cached post scan."""
        uploads_root = Path(upload_module.STATIC_DIR) / "uploads"
        static_root = Path(upload_module.STATIC_DIR)
        month_dir = uploads_root / "2026" / "06"
        month_dir.mkdir(parents=True, exist_ok=True)
        # Unrelated trees/directories that must never contribute to totals.
        (uploads_root / "scratch").mkdir(parents=True, exist_ok=True)
        (uploads_root / "scratch" / "ignored.png").write_bytes(b"x" * 4096)
        (uploads_root / "2026" / "junk").mkdir(parents=True, exist_ok=True)
        (uploads_root / "2026" / "junk" / "ignored.png").write_bytes(b"x" * 2048)
        (static_root / "avatars").mkdir(parents=True, exist_ok=True)
        (static_root / "avatars" / "face.png").write_bytes(b"x" * 8192)
        # Hidden temp files in the upload month (atomic derivative writes and
        # partial uploads) must not be listed or counted.
        (month_dir / ".upload.tmp").write_bytes(b"x" * 1024)
        (month_dir / ".orphan-w480.webp.tmp").write_bytes(b"x" * 1024)
        (month_dir / ".hidden-w480.webp").write_bytes(b"x" * 1024)

        resp = await client.post(
            "/api/upload",
            files={"file": ("real.png", _sized_image_bytes(1000, 500), "image/png")},
            headers=auth_headers,
        )
        assert resp.status_code == 200, resp.text
        uploaded = resp.json()
        original_size = _stored_path(uploaded["url"]).stat().st_size
        expected_total = original_size + sum(d["size"] for d in uploaded["derivatives"])
        # Sanity: the hidden derivative-looking file is not part of the item.
        assert all("/.hidden" not in d["url"] for d in uploaded["derivatives"])

        post = models.Post(
            title="References real upload",
            slug="references-real-upload",
            content=f"![x]({uploaded['url']})",
            published=False,
        )
        db_session.add(post)
        await db_session.commit()

        body = (await client.get("/api/upload/files", headers=auth_headers)).json()
        assert body["total_storage_bytes"] == expected_total
        assert [i["url"] for i in body["items"]] == [uploaded["url"]]
        item = body["items"][0]
        assert item["referenced"] is True
        assert [p["id"] for p in item["referencing_posts"]] == [post.id]
        assert item["total_size"] == expected_total
        assert item["available_widths"] == [480, 960]
        assert item["available_formats"] == ["avif", "webp"]

    async def test_corrupt_original_missing_dimensions_still_lists_and_totals(self, client, auth_headers):
        """Unreadable image metadata degrades cleanly: null dims, no variants,
        original bytes still counted in its total and the library total."""
        month_dir = Path(upload_module.STATIC_DIR) / "uploads" / "2026" / "07"
        month_dir.mkdir(parents=True, exist_ok=True)
        original = month_dir / "broken.png"
        original.write_bytes(b"\x89PNG\r\n\x1a\nnot-really-an-image")
        (month_dir / "broken-w480.webp").write_bytes(b"variant-bytes")

        body = (await client.get("/api/upload/files", headers=auth_headers)).json()
        item = next(i for i in body["items"] if i["filename"] == "broken.png")
        assert item["width"] is None and item["height"] is None
        assert item["available_widths"] == [480]
        assert item["available_formats"] == ["webp"]
        assert item["total_size"] == original.stat().st_size + len(b"variant-bytes")
        assert body["total_storage_bytes"] == item["total_size"]
