"""Public series exports: combined Markdown and minimal valid EPUB 3.

Both exporters receive only publicly-visible, ordered posts from the series
router. EPUB chapters use the shared sanitized Markdown renderer (XHTML mode);
images remain linked via absolute site URLs instead of being fetched/packed
(no outbound network work on export). ZIP metadata is deterministic so the
strong ETag stays stable while the series content is unchanged.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence
from datetime import UTC, datetime
from xml.sax.saxutils import escape as _xml_escape

from app import models
from app.services.content_html import render_content_html

_ZIP_TIMESTAMP = (2020, 1, 1, 0, 0, 0)

_EPUB_STYLE = """\
body { font-family: serif; line-height: 1.7; margin: 1.5em; }
h1, h2, h3 { line-height: 1.25; }
pre { white-space: pre-wrap; word-break: break-word; background: #f4f4f4; padding: 0.75em; }
code { font-family: monospace; }
blockquote { border-left: 3px solid #ccc; margin-left: 0; padding-left: 1em; color: #555; }
img { max-width: 100%; height: auto; }
table { border-collapse: collapse; width: 100%; }
th, td { border: 1px solid #ccc; padding: 0.35em 0.5em; }
.excerpt { color: #555; font-style: italic; }
"""


def _xml_text(value: str) -> str:
    """Strip XML 1.0-forbidden characters."""
    return "".join(
        ch
        for ch in value
        if ch in "\t\n\r" or 0x20 <= ord(ch) <= 0xD7FF or 0xE000 <= ord(ch) <= 0xFFFD or 0x10000 <= ord(ch) <= 0x10FFFF
    )


def _escape(value: str) -> str:
    return _xml_escape(_xml_text(value), {'"': "&quot;"})


def _iso_utc(value: datetime | None) -> str:
    if value is None:
        return "1970-01-01T00:00:00Z"
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _series_language(language: str | None, posts: Sequence[models.Post]) -> str:
    if language:
        return language
    for post in posts:
        if getattr(post, "language", None):
            return post.language
    return "zh"


def _modified_timestamp(posts: Sequence[models.Post]) -> str:
    timestamps = [
        value for post in posts for value in (post.updated_at, post.publish_at, post.created_at) if value is not None
    ]
    return _iso_utc(max(timestamps) if timestamps else None)


def render_series_markdown(series: models.Series, posts: Sequence[models.Post]) -> str:
    """Combine visible posts in series order into one Markdown document."""
    parts = [f"# {series.title}"]
    if series.description:
        parts.append(series.description.strip())
    for index, post in enumerate(posts, start=1):
        parts.append(f"## {index}. {post.title}")
        if post.excerpt:
            parts.append(f"> {post.excerpt.strip()}")
        parts.append((post.content or "").strip())
    return "\n\n".join(parts).rstrip() + "\n"


def _chapter_xhtml(
    post: models.Post,
    fallback_language: str,
    site_url: str,
) -> str:
    title = _escape(post.title)
    lang = _escape(getattr(post, "language", None) or fallback_language)
    excerpt = f'<p class="excerpt">{_escape(post.excerpt)}</p>' if post.excerpt else ""
    body = render_content_html(post.content or "", site_url, xhtml=True)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{lang}" lang="{lang}">\n'
        f'<head><meta charset="utf-8"/><title>{title}</title>'
        '<link rel="stylesheet" type="text/css" href="style.css"/></head>\n'
        f'<body><article><h1>{title}</h1>{excerpt}<div class="content">{body}</div></article></body>\n'
        "</html>\n"
    )


def _nav_xhtml(series: models.Series, posts: Sequence[models.Post], language: str) -> str:
    entries = "".join(
        f'<li><a href="chapter-{index:03d}.xhtml">{_escape(post.title)}</a></li>'
        for index, post in enumerate(posts, start=1)
    )
    title = _escape(series.title)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        f'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{_escape(language)}">\n'
        f'<head><meta charset="utf-8"/><title>{title}</title></head>\n'
        "<body>"
        '<nav epub:type="toc" id="toc">'
        f"<h1>{title}</h1><ol>{entries}</ol>"
        "</nav></body>\n"
        "</html>\n"
    )


def _content_opf(
    series: models.Series,
    posts: Sequence[models.Post],
    *,
    language: str,
    site_title: str,
) -> str:
    identifier = _escape(f"urn:x-blog:series:{series.slug}:{language}")
    manifest_chapters = "".join(
        f'<item id="chapter-{index:03d}" href="chapter-{index:03d}.xhtml" media-type="application/xhtml+xml"/>'
        for index in range(1, len(posts) + 1)
    )
    spine = "".join(f'<itemref idref="chapter-{index:03d}"/>' for index in range(1, len(posts) + 1))
    description = f"<dc:description>{_escape(series.description)}</dc:description>\n    " if series.description else ""
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="book-id">{identifier}</dc:identifier>\n'
        f"    <dc:title>{_escape(series.title)}</dc:title>\n"
        f"    {description}"
        f"<dc:language>{_escape(language)}</dc:language>\n"
        f"    <dc:creator>{_escape(site_title)}</dc:creator>\n"
        f'    <meta property="dcterms:modified">{_modified_timestamp(posts)}</meta>\n'
        "  </metadata>\n"
        "  <manifest>\n"
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>\n'
        '    <item id="css" href="style.css" media-type="text/css"/>\n'
        f"    {manifest_chapters}\n"
        "  </manifest>\n"
        f"  <spine>\n    {spine}\n  </spine>\n"
        "</package>\n"
    )


def _add_zip_entry(
    archive: zipfile.ZipFile,
    name: str,
    data: str | bytes,
    *,
    compress_type: int = zipfile.ZIP_DEFLATED,
) -> None:
    info = zipfile.ZipInfo(name, date_time=_ZIP_TIMESTAMP)
    info.compress_type = compress_type
    info.external_attr = 0o644 << 16
    archive.writestr(info, data)


def render_series_epub(
    series: models.Series,
    posts: Sequence[models.Post],
    *,
    language: str | None = None,
    site_url: str = "",
    site_title: str = "X-Blog",
) -> bytes:
    """Build a minimal, deterministic EPUB 3 archive for a series."""
    book_language = _series_language(language, posts)
    container = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        _add_zip_entry(
            archive,
            "mimetype",
            b"application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        _add_zip_entry(archive, "META-INF/container.xml", container)
        _add_zip_entry(
            archive,
            "OEBPS/content.opf",
            _content_opf(series, posts, language=book_language, site_title=site_title),
        )
        _add_zip_entry(archive, "OEBPS/nav.xhtml", _nav_xhtml(series, posts, book_language))
        _add_zip_entry(archive, "OEBPS/style.css", _EPUB_STYLE)
        for index, post in enumerate(posts, start=1):
            _add_zip_entry(
                archive,
                f"OEBPS/chapter-{index:03d}.xhtml",
                _chapter_xhtml(post, book_language, site_url),
            )
    return buffer.getvalue()
