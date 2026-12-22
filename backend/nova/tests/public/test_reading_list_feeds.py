"""Public reading-list RSS/JSON feed contract tests."""

from __future__ import annotations

import json
from urllib.parse import urlparse
from xml.etree import ElementTree

BOOKMARKS = "/api/reader/me/bookmarks"
FOLDERS = f"{BOOKMARKS}/folders"

_EMAIL_COUNTER = 0
_slug_counter = 0


async def _reader(client, email=None, display_name=None):
    global _EMAIL_COUNTER
    _EMAIL_COUNTER += 1
    email = email or f"list-feed-{_EMAIL_COUNTER}@example.com"
    payload = {"email": email, "password": "readerpass123"}
    if display_name:
        payload["display_name"] = display_name
    resp = await client.post("/api/reader/register", json=payload)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    if display_name:
        patched = await client.patch(
            "/api/reader/me",
            json={"display_name": display_name},
            headers={"Authorization": f"Bearer {body['access_token']}"},
        )
        assert patched.status_code == 200, patched.text
    return body["access_token"], body["reader"]["id"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


async def _create_post(db_session, *, title="Feed post", published=True, **overrides):
    from app.schemas import PostCreate
    from app.services.posts import create_post

    global _slug_counter
    _slug_counter += 1
    payload = {
        "title": title,
        "slug": f"list-feed-post-{_slug_counter}",
        "content": "# Heading\n\nBody content",
        "excerpt": "Feed excerpt",
        "published": published,
        **overrides,
    }
    return await create_post(db_session, PostCreate(**payload))


async def _public_folder(client, db_session, *, display_name="List Curator"):
    token, reader_id = await _reader(client, display_name=display_name)
    folder = (await client.post(FOLDERS, json={"name": "Feed List"}, headers=_auth(token))).json()
    post = await _create_post(db_session, title="Visible Feed Post")
    assert (await client.put(f"{BOOKMARKS}/{post.id}", headers=_auth(token))).status_code == 201
    assert (
        await client.patch(
            f"{BOOKMARKS}/{post.id}/folder",
            json={"folder_id": folder["id"]},
            headers=_auth(token),
        )
    ).status_code == 200
    assert (
        await client.patch(
            f"{FOLDERS}/{folder['id']}/visibility",
            json={"is_public": True},
            headers=_auth(token),
        )
    ).status_code == 200
    return token, reader_id, folder, post


class TestGating:
    async def test_private_missing_and_unknown_folders_are_404(self, client):
        token, _reader_id = await _reader(client)
        folder = (await client.post(FOLDERS, json={"name": "Private"}, headers=_auth(token))).json()
        assert (await client.get(f"/rss/lists/{folder['id']}/feed.xml")).status_code == 404
        assert (await client.get(f"/rss/lists/{folder['id']}/feed.json")).status_code == 404
        assert (await client.get("/rss/lists/999999/feed.xml")).status_code == 404
        assert (await client.get("/rss/lists/not-an-id/feed.xml")).status_code == 422

    async def test_unpublishing_hides_feed_even_after_cache_fill(self, client, db_session):
        token, _rid, folder, _post = await _public_folder(client, db_session)
        assert (await client.get(f"/rss/lists/{folder['id']}/feed.xml")).status_code == 200
        await client.patch(
            f"{FOLDERS}/{folder['id']}/visibility",
            json={"is_public": False},
            headers=_auth(token),
        )
        assert (await client.get(f"/rss/lists/{folder['id']}/feed.xml")).status_code == 404
        assert (await client.get(f"/rss/lists/{folder['id']}/feed.json")).status_code == 404


class TestFeedContent:
    async def test_rss_feed_contains_public_posts_self_link_and_no_private_data(self, client, db_session, monkeypatch):
        monkeypatch.setattr("app.routers.rss.settings.site_url", "https://blog.example")
        token, _rid, folder, post = await _public_folder(client, db_session)
        hidden = await _create_post(db_session, title="Unpublished Feed Post")
        assert (await client.put(f"{BOOKMARKS}/{hidden.id}", headers=_auth(token))).status_code == 201
        assert (
            await client.patch(
                f"{BOOKMARKS}/{hidden.id}/folder",
                json={"folder_id": folder["id"]},
                headers=_auth(token),
            )
        ).status_code == 200
        hidden.published = False
        await db_session.commit()

        response = await client.get(f"/rss/lists/{folder['id']}/feed.xml")
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/rss+xml"
        content = response.text
        assert "Feed List" in content
        assert "List Curator" in content
        assert f"list-feed-{_EMAIL_COUNTER}@" not in content
        assert post.slug in content
        assert hidden.slug not in content
        assert "<content:encoded>" in content

        root = ElementTree.fromstring(content)
        assert root.findtext(".//item/title") == "Visible Feed Post"
        assert post.slug in root.findtext(".//item/link")
        atom = "{http://www.w3.org/2005/Atom}"
        self_link = root.find(f".//{atom}link[@rel='self']")
        assert self_link is not None
        assert urlparse(self_link.attrib["href"]).path == f"/rss/lists/{folder['id']}/feed.xml"

    async def test_json_feed_supports_excerpt_mode_conditional_get_and_cache(self, client, db_session, monkeypatch):
        monkeypatch.setattr("app.routers.rss.settings.site_url", "https://blog.example")
        token, _rid, folder, post = await _public_folder(client, db_session)

        response = await client.get(f"/rss/lists/{folder['id']}/feed.json", params={"full": "false"})
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/feed+json"
        payload = json.loads(response.text)
        assert payload["version"] == "https://jsonfeed.org/version/1.1"
        assert "Feed List" in payload["title"]
        assert [item["title"] for item in payload["items"]] == ["Visible Feed Post"]
        assert payload["items"][0]["id"].endswith(post.slug)
        assert payload["items"][0]["content_text"] == "Feed excerpt"
        assert "content_html" not in payload["items"][0]
        assert payload["feed_url"].endswith(f"/rss/lists/{folder['id']}/feed.json?full=false")

        etag = response.headers.get("etag")
        assert etag
        cached = await client.get(
            f"/rss/lists/{folder['id']}/feed.json",
            params={"full": "false"},
            headers={"If-None-Match": etag},
        )
        assert cached.status_code == 304

        # A folder rename invalidates the feed cache immediately.
        renamed = await client.patch(
            f"{FOLDERS}/{folder['id']}",
            json={"name": "Renamed Feed List"},
            headers=_auth(token),
        )
        assert renamed.status_code == 200
        fresh = await client.get(f"/rss/lists/{folder['id']}/feed.json", params={"full": "false"})
        assert fresh.status_code == 200
        assert "Renamed Feed List" in json.loads(fresh.text)["title"]

    async def test_empty_public_list_returns_valid_feeds(self, client):
        token, _rid = await _reader(client)
        folder = (await client.post(FOLDERS, json={"name": "Empty Feed List"}, headers=_auth(token))).json()
        await client.patch(
            f"{FOLDERS}/{folder['id']}/visibility",
            json={"is_public": True},
            headers=_auth(token),
        )
        rss = await client.get(f"/rss/lists/{folder['id']}/feed.xml")
        assert rss.status_code == 200
        root = ElementTree.fromstring(rss.text)
        assert root.findall(".//item") == []

        json_feed = await client.get(f"/rss/lists/{folder['id']}/feed.json")
        assert json_feed.status_code == 200
        assert json.loads(json_feed.text)["items"] == []
