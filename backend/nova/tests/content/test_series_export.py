"""Series public Markdown + EPUB export contract tests."""

from __future__ import annotations

import io
import zipfile
from xml.etree import ElementTree

NS = {
    "opf": "http://www.idpf.org/2007/opf",
    "dc": "http://purl.org/dc/elements/1.1/",
    "xhtml": "http://www.w3.org/1999/xhtml",
    "container": "urn:oasis:names:tc:opendocument:xmlns:container",
    "epub": "http://www.idpf.org/2007/ops",
}


async def _create_series(client, auth_headers, slug="export-series"):
    resp = await client.post(
        "/api/series",
        json={
            "title": "Export Series",
            "slug": slug,
            "description": "A series for export.",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _create_post(
    client,
    auth_headers,
    *,
    title,
    slug,
    series_id,
    order,
    content="# Section\n\nBody text.",
    language="zh",
    published=True,
    publish_at=None,
):
    payload = {
        "title": title,
        "slug": slug,
        "content": content,
        "excerpt": f"Excerpt for {title}",
        "published": published,
        "series_id": series_id,
        "series_order": order,
        "language": language,
    }
    if publish_at is not None:
        payload["publish_at"] = publish_at
    resp = await client.post("/api/posts", json=payload, headers=auth_headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_series_markdown_export_orders_visible_posts_and_supports_etag(client, auth_headers):
    series = await _create_series(client, auth_headers)
    await _create_post(
        client,
        auth_headers,
        title="First Part",
        slug="export-first",
        series_id=series["id"],
        order=2,
        content="## Inner\n\nFirst body.",
    )
    await _create_post(
        client,
        auth_headers,
        title="Second Part",
        slug="export-second",
        series_id=series["id"],
        order=1,
        content="Second body with [link](https://example.com).",
    )
    await _create_post(
        client,
        auth_headers,
        title="Draft Part",
        slug="export-draft",
        series_id=series["id"],
        order=0,
        published=False,
    )
    await _create_post(
        client,
        auth_headers,
        title="Future Part",
        slug="export-future",
        series_id=series["id"],
        order=0,
        publish_at="2099-01-01T00:00:00Z",
    )

    resp = await client.get(f"/api/series/{series['slug']}/markdown")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/markdown")
    assert resp.headers["content-disposition"] == 'attachment; filename="export-series.md"'
    body = resp.text
    assert body.startswith("# Export Series\n\nA series for export.")
    assert body.index("## 1. Second Part") < body.index("## 2. First Part")
    assert "Second body with [link]" in body
    assert "## Inner" in body
    assert "Draft Part" not in body
    assert "Future Part" not in body

    etag = resp.headers["etag"]
    assert etag
    cached = await client.get(
        f"/api/series/{series['slug']}/markdown",
        headers={"If-None-Match": etag},
    )
    assert cached.status_code == 304
    assert cached.headers["etag"] == etag


async def test_series_markdown_export_language_filter_and_errors(client, auth_headers):
    series = await _create_series(client, auth_headers, slug="lang-export")
    await _create_post(
        client,
        auth_headers,
        title="中文篇",
        slug="lang-zh",
        series_id=series["id"],
        order=1,
        language="zh",
    )
    await _create_post(
        client,
        auth_headers,
        title="English Part",
        slug="lang-en",
        series_id=series["id"],
        order=2,
        language="en",
    )
    only_en = await client.get(f"/api/series/{series['slug']}/markdown?language=en")
    assert only_en.status_code == 200
    assert "English Part" in only_en.text
    assert "中文篇" not in only_en.text
    # No visible posts for the filter -> 404 rather than an empty attachment.
    other = await client.get(f"/api/series/{series['slug']}/markdown?language=zh")
    assert other.status_code == 200
    # A series with no visible posts at all is 404.
    empty = await _create_series(client, auth_headers, slug="empty-export")
    assert (await client.get(f"/api/series/{empty['slug']}/markdown")).status_code == 404
    assert (await client.get("/api/series/missing-series/markdown")).status_code == 404
    assert (await client.get(f"/api/series/{series['slug']}/markdown?language=fr")).status_code == 422


async def test_series_markdown_export_redirects_old_slug(client, auth_headers):
    series = await _create_series(client, auth_headers, slug="before-rename")
    await _create_post(
        client,
        auth_headers,
        title="Part",
        slug="rename-part",
        series_id=series["id"],
        order=1,
    )
    renamed = await client.put(
        f"/api/series/{series['id']}",
        json={"title": "Renamed", "slug": "after-rename", "description": "x"},
        headers=auth_headers,
    )
    assert renamed.status_code == 200
    resp = await client.get("/api/series/before-rename/markdown")
    assert resp.status_code == 404
    assert resp.headers["x-redirect-to"] == "/series/after-rename.md"


async def test_series_epub_is_well_formed_sanitized_and_deterministic(client, auth_headers):
    series = await _create_series(client, auth_headers, slug="epub-series")
    await _create_post(
        client,
        auth_headers,
        title="Part <One>",
        slug="epub-one",
        series_id=series["id"],
        order=1,
        language="zh",
        content=(
            "## Heading\n\n"
            "Hello **EPUB** with [safe](https://example.com) and "
            "[bad](javascript:alert(1)).\n\n"
            "<script>window.evil=1</script>\n\n"
            "![Diagram](/static/uploads/diagram.png)"
        ),
    )
    await _create_post(
        client,
        auth_headers,
        title="English Part",
        slug="epub-two",
        series_id=series["id"],
        order=2,
        language="en",
    )

    resp = await client.get(f"/api/series/{series['slug']}/epub?language=zh")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/epub+zip"
    assert resp.headers["content-disposition"] == 'attachment; filename="epub-series.epub"'
    etag = resp.headers["etag"]
    assert etag

    again = await client.get(f"/api/series/{series['slug']}/epub?language=zh")
    assert again.status_code == 200
    assert again.headers["etag"] == etag
    assert again.content == resp.content
    cached = await client.get(
        f"/api/series/{series['slug']}/epub?language=zh",
        headers={"If-None-Match": etag},
    )
    assert cached.status_code == 304

    with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
        infos = archive.infolist()
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED
        assert archive.read("mimetype") == b"application/epub+zip"
        names = set(archive.namelist())
        assert "META-INF/container.xml" in names
        assert "OEBPS/content.opf" in names
        assert "OEBPS/nav.xhtml" in names
        assert "OEBPS/chapter-001.xhtml" in names
        assert "OEBPS/chapter-002.xhtml" not in names

        container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
        rootfile = container.find("container:rootfiles/container:rootfile", NS)
        assert rootfile is not None
        assert rootfile.attrib["full-path"] == "OEBPS/content.opf"

        opf = ElementTree.fromstring(archive.read("OEBPS/content.opf"))
        assert opf.findtext("opf:metadata/dc:title", namespaces=NS) == "Export Series"
        assert opf.findtext("opf:metadata/dc:language", namespaces=NS) == "zh"
        assert opf.find("opf:metadata/dc:identifier", NS).attrib["id"] == "book-id"  # type: ignore[union-attr]
        manifest_items = opf.findall("opf:manifest/opf:item", NS)
        assert {item.attrib["id"] for item in manifest_items} == {"nav", "css", "chapter-001"}
        spine_items = opf.findall("opf:spine/opf:itemref", NS)
        assert [item.attrib["idref"] for item in spine_items] == ["chapter-001"]

        nav = ElementTree.fromstring(archive.read("OEBPS/nav.xhtml"))
        links = nav.findall(".//xhtml:nav/xhtml:ol/xhtml:li/xhtml:a", NS)
        assert [link.attrib["href"] for link in links] == ["chapter-001.xhtml"]
        assert links[0].text == "Part <One>"

        chapter = ElementTree.fromstring(archive.read("OEBPS/chapter-001.xhtml"))
        chapter_text = "".join(chapter.itertext())
        assert "Hello EPUB" in chapter_text
        assert "window.evil" in chapter_text  # script tag stripped, text inert
        chapter_xml = archive.read("OEBPS/chapter-001.xhtml").decode("utf-8")
        assert "<script" not in chapter_xml.lower()
        assert "javascript:" not in chapter_xml.lower()
        assert "http://localhost:3000/static/uploads/diagram.png" in chapter_xml
        assert "Part &lt;One&gt;" in chapter_xml


async def test_series_epub_preserves_astral_text_and_valueless_attributes(client, auth_headers):
    series = await client.post(
        "/api/series",
        json={
            "title": "Emoji 🚀 Series",
            "slug": "epub-emoji",
            "description": "Series description 🎉",
        },
        headers=auth_headers,
    )
    assert series.status_code == 201, series.text
    await _create_post(
        client,
        auth_headers,
        title="Chapter 🚀",
        slug="epub-emoji-chapter",
        series_id=series.json()["id"],
        order=1,
        content="# Heading 🚀\n\nBody 🚀 <a title>link</a> <img src>",
    )
    resp = await client.get("/api/series/epub-emoji/epub")
    assert resp.status_code == 200, resp.text
    with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
        opf = archive.read("OEBPS/content.opf").decode("utf-8")
        nav = archive.read("OEBPS/nav.xhtml").decode("utf-8")
        chapter_xml = archive.read("OEBPS/chapter-001.xhtml").decode("utf-8")
    assert "Emoji 🚀 Series" in opf
    assert "Series description 🎉" in opf
    assert "Chapter 🚀" in nav
    assert "Heading 🚀" in chapter_xml
    assert "Body 🚀" in chapter_xml
    assert '<a title="">link</a>' in chapter_xml
    assert '<img src=""/>' in chapter_xml
    ElementTree.fromstring(chapter_xml)


async def test_series_epub_language_and_redirect_errors(client, auth_headers):
    series = await _create_series(client, auth_headers, slug="epub-lang")
    await _create_post(
        client,
        auth_headers,
        title="Zh Part",
        slug="epub-lang-zh",
        series_id=series["id"],
        order=1,
        language="zh",
    )
    await _create_post(
        client,
        auth_headers,
        title="En Part",
        slug="epub-lang-en",
        series_id=series["id"],
        order=2,
        language="en",
    )
    en = await client.get(f"/api/series/{series['slug']}/epub?language=en")
    assert en.status_code == 200
    with zipfile.ZipFile(io.BytesIO(en.content)) as archive:
        assert "OEBPS/chapter-001.xhtml" in archive.namelist()
        assert "OEBPS/chapter-002.xhtml" not in archive.namelist()
        chapter = archive.read("OEBPS/chapter-001.xhtml").decode("utf-8")
        assert "En Part" in chapter
        assert "Zh Part" not in chapter

    empty = await _create_series(client, auth_headers, slug="epub-empty")
    assert (await client.get(f"/api/series/{empty['slug']}/epub")).status_code == 404
    assert (await client.get("/api/series/nope/epub")).status_code == 404
    assert (await client.get(f"/api/series/{series['slug']}/epub?language=fr")).status_code == 422

    renamed = await client.put(
        f"/api/series/{series['id']}",
        json={"title": "Export Renamed", "slug": "epub-renamed", "description": "x"},
        headers=auth_headers,
    )
    assert renamed.status_code == 200
    old = await client.get(f"/api/series/{series['slug']}/epub")
    assert old.status_code == 404
    assert old.headers["x-redirect-to"] == "/series/epub-renamed.epub"
