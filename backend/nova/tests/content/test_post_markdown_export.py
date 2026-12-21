import json
from datetime import UTC, datetime, timedelta

import pytest


def _parse_export(text: str) -> tuple[dict, str]:
    assert text.startswith("---\n")
    front, body = text[4:].split("\n---\n", 1)
    fields: dict = {}
    for line in front.splitlines():
        key, separator, raw = line.partition(": ")
        assert separator, line
        fields[key] = json.loads(raw)
    return fields, body


async def _create_post(client, auth_headers, *, slug: str, **overrides) -> int:
    payload = {
        "title": "Export me",
        "slug": slug,
        "content": "![pic](/static/uploads/2026/01/pic.png)\n\nUnicode: 你好\n",
        "published": False,
        **overrides,
    }
    response = await client.post(
        "/api/admin/posts",
        json=payload,
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


async def _export(client, auth_headers, post_id: int):
    return await client.get(f"/api/admin/posts/{post_id}/export", headers=auth_headers)


async def test_export_draft_markdown_contract_body_and_filename(client, auth_headers):
    category = await client.post("/api/categories", json={"name": "AI"}, headers=auth_headers)
    tag_a = await client.post("/api/tags", json={"name": "Rust"}, headers=auth_headers)
    tag_b = await client.post("/api/tags", json={"name": "Python"}, headers=auth_headers)
    series = await client.post(
        "/api/series",
        json={"title": "Deep Dive", "slug": "deep-dive", "description": None},
        headers=auth_headers,
    )
    assert category.status_code == tag_a.status_code == tag_b.status_code == series.status_code == 201

    title = 'He said: "你好"\nand left'
    content = '![pic](/static/uploads/2026/01/pic.png)\n\nUnicode: 你好\n\n```py\nprint("x")\n```\n'
    post_id = await _create_post(
        client,
        auth_headers,
        slug="export-me",
        title=title,
        content=content,
        category_id=category.json()["id"],
        series_id=series.json()["id"],
        tags=["Rust", "Python"],
    )

    response = await _export(client, auth_headers, post_id)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.headers["content-disposition"] == 'attachment; filename="export-me.md"'

    fields, body = _parse_export(response.text)
    assert fields == {
        "title": title,
        "slug": "export-me",
        "status": "draft",
        "language": "zh",
        "category": "AI",
        "tags": ["Python", "Rust"],
        "series": "deep-dive",
    }
    assert body == content  # byte-for-byte, including trailing newline and media path
    assert '"id"' not in response.text
    assert "author" not in fields


async def test_export_scheduled_and_published_status_fields(client, auth_headers):
    future = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
    scheduled_id = await _create_post(
        client,
        auth_headers,
        slug="scheduled-export",
        published=True,
        publish_at=future.isoformat(),
    )
    scheduled = await _export(client, auth_headers, scheduled_id)
    assert scheduled.status_code == 200
    scheduled_fields, _ = _parse_export(scheduled.text)
    assert scheduled_fields["status"] == "scheduled"
    assert scheduled_fields["published_at"].startswith("20")

    published_id = await _create_post(
        client,
        auth_headers,
        slug="published-export",
        published=True,
        publish_at=(future - timedelta(hours=2)).isoformat(),
    )
    published = await _export(client, auth_headers, published_id)
    assert published.status_code == 200
    published_fields, _ = _parse_export(published.text)
    assert published_fields["status"] == "published"
    assert published_fields["tags"] == []


async def test_export_controls_and_astral_characters_round_trip(client, auth_headers):
    from app.services.markdown_import import parse_markdown_import

    title = "a\x7fb\u0085c\u2028🚀"
    post_id = await _create_post(client, auth_headers, slug="export-control-chars", title=title)

    response = await _export(client, auth_headers, post_id)
    assert response.status_code == 200
    fields, body = _parse_export(response.text)
    assert fields["title"] == title
    assert body.startswith("![pic]")

    parsed = parse_markdown_import(response.text)
    assert parsed.title == title
    assert parsed.slug == "export-control-chars"


async def test_export_paired_posts_share_translation_group_key(client, auth_headers):
    source_id = await _create_post(client, auth_headers, slug="paired-zh", language="zh", published=False)
    target_id = await _create_post(client, auth_headers, slug="paired-en", language="en", published=False)
    linked = await client.post(
        f"/api/admin/posts/{source_id}/translations",
        json={"target_post_id": target_id},
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert linked.status_code == 200, linked.json()

    source_fields, _ = _parse_export((await _export(client, auth_headers, source_id)).text)
    target_fields, _ = _parse_export((await _export(client, auth_headers, target_id)).text)
    assert source_fields["language"] == "zh"
    assert target_fields["language"] == "en"
    assert source_fields["translation_group"] == target_fields["translation_group"]
    assert len(source_fields["translation_group"]) == 32
    assert set(source_fields["translation_group"]) <= set("0123456789abcdef")

    # A post with a group key but no peer must not advertise an orphan group.
    orphan_id = await _create_post(client, auth_headers, slug="orphan-group")
    deleted = await client.delete(f"/api/admin/posts/{target_id}", headers=auth_headers)
    assert deleted.status_code == 204
    assert "translation_group" not in _parse_export((await _export(client, auth_headers, source_id)).text)[0]
    assert "translation_group" not in _parse_export((await _export(client, auth_headers, orphan_id)).text)[0]


async def test_export_requires_admin_and_missing_post_404(client, auth_headers):
    post_id = await _create_post(client, auth_headers, slug="export-auth")

    assert (await client.get(f"/api/admin/posts/{post_id}/export")).status_code == 401
    missing = await _export(client, auth_headers, 999999)
    assert missing.status_code == 404


@pytest.mark.parametrize(
    "date",
    [
        datetime(2026, 1, 2, 3, 4, 5),
        datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
    ],
)
async def test_export_published_at_is_iso_8601(client, auth_headers, date):
    post_id = await _create_post(
        client,
        auth_headers,
        slug=f"iso-{int(date.timestamp())}",
        published=True,
        publish_at=date.isoformat(),
    )
    response = await _export(client, auth_headers, post_id)
    fields, _ = _parse_export(response.text)
    assert fields["published_at"]
    # Parsing the emitted value preserves the instant; the exporter normalizes
    # naive DB timestamps to UTC, so offsets may be added but the value is ISO.
    assert datetime.fromisoformat(fields["published_at"]).timestamp() == pytest.approx(
        date.replace(tzinfo=date.tzinfo or UTC).timestamp()
    )
