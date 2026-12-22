"""Public reading-list share contract tests.

A reader can publish a bookmark folder as a read-only reading list. Folders
default private; only public folders appear on the reader's profile list index
and at the anonymous /api/reading-lists/{id} endpoint, which lists only
publicly-visible posts (drafts/scheduled/unpublished never leak). Ownership is
enforced on visibility changes and private/missing folders share one 404.
"""

from __future__ import annotations

from datetime import timedelta

from app.repositories._base import utc_now_naive

BOOKMARKS = "/api/reader/me/bookmarks"
FOLDERS = f"{BOOKMARKS}/folders"
ME = "/api/reader/me"
EXPORT = "/api/reader/me/export"

_EMAIL_COUNTER = 0
_slug_counter = 0


async def _register(client, email=None, password="readerpass123"):
    global _EMAIL_COUNTER
    _EMAIL_COUNTER += 1
    email = email or f"public-list-{_EMAIL_COUNTER}@example.com"
    resp = await client.post("/api/reader/register", json={"email": email, "password": password})
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _reader(client, email=None):
    reg = await _register(client, email=email)
    return reg["access_token"], reg["reader"]["id"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


async def _create_post(db_session, *, published=True, draft=False, **overrides):
    from app.schemas import PostCreate
    from app.services.posts import create_post

    global _slug_counter
    _slug_counter += 1
    payload = {
        "title": "List post",
        "slug": f"public-list-post-{_slug_counter}",
        "content": "# Hello\n\nWorld",
        "published": False if draft else published,
        **overrides,
    }
    return await create_post(db_session, PostCreate(**payload))


async def _folder(client, token, name="Reading"):
    resp = await client.post(FOLDERS, json={"name": name}, headers=_auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _save(client, token, post_id, folder_id=None):
    assert (await client.put(f"{BOOKMARKS}/{post_id}", headers=_auth(token))).status_code == 201
    if folder_id is not None:
        resp = await client.patch(
            f"{BOOKMARKS}/{post_id}/folder",
            json={"folder_id": folder_id},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text


async def _set_public(client, token, folder_id, is_public=True):
    return await client.patch(
        f"{FOLDERS}/{folder_id}/visibility",
        json={"is_public": is_public},
        headers=_auth(token),
    )


class TestFolderVisibility:
    async def test_folders_default_private(self, client):
        token, _rid = await _reader(client)
        created = await _folder(client, token)
        assert created["is_public"] is False
        listed = (await client.get(FOLDERS, headers=_auth(token))).json()
        assert listed["items"][0]["is_public"] is False
        assert created["name"] == "Reading"

    async def test_visibility_endpoint_requires_owner(self, client, admin_token):
        owner_token, _rid = await _reader(client)
        other_token, _other_rid = await _reader(client)
        folder = await _folder(client, owner_token)

        assert (
            await client.patch(
                f"{FOLDERS}/{folder['id']}/visibility",
                json={"is_public": True},
            )
        ).status_code == 401
        admin = await client.patch(
            f"{FOLDERS}/{folder['id']}/visibility",
            json={"is_public": True},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert admin.status_code == 401
        assert (await _set_public(client, other_token, folder["id"], True)).status_code == 404
        assert (await _set_public(client, owner_token, 999_999, True)).status_code == 404
        assert (
            await client.patch(
                f"{FOLDERS}/{folder['id']}/visibility",
                json={},
                headers=_auth(owner_token),
            )
        ).status_code == 422
        huge = "99999999999999999999999999"
        assert (await _set_public(client, owner_token, huge, True)).status_code == 422

    async def test_private_folder_is_not_publicly_readable(self, client, db_session):
        token, reader_id = await _reader(client)
        folder = await _folder(client, token, "Private")
        post = await _create_post(db_session, title="Hidden save")
        await _save(client, token, post.id, folder["id"])

        assert (await client.get(f"/api/reading-lists/{folder['id']}")).status_code == 404
        lists = await client.get(f"/api/readers/{reader_id}/lists")
        assert lists.status_code == 200
        assert lists.json() == {"items": [], "total": 0}


class TestPublicReadingList:
    async def test_publish_exposes_folder_profile_index_and_anonymous_page(self, client, db_session):
        token, reader_id = await _reader(client)
        await client.patch(ME, json={"display_name": "List Owner"}, headers=_auth(token))
        folder = await _folder(client, token, "Systems")
        post = await _create_post(db_session, title="Systems post", slug="systems-post")
        await _save(client, token, post.id, folder["id"])

        toggled = await _set_public(client, token, folder["id"], True)
        assert toggled.status_code == 200, toggled.text
        assert toggled.json() == {"id": folder["id"], "name": "Systems", "is_public": True}

        listed = await client.get(f"/api/readers/{reader_id}/lists")
        assert listed.status_code == 200
        assert listed.json() == {
            "items": [{"id": folder["id"], "name": "Systems", "count": 1}],
            "total": 1,
        }

        page = await client.get(f"/api/reading-lists/{folder['id']}")
        assert page.status_code == 200, page.text
        body = page.json()
        assert body["owner"]["id"] == reader_id
        assert body["owner"]["display_name"] == "List Owner"
        assert body["list"] == {"id": folder["id"], "name": "Systems"}
        assert [item["id"] for item in body["items"]] == [post.id]
        assert body["pagination"] == {"total": 1, "page": 1, "limit": 20, "total_pages": 1}
        assert "done" not in body["items"][0]

        # Unpublishing immediately removes both the public page and profile entry.
        await _set_public(client, token, folder["id"], False)
        assert (await client.get(f"/api/reading-lists/{folder['id']}")).status_code == 404
        assert (await client.get(f"/api/readers/{reader_id}/lists")).json()["total"] == 0

    async def test_only_publicly_visible_posts_are_listed_and_counted(self, client, db_session):
        token, reader_id = await _reader(client)
        folder = await _folder(client, token, "Visible")
        good = await _create_post(db_session, title="Good post")
        draft = await _create_post(db_session, draft=True)
        gone = await _create_post(db_session, title="Unpublished later")
        await _save(client, token, good.id, folder["id"])
        await _save(client, token, gone.id, folder["id"])
        # Drafts cannot be bookmarked at all; a saved post later unpublished
        # disappears from both the list page and its public count.
        assert (await client.put(f"{BOOKMARKS}/{draft.id}", headers=_auth(token))).status_code == 404
        gone.published = False
        await db_session.commit()
        await _set_public(client, token, folder["id"], True)

        page = (await client.get(f"/api/reading-lists/{folder['id']}")).json()
        assert [item["id"] for item in page["items"]] == [good.id]
        assert page["pagination"]["total"] == 1
        lists = (await client.get(f"/api/readers/{reader_id}/lists")).json()
        assert lists["items"][0]["count"] == 1

    async def test_scheduled_post_saved_before_publication_window_is_hidden(self, client, db_session):
        token, _rid = await _reader(client)
        folder = await _folder(client, token, "Scheduled")
        post = await _create_post(db_session, title="Scheduled later")
        await _save(client, token, post.id, folder["id"])
        # Save while public, then schedule it into the future (as the admin
        # editor can do after the bookmark exists).
        post.publish_at = utc_now_naive() + timedelta(days=2)
        await db_session.commit()
        await _set_public(client, token, folder["id"], True)

        page = (await client.get(f"/api/reading-lists/{folder['id']}")).json()
        assert page["items"] == []
        assert page["pagination"]["total"] == 0
        assert page["pagination"]["total_pages"] == 0

    async def test_pagination_and_rename_preserve_visibility(self, client, db_session):
        token, _rid = await _reader(client)
        folder = await _folder(client, token, "Paged")
        posts = []
        for i in range(3):
            post = await _create_post(db_session, title=f"Paged {i}", slug=f"paged-{i}")
            posts.append(post)
            await _save(client, token, post.id, folder["id"])
        await _set_public(client, token, folder["id"], True)

        renamed = await client.patch(f"{FOLDERS}/{folder['id']}", json={"name": "Renamed"}, headers=_auth(token))
        assert renamed.status_code == 200
        assert renamed.json() == {"id": folder["id"], "name": "Renamed", "is_public": True}

        first = (await client.get(f"/api/reading-lists/{folder['id']}?page=1&limit=2")).json()
        assert first["list"]["name"] == "Renamed"
        assert first["pagination"] == {"total": 3, "page": 1, "limit": 2, "total_pages": 2}
        assert len(first["items"]) == 2
        second = (await client.get(f"/api/reading-lists/{folder['id']}?page=2&limit=2")).json()
        assert second["pagination"]["page"] == 2
        assert len(second["items"]) == 1
        seen = {item["id"] for item in first["items"] + second["items"]}
        assert seen == {post.id for post in posts}

    async def test_empty_public_folder_returns_zero_total_pages(self, client):
        token, reader_id = await _reader(client)
        folder = await _folder(client, token, "Empty")
        await _set_public(client, token, folder["id"], True)
        page = await client.get(f"/api/reading-lists/{folder['id']}")
        assert page.status_code == 200
        assert page.json()["items"] == []
        assert page.json()["pagination"] == {
            "total": 0,
            "page": 1,
            "limit": 20,
            "total_pages": 0,
        }
        assert (await client.get(f"/api/readers/{reader_id}/lists")).json()["items"][0]["count"] == 0

    async def test_deleting_public_folder_and_unknown_owner_are_404(self, client):
        token, reader_id = await _reader(client)
        folder = await _folder(client, token, "Gone")
        await _set_public(client, token, folder["id"], True)
        assert (await client.delete(f"{FOLDERS}/{folder['id']}", headers=_auth(token))).status_code == 204
        assert (await client.get(f"/api/reading-lists/{folder['id']}")).status_code == 404
        assert (await client.get(f"/api/readers/{reader_id}/lists")).json() == {"items": [], "total": 0}
        assert (await client.get("/api/reading-lists/999999")).status_code == 404
        assert (await client.get("/api/readers/999999/lists")).status_code == 404

    async def test_other_folders_stay_private(self, client, db_session):
        token, reader_id = await _reader(client)
        public_folder = await _folder(client, token, "Public")
        private_folder = await _folder(client, token, "Private")
        post = await _create_post(db_session)
        await _save(client, token, post.id, public_folder["id"])
        await _set_public(client, token, public_folder["id"], True)

        lists = (await client.get(f"/api/readers/{reader_id}/lists")).json()
        assert [item["name"] for item in lists["items"]] == ["Public"]
        assert (await client.get(f"/api/reading-lists/{private_folder['id']}")).status_code == 404

    async def test_export_still_works_with_public_folder_flag(self, client, db_session):
        token, _rid = await _reader(client)
        folder = await _folder(client, token, "Exportable")
        post = await _create_post(db_session, title="Exported")
        await _save(client, token, post.id, folder["id"])
        await _set_public(client, token, folder["id"], True)
        bundle = await client.get(EXPORT, headers=_auth(token))
        assert bundle.status_code == 200
        assert bundle.json()["bookmarks"][0]["folder_name"] == "Exportable"
