"""Responsive image metadata on rendered-content read payloads (issue #138)."""

from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app.routers import upload as upload_module

pytestmark = pytest.mark.usefixtures("isolated_upload_dir")


def _sized_png(width: int, height: int) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), (40, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


async def _upload(client, auth_headers, *, width: int, height: int) -> dict:
    response = await client.post(
        "/api/upload",
        files={"file": ("photo.png", _sized_png(width, height), "image/png")},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _stored_path(url: str) -> Path:
    parts = url.split("/")
    return Path(upload_module.STATIC_DIR) / "uploads" / parts[-3] / parts[-2] / parts[-1]


async def _create_post(client, auth_headers, *, slug: str, content: str, published: bool = True) -> dict:
    response = await client.post(
        "/api/posts",
        json={"title": "Responsive Post", "slug": slug, "content": content, "published": published},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_post_detail_exposes_upload_dimensions_and_existing_derivatives(client, auth_headers):
    uploaded = await _upload(client, auth_headers, width=1000, height=500)
    url = uploaded["url"]
    content = f"![Chart]({url}?w=1000&h=500)\n\n![External](https://cdn.example.com/x.jpg)"
    await _create_post(client, auth_headers, slug="responsive-detail", content=content)

    response = await client.get("/api/posts/responsive-detail")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["content"] == content
    assert list(data["image_metadata"].keys()) == [url]
    metadata = data["image_metadata"][url]
    assert metadata["url"] == url
    assert metadata["width"] == 1000
    assert metadata["height"] == 500
    derivatives = metadata["derivatives"]
    assert {d["format"] for d in derivatives} == {"webp", "avif"}
    assert all(d["width"] <= 1000 for d in derivatives)
    assert {d["width"] for d in derivatives} == {480, 960}
    assert {d["url"] for d in derivatives} == {d["url"] for d in uploaded["derivatives"]}
    for derivative in derivatives:
        assert _stored_path(derivative["url"]).is_file()


async def test_admin_post_detail_carries_image_metadata(client, auth_headers):
    uploaded = await _upload(client, auth_headers, width=1000, height=500)
    post = await _create_post(
        client,
        auth_headers,
        slug="responsive-admin-detail",
        content=f"![Chart]({uploaded['url']})",
        published=False,
    )

    response = await client.get(f"/api/admin/posts/{post['id']}", headers=auth_headers)
    assert response.status_code == 200, response.text
    metadata = response.json()["image_metadata"][uploaded["url"]]
    assert metadata["width"] == 1000
    assert metadata["height"] == 500
    assert {d["width"] for d in metadata["derivatives"]} == {480, 960}


async def test_preview_token_returns_image_metadata(client, auth_headers):
    uploaded = await _upload(client, auth_headers, width=1000, height=500)
    post = await _create_post(
        client,
        auth_headers,
        slug="responsive-preview",
        content=f"![Chart]({uploaded['url']})",
        published=False,
    )
    minted = await client.post(f"/api/admin/posts/{post['id']}/preview-link", headers=auth_headers)
    assert minted.status_code == 200, minted.text

    response = await client.get(f"/api/preview/posts/{minted.json()['token']}")
    assert response.status_code == 200, response.text
    metadata = response.json()["image_metadata"][uploaded["url"]]
    assert metadata["width"] == 1000
    assert {d["width"] for d in metadata["derivatives"]} == {480, 960}


async def test_public_page_returns_image_metadata(client, auth_headers):
    uploaded = await _upload(client, auth_headers, width=500, height=250)
    response = await client.post(
        "/api/admin/pages",
        json={
            "title": "Media Page",
            "slug": "media-page",
            "content": f"![Photo]({uploaded['url']})",
            "published": True,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    assert response.json()["image_metadata"][uploaded["url"]]["width"] == 500

    public = await client.get("/api/pages/media-page")
    assert public.status_code == 200, public.text
    metadata = public.json()["image_metadata"][uploaded["url"]]
    assert metadata["width"] == 500
    assert metadata["height"] == 250
    assert {d["width"] for d in metadata["derivatives"]} == {480}


async def test_small_or_missing_uploads_have_no_fake_derivatives(client, auth_headers):
    uploaded = await _upload(client, auth_headers, width=300, height=200)
    missing = "/static/uploads/2026/01/22222222-2222-4444-8888-000000000002.png"
    external = "https://cdn.example.com/only.jpg"
    await _create_post(
        client,
        auth_headers,
        slug="responsive-fallbacks",
        content=f"![Small]({uploaded['url']})\n\n![Missing]({missing})\n\n![Ext]({external})",
    )

    response = await client.get("/api/posts/responsive-fallbacks")
    assert response.status_code == 200, response.text
    metadata = response.json()["image_metadata"]
    assert set(metadata) == {uploaded["url"]}
    assert metadata[uploaded["url"]]["width"] == 300
    assert metadata[uploaded["url"]]["height"] == 200
    assert metadata[uploaded["url"]]["derivatives"] == []
