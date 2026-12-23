"""Podcast RSS feed tests."""

import json
import xml.etree.ElementTree as ET
from uuid import uuid4

import pytest

from app.routers import upload as upload_module

pytestmark = pytest.mark.usefixtures("isolated_upload_dir")

ITUNES = "http://www.itunes.com/dtds/podcast-1.0.dtd"
ATOM = "http://www.w3.org/2005/Atom"


async def _create_post(client, auth_headers, slug, **extra):
    response = await client.post(
        "/api/posts",
        json={"title": f"Podcast {slug}", "slug": slug, "content": "Body", "published": True, **extra},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_podcast_feed_includes_only_public_posts_with_audio(client, auth_headers, monkeypatch):
    monkeypatch.setattr("app.routers.rss.settings.site_language", "en-gb")
    slug = f"podcast-{uuid4().hex[:8]}"
    filename = f"{uuid4()}.mp3"
    audio_url = f"/static/audio/2026/12/{filename}"
    audio_file = upload_module.STATIC_DIR / "audio" / "2026" / "12" / filename
    audio_file.parent.mkdir(parents=True)
    audio_file.write_bytes(b"ID3" + b"x" * 99)

    post = await _create_post(
        client,
        auth_headers,
        slug,
        audio_url=audio_url,
        audio_transcript="## Transcript\n\nSpoken words.",
        audio_duration_seconds=65,
    )
    await _create_post(client, auth_headers, f"{slug}-text", title="No audio")
    await _create_post(
        client,
        auth_headers,
        f"{slug}-draft",
        published=False,
        audio_url=audio_url,
    )
    await _create_post(
        client,
        auth_headers,
        f"{slug}-scheduled",
        publish_at="2999-01-01T00:00:00Z",
        audio_url=audio_url,
    )

    response = await client.get("/rss/podcast.xml")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/rss+xml")
    root = ET.fromstring(response.text)
    items = root.findall(".//item")
    assert len(items) == 1
    item = items[0]
    assert item.findtext("title") == f"Podcast {slug}"
    assert item.findtext("link") == f"http://localhost:3000/posts/{slug}"
    enclosure = item.find("enclosure")
    assert enclosure is not None
    assert enclosure.attrib["url"] == f"http://localhost:3000{audio_url}"
    assert enclosure.attrib["type"] == "audio/mpeg"
    assert enclosure.attrib["length"] == "102"
    duration = item.find(f"{{{ITUNES}}}duration")
    assert duration is not None
    assert duration.text == "1:05"
    atom_link = root.find(f".//{{{ATOM}}}link")
    assert atom_link is not None
    assert atom_link.attrib["href"].endswith("/rss/podcast.xml")
    explicit = root.find(f".//{{{ITUNES}}}explicit")
    assert explicit is not None
    assert explicit.text == "false"
    assert "<language>" not in response.text
    assert post["id"] > 0


async def test_podcast_feed_shows_transcript_fields_in_admin_post_api(client, auth_headers):
    slug = f"podcast-transcript-{uuid4().hex[:8]}"
    post = await _create_post(
        client,
        auth_headers,
        slug,
        audio_url=f"/static/audio/2026/12/{uuid4()}.mp3",
        audio_transcript="hello transcript",
        audio_duration_seconds=12,
    )
    public = await client.get(f"/api/posts/{slug}")
    assert public.status_code == 200
    assert public.json()["audio_url"] == post["audio_url"]
    assert public.json()["audio_transcript"] == "hello transcript"
    assert public.json()["audio_duration_seconds"] == 12

    admin = await client.get(f"/api/admin/posts/{post['id']}", headers=auth_headers)
    assert admin.status_code == 200
    assert admin.json()["audio_transcript"] == "hello transcript"


async def test_post_audio_clear_and_invalid_values(client, auth_headers):
    slug = f"podcast-clear-{uuid4().hex[:8]}"
    post = await _create_post(
        client,
        auth_headers,
        slug,
        audio_url=f"/static/audio/2026/12/{uuid4()}.mp3",
        audio_transcript="to clear",
        audio_duration_seconds=30,
    )
    cleared = await client.put(
        f"/api/admin/posts/{post['id']}",
        json={
            "audio_url": None,
            "audio_transcript": None,
            "audio_duration_seconds": None,
        },
        headers=auth_headers,
    )
    assert cleared.status_code == 200, cleared.text
    detail = (await client.get(f"/api/posts/{slug}")).json()
    assert detail["audio_url"] is None
    assert detail["audio_transcript"] is None
    assert detail["audio_duration_seconds"] is None


async def test_podcast_json_feed_only_includes_audio_posts_with_attachments(client, auth_headers):
    slug = f"podcast-json-{uuid4().hex[:8]}"
    audio_url = f"/static/audio/2026/12/{uuid4()}.mp3"
    await _create_post(
        client,
        auth_headers,
        slug,
        audio_url=audio_url,
        audio_duration_seconds=33,
    )
    await _create_post(client, auth_headers, f"{slug}-plain")

    response = await client.get("/rss/podcast.json")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/feed+json")
    document = json.loads(response.text)
    assert document["feed_url"].endswith("/rss/podcast.json")
    assert "language" not in document
    assert len(document["items"]) == 1
    item = document["items"][0]
    assert item["url"].endswith(f"/posts/{slug}")
    assert item["attachments"] == [
        {
            "url": f"http://localhost:3000{audio_url}",
            "mime_type": "audio/mpeg",
            "size_in_bytes": 0,
            "duration_in_seconds": 33,
        }
    ]

    etag = response.headers["etag"]
    cached = await client.get("/rss/podcast.json", headers={"If-None-Match": etag})
    assert cached.status_code == 304


async def test_main_feeds_expose_audio_enclosures_and_attachments(client, auth_headers):
    slug = f"podcast-main-{uuid4().hex[:8]}"
    filename = f"{uuid4()}.mp3"
    audio_url = f"/static/audio/2026/12/{filename}"
    audio_file = upload_module.STATIC_DIR / "audio" / "2026" / "12" / filename
    audio_file.parent.mkdir(parents=True, exist_ok=True)
    audio_file.write_bytes(b"ID3" + b"y" * 59)
    await _create_post(
        client,
        auth_headers,
        slug,
        audio_url=audio_url,
        audio_duration_seconds=95,
    )
    await _create_post(client, auth_headers, f"{slug}-plain")

    rss = await client.get("/rss/feed.xml?full=true")
    assert rss.status_code == 200
    rss_root = ET.fromstring(rss.text)
    item = next(i for i in rss_root.findall(".//item") if (i.findtext("link") or "").endswith(f"/posts/{slug}"))
    enclosure = item.find("enclosure")
    assert enclosure is not None
    assert enclosure.attrib == {
        "url": f"http://localhost:3000{audio_url}",
        "length": "62",
        "type": "audio/mpeg",
    }
    # A post without audio still serializes without an enclosure.
    plain = next(i for i in rss_root.findall(".//item") if (i.findtext("link") or "").endswith(f"/posts/{slug}-plain"))
    assert plain.find("enclosure") is None

    json_feed = await client.get("/rss/feed.json")
    assert json_feed.status_code == 200
    document = json.loads(json_feed.text)
    json_item = next(i for i in document["items"] if i["url"].endswith(f"/posts/{slug}"))
    assert json_item["attachments"] == [
        {
            "url": f"http://localhost:3000{audio_url}",
            "mime_type": "audio/mpeg",
            "size_in_bytes": 62,
            "duration_in_seconds": 95,
        }
    ]
    assert "attachments" not in next(i for i in document["items"] if i["url"].endswith(f"/posts/{slug}-plain"))

    atom = await client.get("/rss/atom.xml")
    assert atom.status_code == 200
    atom_root = ET.fromstring(atom.text)
    atom_entry = next(
        e
        for e in atom_root.findall(".//{http://www.w3.org/2005/Atom}entry")
        if (e.findtext("{http://www.w3.org/2005/Atom}id") or "").endswith(f"/posts/{slug}")
    )
    audio_link = atom_entry.find("{http://www.w3.org/2005/Atom}link[@rel='enclosure']")
    assert audio_link is not None
    assert audio_link.attrib["href"] == f"http://localhost:3000{audio_url}"
    assert audio_link.attrib["type"] == "audio/mpeg"
    assert audio_link.attrib["length"] == "62"


async def test_podcast_api_paginates_and_returns_episode_metadata(client, auth_headers):
    slug = f"podcast-api-{uuid4().hex[:8]}"
    first = await _create_post(
        client,
        auth_headers,
        f"{slug}-one",
        audio_url=f"/static/audio/2026/12/{uuid4()}.mp3",
        audio_transcript="transcript one",
        audio_duration_seconds=75,
    )
    second = await _create_post(
        client,
        auth_headers,
        f"{slug}-two",
        audio_url=f"/static/audio/2026/12/{uuid4()}.mp3",
        audio_duration_seconds=40,
    )
    await _create_post(client, auth_headers, f"{slug}-text")
    await _create_post(
        client,
        auth_headers,
        f"{slug}-draft",
        published=False,
        audio_url=f"/static/audio/2026/12/{uuid4()}.mp3",
    )

    page1 = await client.get("/api/podcast?page=1&limit=1")
    assert page1.status_code == 200, page1.text
    data = page1.json()
    assert data["pagination"] == {"total": 2, "page": 1, "limit": 1, "total_pages": 2}
    assert len(data["items"]) == 1
    assert data["items"][0]["slug"] in {f"{slug}-one", f"{slug}-two"}
    assert data["items"][0]["audio_url"].startswith("/static/audio/")

    page2 = await client.get("/api/podcast?page=2&limit=1")
    assert page2.status_code == 200
    second_page = page2.json()
    assert second_page["pagination"] == {"total": 2, "page": 2, "limit": 1, "total_pages": 2}
    by_id = {item["id"]: item for item in [*data["items"], *second_page["items"]]}
    assert by_id[first["id"]]["has_transcript"] is True
    assert by_id[first["id"]]["audio_duration_seconds"] == 75
    assert by_id[second["id"]]["has_transcript"] is False
    assert by_id[second["id"]]["audio_duration_seconds"] == 40

    etag = page1.headers["etag"]
    cached = await client.get("/api/podcast?page=1&limit=1", headers={"If-None-Match": etag})
    assert cached.status_code == 304


async def test_podcast_api_empty_returns_zero_total_pages(client):
    response = await client.get("/api/podcast")
    assert response.status_code == 200
    data = response.json()
    assert data["items"] == []
    assert data["pagination"] == {"total": 0, "page": 1, "limit": 12, "total_pages": 0}


async def test_podcast_language_filters_api_and_feeds(client, auth_headers):
    slug = f"podcast-lang-{uuid4().hex[:8]}"
    en = await _create_post(
        client,
        auth_headers,
        f"{slug}-en",
        language="en",
        audio_url=f"/static/audio/2026/12/{uuid4()}.mp3",
    )
    zh = await _create_post(
        client,
        auth_headers,
        f"{slug}-zh",
        language="zh",
        audio_url=f"/static/audio/2026/12/{uuid4()}.mp3",
    )

    en_page = await client.get("/api/podcast?language=en")
    assert en_page.status_code == 200, en_page.text
    assert [item["id"] for item in en_page.json()["items"]] == [en["id"]]

    zh_page = await client.get("/api/podcast?language=zh")
    assert zh_page.status_code == 200, zh_page.text
    assert [item["id"] for item in zh_page.json()["items"]] == [zh["id"]]

    invalid = await client.get("/api/podcast?language=fr")
    assert invalid.status_code == 422

    mixed_rss = await client.get("/rss/podcast.xml")
    assert mixed_rss.status_code == 200, mixed_rss.text
    assert "<language>" not in mixed_rss.text
    mixed_json = await client.get("/rss/podcast.json")
    assert mixed_json.status_code == 200, mixed_json.text
    assert "language" not in json.loads(mixed_json.text)

    rss_en = await client.get("/rss/podcast.xml?lang=en")
    assert rss_en.status_code == 200, rss_en.text
    root = ET.fromstring(rss_en.text)
    assert [i.findtext("link") for i in root.findall(".//item")] == [f"http://localhost:3000/posts/{slug}-en"]
    atom_link = root.find(f".//{{{ATOM}}}link")
    assert atom_link is not None
    assert atom_link.attrib["href"].endswith("/rss/podcast.xml?lang=en")
    assert root.findtext("channel/language") == "en"

    json_zh = await client.get("/rss/podcast.json?lang=zh")
    assert json_zh.status_code == 200, json_zh.text
    document = json.loads(json_zh.text)
    assert [item["url"] for item in document["items"]] == [f"http://localhost:3000/posts/{slug}-zh"]
    assert document["feed_url"].endswith("/rss/podcast.json?lang=zh")
    assert document["language"] == "zh"

    invalid_feed = await client.get("/rss/podcast.xml?lang=fr")
    assert invalid_feed.status_code == 422


async def test_podcast_feed_cache_invalidates_when_audio_is_attached(client, auth_headers):
    slug = f"podcast-cache-{uuid4().hex[:8]}"
    post = await _create_post(client, auth_headers, slug)
    before = await client.get("/rss/podcast.xml")
    assert before.status_code == 200
    assert slug not in before.text

    updated = await client.put(
        f"/api/admin/posts/{post['id']}",
        json={
            "audio_url": f"/static/audio/2026/12/{uuid4()}.mp3",
            "audio_duration_seconds": 30,
        },
        headers=auth_headers,
    )
    assert updated.status_code == 200, updated.text
    after = await client.get("/rss/podcast.xml")
    assert after.status_code == 200
    assert slug in after.text


async def test_post_audio_backup_and_revision_preserve_fields(client, auth_headers):
    slug = f"podcast-backup-{uuid4().hex[:8]}"
    audio_url = f"/static/audio/2026/12/{uuid4()}.mp3"
    post = await _create_post(
        client,
        auth_headers,
        slug,
        audio_url=audio_url,
        audio_transcript="original transcript",
        audio_duration_seconds=90,
    )
    snapshot = (await client.get("/api/admin/backup", headers=auth_headers)).json()
    entry = next(p for p in snapshot["posts"] if p["slug"] == slug)
    assert entry["audio_url"] == audio_url
    assert entry["audio_transcript"] == "original transcript"
    assert entry["audio_duration_seconds"] == 90

    updated = await client.put(
        f"/api/admin/posts/{post['id']}",
        json={
            "audio_url": None,
            "audio_transcript": None,
            "audio_duration_seconds": None,
        },
        headers=auth_headers,
    )
    assert updated.status_code == 200
    restored = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
    assert restored.status_code == 200, restored.text
    detail = (await client.get(f"/api/posts/{slug}")).json()
    assert detail["audio_url"] == audio_url
    assert detail["audio_transcript"] == "original transcript"
    assert detail["audio_duration_seconds"] == 90

    revisions = (await client.get(f"/api/admin/posts/{post['id']}/revisions", headers=auth_headers)).json()
    assert revisions
    original_revision = revisions[-1]
    await client.put(
        f"/api/admin/posts/{post['id']}",
        json={"audio_transcript": "changed transcript"},
        headers=auth_headers,
    )
    restored_revision = await client.post(
        f"/api/admin/posts/{post['id']}/revisions/{original_revision['id']}/restore",
        headers=auth_headers,
    )
    assert restored_revision.status_code == 200, restored_revision.text
    detail = (await client.get(f"/api/posts/{slug}")).json()
    assert detail["audio_transcript"] == "original transcript"


async def test_post_audio_rejects_invalid_scheme_and_duration(client, auth_headers):
    slug = f"podcast-invalid-{uuid4().hex[:8]}"
    response = await client.post(
        "/api/posts",
        json={
            "title": "Invalid audio",
            "slug": slug,
            "content": "Body",
            "published": True,
            "audio_url": "javascript:alert(1)",
        },
        headers=auth_headers,
    )
    assert response.status_code == 422

    response = await client.post(
        "/api/posts",
        json={
            "title": "Invalid duration",
            "slug": f"{slug}-duration",
            "content": "Body",
            "published": True,
            "audio_url": f"/static/audio/2026/12/{uuid4()}.mp3",
            "audio_duration_seconds": 0,
        },
        headers=auth_headers,
    )
    assert response.status_code == 422
