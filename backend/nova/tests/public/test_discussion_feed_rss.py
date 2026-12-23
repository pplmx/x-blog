"""Discussion RSS/Atom feed tests.

The conversation is findable (comment search), browsable (/discussion,
The conversation is findable (comment search), browsable (/discussion) — the
feeds make it SUBSCRIBABLE: a reader who wants the latest
feed, one item per comment with the commenter + post title and a perma link ON
the comment (``#comment-{id}``). Same public-visibility gate as the
discussion feed/search: pending/rejected comments and comments on draft/
scheduled posts never appear; the content never carries email/ip.
"""

import json
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from tests.support import auth_header as _auth

RSS = "/rss/comments.xml"
ATOM = "/rss/comments.atom.xml"
JSON_FEED = "/rss/comments.json"


async def _create_post(client, auth_headers, *, title="Sub Post", published=True, publish_at=None):
    slug = f"sub-{uuid4().hex[:10]}"
    payload = {"title": title, "slug": slug, "content": "Body", "published": published}
    if publish_at is not None:
        payload["publish_at"] = publish_at
    resp = await client.post("/api/posts", json=payload, headers=auth_headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _comment(client, admin_token, post_id, content, approved=True):
    created = await client.post(
        f"/api/comments/post/{post_id}",
        json={"content": content, "nickname": "Subber", "email": "sub@example.com"},
    )
    assert created.status_code == 201, created.text
    cid = created.json()["id"]
    resp = await client.patch(
        f"/api/comments/{cid}/approve",
        json={"approved": approved},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200, resp.text
    return cid


class TestPostCommentFeeds:
    async def test_scoped_feeds_only_include_that_posts_approved_comments(self, client, auth_headers, admin_token):
        post = await _create_post(client, auth_headers, title="Scoped Post")
        other = await _create_post(client, auth_headers, title="Other Post")
        cid = await _comment(client, admin_token, post["id"], "scoped approved thought")
        await _comment(client, admin_token, other["id"], "other post thought")
        pending = await client.post(
            f"/api/comments/post/{post['id']}",
            json={"content": "scoped pending thought", "nickname": "Subber", "email": "sub@example.com"},
        )
        assert pending.status_code == 201

        rss = await client.get(f"/rss/posts/{post['slug']}/comments.xml")
        assert rss.status_code == 200
        assert rss.headers["content-type"].startswith("application/rss+xml")
        root = ET.fromstring(rss.text)
        items = root.findall(".//item")
        assert len(items) == 1
        assert "scoped approved thought" in items[0].findtext("description", "")
        assert "other post thought" not in rss.text
        assert "scoped pending thought" not in rss.text
        assert items[0].findtext("link", "").endswith(f"/posts/{post['slug']}#comment-{cid}")
        assert f"/posts/{post['slug']}</link>" in rss.text

        json_feed = await client.get(f"/rss/posts/{post['slug']}/comments.json")
        assert json_feed.status_code == 200
        assert json_feed.headers["content-type"].startswith("application/feed+json")
        document = json.loads(json_feed.text)
        assert document["home_page_url"].endswith(f"/posts/{post['slug']}")
        assert len(document["items"]) == 1
        assert document["items"][0]["url"].endswith(f"/posts/{post['slug']}#comment-{cid}")

        atom = await client.get(f"/rss/posts/{post['slug']}/comments.atom.xml")
        assert atom.status_code == 200
        assert atom.headers["content-type"].startswith("application/atom+xml")
        atom_root = ET.fromstring(atom.text)
        entries = atom_root.findall(".//{http://www.w3.org/2005/Atom}entry")
        assert len(entries) == 1
        assert "scoped approved thought" in atom.text
        assert "other post thought" not in atom.text

    async def test_unknown_or_unpublished_post_comment_feed_is_404(self, client, auth_headers):
        draft = await _create_post(client, auth_headers, title="Draft Post", published=False)
        assert (await client.get(f"/rss/posts/{draft['slug']}/comments.xml")).status_code == 404
        assert (await client.get("/rss/posts/missing-post/comments.json")).status_code == 404

    async def test_new_approved_comment_invalidates_cached_post_feed(self, client, auth_headers, admin_token):
        post = await _create_post(client, auth_headers, title="Fresh Post")
        first = await _comment(client, admin_token, post["id"], "first comment")
        before = await client.get(f"/rss/posts/{post['slug']}/comments.xml")
        assert before.status_code == 200
        assert "first comment" in before.text
        second = await _comment(client, admin_token, post["id"], "second comment")
        after = await client.get(f"/rss/posts/{post['slug']}/comments.xml")
        assert after.status_code == 200
        assert "second comment" in after.text
        assert f"#comment-{first}" in after.text and f"#comment-{second}" in after.text


class TestCommentFeedSanitization:
    async def test_rss_and_atom_comment_content_is_sanitized(self, client, auth_headers, admin_token):
        post = await _create_post(client, auth_headers, title="Sanitize Post")
        await _comment(
            client,
            admin_token,
            post["id"],
            "<script><img src=x onerror=alert(1)></script>",
        )
        for path in (RSS, ATOM):
            response = await client.get(path)
            assert response.status_code == 200, response.text
            assert "<script" not in response.text.lower()
            assert "<img" not in response.text.lower()
            xml = ET.fromstring(response.text)
            assert xml is not None


class TestRssFeed:
    async def test_returns_newest_approved_comments_with_deep_links(self, client, auth_headers, admin_token):
        post = await _create_post(client, auth_headers, title="Sub Post")
        cid = await _comment(client, admin_token, post["id"], "a subscribed thought")
        await _comment(client, admin_token, post["id"], "a rejected thought", approved=False)

        resp = await client.get(RSS)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/rss+xml")
        root = ET.fromstring(resp.text)
        items = root.findall(".//item")
        assert len(items) == 1
        item = items[0]
        assert "subscribed" in item.findtext("description", "")
        assert "rejected" not in resp.text
        # Perma link is ON the comment, not just the post headline.
        link = item.findtext("link", "")
        assert link.endswith(f"/posts/{post['slug']}#comment-{cid}")

    async def test_item_carries_commenter_and_post_title(self, client, auth_headers, admin_token):
        post = await _create_post(client, auth_headers, title="Named Post")
        await _comment(client, admin_token, post["id"], "who said it")
        resp = await client.get(RSS)
        root = ET.fromstring(resp.text)
        item = root.findall(".//item")[0]
        assert "Named Post" in (item.findtext("title", "") or "")
        assert "Subber" in (item.findtext("title", "") or "")

    async def test_visibility_gate_never_leaks_hidden_comments(self, client, auth_headers, db_session, admin_token):
        from app import models

        # Pending (never moderated) comment.
        post = await _create_post(client, auth_headers)
        created = await client.post(
            f"/api/comments/post/{post['id']}",
            json={"content": "unmoderated secret", "nickname": "Subber", "email": "sub@example.com"},
        )
        assert created.status_code == 201
        # Draft post + scheduled post comments (public create 404s → insert rows).
        draft = await _create_post(client, auth_headers, published=False)
        future = (datetime.now(UTC) + timedelta(days=2)).isoformat()
        scheduled = await _create_post(client, auth_headers, published=True, publish_at=future)
        for p, text in ((draft, "draft leak"), (scheduled, "scheduled leak")):
            row = models.Comment(
                post_id=p["id"], nickname="Subber", email="sub@example.com", content=text, is_approved=True
            )
            db_session.add(row)
        await db_session.flush()

        body = (await client.get(RSS)).text
        rss_items = ET.fromstring(body).findall(".//item")
        contents = [i.findtext("description", "") for i in rss_items]
        assert not any("secret" in c for c in contents)
        assert not any("draft leak" in c for c in contents)
        assert not any("scheduled leak" in c for c in contents)
        # None of this test's comments are on an approved-public surface, so
        # the feed is empty — the gate rejects every one of them.
        assert not contents

    async def test_never_contains_email_or_ip(self, client, auth_headers, admin_token):
        post = await _create_post(client, auth_headers)
        await _comment(client, admin_token, post["id"], "PII-free content for sure")
        body = (await client.get(RSS)).text
        assert "sub@example.com" not in body
        assert "127.0.0.1" not in body

    async def test_nameless_reader_email_never_in_commenter_label(self, client, db_session, admin_token, auth_headers):
        """A reader registered without a display_name must not have their
        ACCOUNT EMAIL in the feed's commenter label.

        The write path stores a ``reader-{id}`` handle, and the feed's
        display-name fallback (rss._comment_display_name) independently
        refuses to echo the stored nickname for a nameless reader — so even a
        legacy row that still holds the email renders as a generic label.
        """
        from app.repositories.comments import approve_comment

        post = await _create_post(client, auth_headers)
        email = "nameless-reader@example.com"
        registered = await client.post(
            "/api/reader/register",
            json={"email": email, "password": "readerpass123", "display_name": None},
        )
        assert registered.status_code == 201, registered.text
        token = registered.json()["access_token"]
        created = await client.post(
            f"/api/comments/post/{post['id']}",
            json={"content": "from a nameless reader", "nickname": "ignored", "email": "forged@example.com"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert created.status_code == 201, created.text
        await approve_comment(db_session, created.json()["id"], approved=True)

        for path in (RSS, ATOM, JSON_FEED):
            body = (await client.get(path)).text
            assert email not in body
            assert "forged@example.com" not in body
            # The reader's identity renders as the deterministic non-PII handle
            # (or the generic label fallback), never an @-address.
            reader_id = created.json()["reader"]["id"]
            assert f"reader-{reader_id}" in body or "reader" in body.lower()


class TestAtomFeed:
    async def test_returns_newest_approved_comments_as_atom_entries(self, client, auth_headers, admin_token):
        post = await _create_post(client, auth_headers)
        await _comment(client, admin_token, post["id"], "atom-able thought")
        await _comment(client, admin_token, post["id"], "atom rejected", approved=False)

        resp = await client.get(ATOM)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/atom+xml")
        root = ET.fromstring(resp.text)
        entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
        assert len(entries) == 1
        assert "atom-able" in entries[0].findtext("{http://www.w3.org/2005/Atom}summary", "")
        assert "atom rejected" not in resp.text
        link = entries[0].find("{http://www.w3.org/2005/Atom}link").attrib["href"]
        assert "#comment-" in link

    async def test_self_link_points_at_the_atom_url(self, client, auth_headers, admin_token):
        await _comment(client, admin_token, (await _create_post(client, auth_headers))["id"], "self check")
        resp = await client.get(ATOM)
        root = ET.fromstring(resp.text)
        self_link = [el for el in root.findall("{http://www.w3.org/2005/Atom}link") if el.attrib.get("rel") == "self"]
        assert self_link and self_link[0].attrib["href"].endswith("/rss/comments.atom.xml")


class TestJsonFeed:
    async def test_returns_newest_approved_comments_with_json_feed_fields(
        self, client, auth_headers, admin_token, monkeypatch
    ):
        monkeypatch.setattr("app.routers.rss.settings.site_language", "en-gb")
        post = await _create_post(client, auth_headers, title="JSON Discussion Post")
        cid = await _comment(client, admin_token, post["id"], "json feed thought")
        await _comment(client, admin_token, post["id"], "json rejected thought", approved=False)

        resp = await client.get(JSON_FEED)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/feed+json")
        payload = json.loads(resp.text)
        assert payload["version"] == "https://jsonfeed.org/version/1.1"
        assert payload["feed_url"].endswith("/rss/comments.json")
        assert payload["language"] == "en-gb"
        items = payload["items"]
        assert len(items) == 1
        item = items[0]
        assert item["title"] == "Subber · JSON Discussion Post"
        assert item["content_text"] == "json feed thought"
        assert item["url"].endswith(f"/posts/{post['slug']}#comment-{cid}")
        assert item["id"] == item["url"]
        assert item["date_published"].endswith("Z")
        assert item["date_modified"] == item["date_published"]
        assert "json rejected thought" not in resp.text
        assert "sub@example.com" not in resp.text

    async def test_visibility_gate_never_leaks_hidden_comments(self, client, auth_headers, db_session, admin_token):
        from app import models

        post = await _create_post(client, auth_headers)
        created = await client.post(
            f"/api/comments/post/{post['id']}",
            json={"content": "unmoderated secret", "nickname": "Subber", "email": "sub@example.com"},
        )
        assert created.status_code == 201
        draft = await _create_post(client, auth_headers, published=False)
        future = (datetime.now(UTC) + timedelta(days=2)).isoformat()
        scheduled = await _create_post(client, auth_headers, published=True, publish_at=future)
        for p, text in ((draft, "draft leak"), (scheduled, "scheduled leak")):
            db_session.add(
                models.Comment(
                    post_id=p["id"],
                    nickname="Subber",
                    email="sub@example.com",
                    content=text,
                    is_approved=True,
                )
            )
        await db_session.flush()

        payload = json.loads((await client.get(JSON_FEED)).text)
        assert payload["items"] == []

    async def test_comments_json_feed_is_conditionally_reusable(self, client, auth_headers, admin_token):
        post = await _create_post(client, auth_headers)
        await _comment(client, admin_token, post["id"], "cache me json")
        first = await client.get(JSON_FEED)
        assert first.status_code == 200
        etag = first.headers.get("etag")
        assert etag
        second = await client.get(JSON_FEED, headers={"If-None-Match": etag})
        assert second.status_code == 304


class TestFeedCaching:
    async def test_feeds_are_reusable_conditional(self, client, auth_headers, admin_token):
        post = await _create_post(client, auth_headers)
        await _comment(client, admin_token, post["id"], "cache me")
        first = await client.get(RSS)
        second = await client.get(RSS)
        assert first.status_code == 200
        assert second.status_code in (200, 304)
        # ETag present either way.
        assert first.headers.get("etag") or second.headers.get("etag")
