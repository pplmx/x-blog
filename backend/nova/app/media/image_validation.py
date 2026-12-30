"""Shared image validation/optimization for uploaders (admin + reader avatar).

Both the admin media upload (/api/upload) and the reader avatar
(POST /api/reader/me/avatar) accept a user-supplied image and
must apply identical, defense-in-depth checks before storing bytes: content-type
whitelist, size cap, magic-byte verification (the client-controlled
Content-Type header is never trusted), a full Pillow decode (proves the file is
really an image, rejecting truncated/corrupt/polyglot uploads), and a same-format
re-encode that shrinks the file and strips EXIF/GPS metadata.

Living here rather than in either router keeps the (identical) security surface
in one file, so a fix to an upload bug can't diverge between the two entry
points.
"""

from __future__ import annotations

import warnings
from io import BytesIO

from PIL import Image, ImageOps

# Allowed image content types.
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}

# Map content types to file extensions.
ALLOWED_TYPES_MAP = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
}

ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "gif", "webp"}
_PIL_FORMATS = ("JPEG", "PNG", "GIF", "WEBP")

MAX_SIZE = 5 * 1024 * 1024  # 5MB

# Cap how many pixels Pillow will decode, well below its default (~178MP) bomb
# threshold: a small file can still declare a huge pixel grid, and decoding it
# is exactly the memory-spike an upload must not trigger. An image above this
# cap is rejected as invalid (HTTP 400), never decoded.
MAX_IMAGE_PIXELS = 40_000_000  # ~8000x5000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

# Magic bytes for each allowed image type — the Content-Type header alone is
# client-controlled and must not be trusted (issue #20).
_MAGIC_BYTES = {
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/gif": (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",),  # + "WEBP" at offset 8
}


def has_matching_magic_bytes(content: bytes, content_type: str) -> bool:
    """Check the file header matches the declared Content-Type."""
    signatures = _MAGIC_BYTES.get(content_type, ())
    if not signatures:
        return False
    if not content:
        return False
    if content_type == "image/webp":
        # WebP container: RIFF header + WEBP tag at bytes 8..12
        return content[:4] == b"RIFF" and len(content) >= 12 and content[8:12] == b"WEBP"
    return content.startswith(signatures)


def verify_image_decodes(contents: bytes) -> None:
    """Raise if the bytes are not a fully decodable image of an allowed type.

    Magic bytes only prove the header; Pillow decoding proves the file is a
    real, well-formed image (rejects truncated/corrupt/polyglot uploads that
    would otherwise be stored and break rendering).
    """
    try:
        with warnings.catch_warnings():
            # Pillow warns above MAX_IMAGE_PIXELS and only raises above 2x that
            # limit; promote the warning to an error so the advertised 40 MP cap
            # is real instead of silently decoding up to 80 MP.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(contents), formats=_PIL_FORMATS) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise ValueError
                image.load()
    except Image.DecompressionBombError, Image.DecompressionBombWarning:
        # A small file declaring a huge pixel grid: reject it rather than
        # decoding the bomb. DecompressionBombError is NOT an OSError subclass.
        raise ValueError from None


def _strip_webp_metadata(image_bytes: bytes) -> bytes:
    """Remove EXIF/XMP WebP chunks losslessly (used for animated WebP).

    Animated WebP cannot go through the single-frame re-encode without
    flattening frames, but its RIFF container lets us drop the metadata chunks
    and clear the corresponding VP8X flags while leaving image/frame chunks
    byte-identical.
    """
    if len(image_bytes) < 12 or image_bytes[:4] != b"RIFF" or image_bytes[8:12] != b"WEBP":
        return image_bytes
    chunks: list[tuple[bytes, bytearray]] = []
    removed = False
    pos = 12
    while pos + 8 <= len(image_bytes):
        fourcc = image_bytes[pos : pos + 4]
        size = int.from_bytes(image_bytes[pos + 4 : pos + 8], "little")
        end = pos + 8 + size
        next_pos = end + (size & 1)
        if end > len(image_bytes) or next_pos > len(image_bytes):
            return image_bytes
        chunk = bytearray(image_bytes[pos:next_pos])
        if fourcc in {b"EXIF", b"XMP "}:
            removed = True
        else:
            chunks.append((fourcc, chunk))
        pos = next_pos
    if pos != len(image_bytes) or not removed:
        return image_bytes
    for fourcc, chunk in chunks:
        if fourcc == b"VP8X" and len(chunk) >= 9:
            # VP8X feature flags: bit 3 = EXIF, bit 2 = XMP.
            chunk[8] &= ~0x0C
    body = b"WEBP" + b"".join(chunk for _fourcc, chunk in chunks)
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def optimize_image(image_bytes: bytes, content_type: str) -> bytes:
    """Re-encode an already-validated image in its own format to shrink it.

    Same-format re-encode keeps the URL/extension (and thus every existing
    /static/uploads/... reference and the media library's filename contract)
    unchanged while dropping EXIF/GPS metadata — Pillow only preserves EXIF
    when it is explicitly passed to save().

    Guarantees:
    - never-larger: the optimized result is kept only if it is strictly smaller
      than the input, otherwise the original bytes win — except when the input
      carries EXIF metadata, where the metadata-free re-encode wins even if
      larger so GPS/EXIF cannot leak;
    - orientation: EXIF orientation is baked into pixels before stripping;
    - never-rejects: any re-encode error falls back to the original bytes (the
      upload was already validated); GIF/animated images are preserved as-is
      because re-encoding animated frames risks corruption for marginal gains.
    """
    if content_type == "image/gif":
        return image_bytes

    quality = 85 if content_type in {"image/jpeg", "image/webp"} else None
    has_exif = False
    try:
        out = BytesIO()
        with Image.open(BytesIO(image_bytes), formats=_PIL_FORMATS) as image:
            if getattr(image, "is_animated", False):
                # Animated WebP (and APNG) must keep every frame: the
                # single-frame re-encode below would flatten it. Strip WebP
                # metadata chunks losslessly, else preserve the original bytes.
                if content_type == "image/webp":
                    return _strip_webp_metadata(image_bytes)
                return image_bytes
            has_exif = bool(image.info.get("exif") or image.getexif())
            image.load()  # ensure pixel data is available before re-encode
            # Bake EXIF orientation into pixels before the metadata-stripping
            # re-encode: otherwise phone photos display sideways/upside-down
            # once the orientation tag is dropped.
            image = ImageOps.exif_transpose(image)
            # JPEG has no alpha channel: any transparency must be flattened (to
            # a white background, not black) or the re-encode would silently
            # ruin the image. WebP does support alpha, so RGBA/LA/P images keep
            # their transparency unchanged.
            if content_type == "image/jpeg":
                if image.mode in {"RGBA", "LA", "P", "PA"}:
                    rgba = image.convert("RGBA")
                    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                    background.alpha_composite(rgba)
                    image = background.convert("RGB")
                else:
                    image = image.convert("RGB")
            save_kwargs: dict[str, int | bool] = {"optimize": True}
            if quality is not None:
                save_kwargs["quality"] = quality
            if content_type == "image/webp":
                save_kwargs["method"] = 6
            if content_type == "image/jpeg":
                save_kwargs["progressive"] = True
            fmt = content_type.rsplit("/", 1)[-1].upper()
            image.save(out, format=fmt, **save_kwargs)
        optimized = out.getvalue()
    except Exception:  # noqa: BLE001 — never turn a valid upload into a failure
        return image_bytes
    if has_exif:
        return optimized
    return optimized if len(optimized) < len(image_bytes) else image_bytes
