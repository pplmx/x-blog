"""Reader cloud-synced post likes contract tests.

Signed-in readers get a durable, cross-device "posts I liked" surface — the
missing third pillar beside bookmarks and the reading-history trail
. A reader like persists in reader_post_likes (unique reader+post), a
re-like is idempotent (count bumps exactly once), an unlike removes the row
and decrements the public counter (floored), and the list only ever shows
*publicly visible* posts — liking a draft/scheduled post fails (no draft leak
on a read path), and un-publishing a post hides it from every like list.

Guest like behavior is untouched: POST /api/posts/{id}/like still increments
anonymously (client dedup) — this suite covers only the reader-authenticated
endpoints.
"""

LIKES = "/api/reader/me/likes"


async def _register(client, email="liker@example.com", password="readerpass123"):
    return await client.post(
        "/api/reader/register",
        json={"email": email, "password": password},
    )


async def _token(client, email="liker@example.com"):
    return (await _register(client, email=email)).json()["access_token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


_slug_counter = 0


async def _create_post(db_session, *, published=True, draft=False, **overrides):
    """Create a post directly via crud (bypasses the admin API for brevity)."""
    from app.schemas import PostCreate
    from app.services.posts import create_post

    global _slug_counter
    _slug_counter += 1
    payload = {
        "title": "Likeable post",
        "slug": f"likeable-{_slug_counter}",
        "content": "# Hello\n\nWorld",
        "published": False if draft else published,
        **overrides,
    }
    return await create_post(db_session, PostCreate(**payload))


class TestAuthRequired:
    async def test_list_requires_reader_token(self, client):
        resp = await client.get(LIKES)
        assert resp.status_code == 401

    async def test_admin_token_cannot_list_likes(self, client, admin_token):
        resp = await client.get(LIKES, headers=_auth(admin_token))
        assert resp.status_code == 401


class TestLikeAndList:
    async def test_like_returns_created_and_appears_in_list(self, client, db_session):
        token = await _token(client)
        post = await _create_post(db_session, title="First", slug="first-like-post")
        resp = await client.post(f"{LIKES}/{post.id}", headers=_auth(token))
        assert resp.status_code == 201, resp.text
        assert resp.json()["post_id"] == post.id
        assert resp.json()["already_existed"] is False

        listed = (await client.get(LIKES, headers=_auth(token))).json()
        assert listed["pagination"]["total"] == 1
        assert listed["items"][0]["id"] == post.id
        assert listed["items"][0]["title"] == "First"
        assert listed["items"][0]["slug"] == "first-like-post"

    async def test_like_is_idempotent_and_bumps_counter_once(self, client, db_session):
        token = await _token(client)
        post = await _create_post(db_session)
        post_slug = post.slug
        assert (await client.post(f"{LIKES}/{post.id}", headers=_auth(token))).status_code == 201
        # Second like of the same post: no duplicate, no double-count.
        resp = await client.post(f"{LIKES}/{post.id}", headers=_auth(token))
        assert resp.status_code == 200, resp.text
        assert resp.json()["already_existed"] is True
        assert (await client.get(LIKES, headers=_auth(token))).json()["pagination"]["total"] == 1
        # Public counter bumped exactly once for the single new like.
        detail = (await client.get(f"/api/posts/{post_slug}")).json()
        assert detail["likes"] == 1

    async def test_like_draft_rejected(self, client, db_session):
        token = await _token(client)
        post = await _create_post(db_session, slug="like-draft", draft=True)
        resp = await client.post(f"{LIKES}/{post.id}", headers=_auth(token))
        assert resp.status_code == 404  # draft invisible → no draft-existence oracle

    async def test_unknown_post_404(self, client):
        token = await _token(client)
        assert (await client.post(f"{LIKES}/999999", headers=_auth(token))).status_code == 404

    async def test_liked_post_hidden_once_unpublished(self, client, db_session):
        """A liked post that later loses visibility must vanish from the list
        (no draft leak on a read path), while the like row is kept."""
        from app.schemas import PostUpdate
        from app.services.posts import update_post

        token = await _token(client)
        post = await _create_post(db_session, slug="will-hide")
        assert (await client.post(f"{LIKES}/{post.id}", headers=_auth(token))).status_code == 201
        assert (await client.get(LIKES, headers=_auth(token))).json()["pagination"]["total"] == 1

        await update_post(db_session, post.id, PostUpdate(published=False))
        assert (await client.get(LIKES, headers=_auth(token))).json()["pagination"]["total"] == 0


class TestUnlike:
    async def test_unlike_removes_row_and_decrements_counter(self, client, db_session):
        token = await _token(client)
        post = await _create_post(db_session)
        post_slug = post.slug
        assert (await client.post(f"{LIKES}/{post.id}", headers=_auth(token))).status_code == 201
        assert (await client.get(f"/api/posts/{post_slug}")).json()["likes"] == 1

        resp = await client.delete(f"{LIKES}/{post.id}", headers=_auth(token))
        assert resp.status_code == 204, resp.text
        assert (await client.get(LIKES, headers=_auth(token))).json()["pagination"]["total"] == 0
        assert (await client.get(f"/api/posts/{post_slug}")).json()["likes"] == 0

    async def test_unlike_idempotent_no_teardown_below_zero(self, client, db_session):
        token = await _token(client)
        post = await _create_post(db_session)
        post_slug = post.slug
        # Never liked: deleting is a 204 no-op and must not tear the counter.
        assert (await client.delete(f"{LIKES}/{post.id}", headers=_auth(token))).status_code == 204
        assert (await client.get(f"/api/posts/{post_slug}")).json()["likes"] == 0

    async def test_like_then_unlike_then_relike(self, client, db_session):
        """A full round-trip: count 1 → 0 → 1, no drift."""
        token = await _token(client)
        post = await _create_post(db_session)
        # Snapshot the id: the client shares this fixture session, and the
        # unlike's ORM UPDATE expires the loaded Post row. A later post.id
        # access would then lazy-load outside the async greenlet
        # (MissingGreenlet) — the id itself is immutable and needs no reload.
        post_id = post.id
        post_slug = post.slug
        await client.post(f"{LIKES}/{post_id}", headers=_auth(token))
        await client.delete(f"{LIKES}/{post_id}", headers=_auth(token))
        resp = await client.post(f"{LIKES}/{post_id}", headers=_auth(token))
        assert resp.status_code == 201
        assert (await client.get(f"/api/posts/{post_slug}")).json()["likes"] == 1


class TestPagination:
    async def test_liked_posts_paginate_newest_first(self, client, db_session):
        token = await _token(client)
        posts = [await _create_post(db_session, title=f"Like {i}", slug=f"like-page-{i}") for i in range(3)]
        for p in posts:
            await client.post(f"{LIKES}/{p.id}", headers=_auth(token))

        page1 = (await client.get(f"{LIKES}?limit=2&page=1", headers=_auth(token))).json()
        page2 = (await client.get(f"{LIKES}?limit=2&page=2", headers=_auth(token))).json()
        assert len(page1["items"]) == 2
        assert len(page2["items"]) == 1
        assert page1["pagination"]["total"] == 3
        # Newest like first (ids descending).
        assert [p["id"] for p in page1["items"]] == [posts[2].id, posts[1].id]
        assert not {p["id"] for p in page1["items"]} & {p["id"] for p in page2["items"]}
