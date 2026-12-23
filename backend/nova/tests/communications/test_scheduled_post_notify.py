"""Contract tests for scheduled-post publish-time fan-out.

A post created as published-but-future ``publish_at`` becomes publicly visible
the moment the clock crosses ``publish_at``, but the create/update fan-outs run
at WRITE time only: create_post fires ``if is_publicly_visible`` (False while
the publish_at is still in the future) and update_post fires once on a
draft->visible transition — so a scheduled post crosses with no push, no
durable inbox row, and no email ever reaching its followers (there is
no background scheduler to notice the crossing).

This suite proves the fire-on-read sweep ``crud.maybe_notify_due_scheduled_posts``
(``new_post_notified_at`` stamp):

- claims a crossed-but-unannounced post exactly once from the public read paths
- performs the same batched fan-out as an immediate publish (durable inbox +
  per-kind kind semantics; push channel fires as well)
- never duplicates on repeat reads (durable stamp is cleared atomically)
- never fires before the crossing, never for drafts/private posts
- never double-fires a post that was announced at write time (immediate publish
  stamps itself so the sweep skips it)
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from tests.support import auth_header as _auth

NOTIFS = "/api/reader/me/notifications"


async def _register(client, email, password="readerpass123"):
    return await client.post("/api/reader/register", json={"email": email, "password": password})


async def _follow_category(client, token, cat_id):
    resp = await client.put(f"/api/reader/me/categories/{cat_id}/follow", headers=_auth(token))
    assert resp.status_code in (200, 201), resp.text


async def _follow_series(client, token, series_id):
    resp = await client.put(f"/api/reader/me/series/{series_id}/follow", headers=_auth(token))
    assert resp.status_code in (200, 201), resp.text


async def _create_scheduled_post(client, auth_headers, slug, publish_at, **overrides):
    body = {
        "title": slug,
        "slug": slug,
        "content": "c",
        "excerpt": "e",
        "published": True,
        "publish_at": publish_at.isoformat(),
        **overrides,
    }
    resp = await client.post("/api/posts", json=body, headers=auth_headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _cross_now(db_session, post_id):
    """Fast-forward a scheduled post's publish_at into the past, as if the
    clock had crossed it (server clock is not controllable from the test)."""
    from app import models
    from app.repositories.notifications import reset_read_sweep_throttle

    p = await db_session.get(models.Post, post_id)
    p.publish_at = (datetime.now(UTC) - timedelta(minutes=1)).replace(tzinfo=None)
    await db_session.commit()
    # Crossing is simulated out-of-band (bypassing write-time hooks); expire the
    # read-path throttle so the next public read acts like the first after it.
    reset_read_sweep_throttle()


async def _inbox_total(client, token):
    return (await client.get(NOTIFS, headers=_auth(token))).json()["total"]


class TestScheduledCrossing:
    async def test_crossing_fires_exactly_once_per_follower(self, client, db_session, auth_headers):
        from app import models

        token = (await _register(client, "sched@example.com")).json()["access_token"]
        cat = await client.post("/api/categories", json={"name": "Sched"}, headers=auth_headers)
        cat_id = cat.json()["id"]
        await _follow_category(client, token, cat_id)

        future = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None)
        post = await _create_scheduled_post(client, auth_headers, "sched-cross", future, category_id=cat_id)
        assert await _inbox_total(client, token) == 0

        await _cross_now(db_session, post["id"])

        # The first public read after the crossing triggers the fan-out.
        assert (await client.get(f"/api/posts/{post['slug']}")).status_code == 200
        inbox = (await client.get(NOTIFS, headers=_auth(token))).json()
        assert inbox["total"] == 1
        assert inbox["items"][0]["kind"] == "new_post"
        assert inbox["items"][0]["url"] == "/posts/sched-cross"

        # The durable stamp persists: a second read fires nothing new.
        assert (await db_session.get(models.Post, post["id"])).new_post_notified_at is not None
        assert (await client.get(f"/api/posts/{post['slug']}")).status_code == 200
        assert await _inbox_total(client, token) == 1

    async def test_list_path_also_fires_the_sweep(self, client, db_session, auth_headers):
        token = (await _register(client, "sched-list@example.com")).json()["access_token"]
        cat = await client.post("/api/categories", json={"name": "SchedL"}, headers=auth_headers)
        cat_id = cat.json()["id"]
        await _follow_category(client, token, cat_id)

        future = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None)
        post = await _create_scheduled_post(client, auth_headers, "sched-list", future, category_id=cat_id)
        await _cross_now(db_session, post["id"])

        assert (await client.get("/api/posts", params={"limit": 10})).status_code == 200
        assert await _inbox_total(client, token) == 1

    async def test_crossing_invalidates_cached_post_list(self, client, db_session, auth_headers):
        """A publish_at crossing must evict cached public projections.

        The cached list was warmed while the scheduled post was still hidden;
        the sweep that claims the crossing must drop the cache before serving
        the next read, otherwise the now-public post stayed invisible for the
        full cache TTL.
        """
        from datetime import UTC, datetime, timedelta

        future = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None)
        post = await _create_scheduled_post(client, auth_headers, "sched-cache", future)

        warmed = await client.get("/api/posts", params={"limit": 10})
        assert warmed.status_code == 200
        assert post["slug"] not in [item["slug"] for item in warmed.json()["items"]]

        await _cross_now(db_session, post["id"])
        assert (await client.get(f"/api/posts/{post['slug']}")).status_code == 200

        refreshed = await client.get("/api/posts", params={"limit": 10})
        assert refreshed.status_code == 200
        assert post["slug"] in [item["slug"] for item in refreshed.json()["items"]]

    async def test_follows_feed_path_also_fires_the_sweep(self, client, db_session, auth_headers):
        """The follower's own aggregation surface (/follows) is the most likely
        place a follower notices a crossed post — it must fire the fan-out too
        , not silently surface the post with no notification."""
        token = (await _register(client, "sched-follows@example.com")).json()["access_token"]
        cat = await client.post("/api/categories", json={"name": "SchedFF"}, headers=auth_headers)
        cat_id = cat.json()["id"]
        await _follow_category(client, token, cat_id)

        future = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None)
        post = await _create_scheduled_post(client, auth_headers, "sched-follows", future, category_id=cat_id)
        await _cross_now(db_session, post["id"])

        assert (await client.get("/api/reader/me/follows-feed", headers=_auth(token))).status_code == 200
        assert await _inbox_total(client, token) == 1
        # Repeat read after the stamp does not duplicate.
        assert (await client.get("/api/reader/me/follows-feed", headers=_auth(token))).status_code == 200
        assert await _inbox_total(client, token) == 1

    async def test_search_path_also_fires_the_sweep(self, client, db_session, auth_headers):
        from app import models

        token = (await _register(client, "sched-search@example.com")).json()["access_token"]
        cat = await client.post("/api/categories", json={"name": "SchedS"}, headers=auth_headers)
        cat_id = cat.json()["id"]
        await _follow_category(client, token, cat_id)

        future = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None)
        post = await _create_scheduled_post(client, auth_headers, "sched-search-me", future, category_id=cat_id)
        await _cross_now(db_session, post["id"])

        resp = await client.get("/api/search", params={"q": "sched-search-me"})
        assert resp.status_code == 200, resp.text
        assert await _inbox_total(client, token) == 1
        assert (await db_session.get(models.Post, post["id"])).new_post_notified_at is not None
        # The exact search term 'sched-search-me' also appears in the post's
        # slug so a tokenized search matches; a second search fires nothing.
        assert (await client.get("/api/search", params={"q": "sched-search-me"})).status_code == 200
        assert await _inbox_total(client, token) == 1

    async def test_category_feed_path_also_fires_the_sweep(self, client, db_session, auth_headers):
        token = (await _register(client, "sched-rsscat@example.com")).json()["access_token"]
        cat = await client.post("/api/categories", json={"name": "SchedRC", "slug": "sched-rc"}, headers=auth_headers)
        cat_id = cat.json()["id"]
        await _follow_category(client, token, cat_id)

        future = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None)
        post = await _create_scheduled_post(client, auth_headers, "sched-rsscat", future, category_id=cat_id)
        await _cross_now(db_session, post["id"])

        resp = await client.get("/rss/category/SchedRC.xml")
        assert resp.status_code == 200, resp.text
        assert await _inbox_total(client, token) == 1

    async def test_series_follow_gets_series_new_part_kind(self, client, db_session, auth_headers):
        token = (await _register(client, "sched-series@example.com")).json()["access_token"]
        series = await client.post(
            "/api/series",
            json={"title": "SchedSeries", "slug": "sched-series", "description": "d"},
            headers=auth_headers,
        )
        assert series.status_code == 201, series.text
        await _follow_series(client, token, series.json()["id"])

        future = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None)
        post = await _create_scheduled_post(client, auth_headers, "sched-s1", future, series_id=series.json()["id"])
        await _cross_now(db_session, post["id"])

        assert (await client.get(f"/api/posts/{post['slug']}")).status_code == 200
        inbox = (await client.get(NOTIFS, headers=_auth(token))).json()
        assert inbox["total"] == 1
        assert inbox["items"][0]["kind"] == "series_new_part"
        assert inbox["items"][0]["url"] == "/posts/sched-s1"

    async def test_push_channel_fires_at_crossing(self, client, db_session, auth_headers):
        # A reader-bound push subscription with want_new_posts on, no follow
        # needed (all-posts push reaches every subscription).
        (await _register(client, "sched-push@example.com")).json()["access_token"]
        from tests.communications.test_push_new_posts import _subscribe_body

        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))

        future = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None)
        post = await _create_scheduled_post(client, auth_headers, "sched-push", future)
        assert (await client.get(f"/api/posts/{post['slug']}")).status_code == 404  # invisible before crossing
        await _cross_now(db_session, post["id"])

        with patch("app.infra.webpush.send_push") as mock_send:
            assert (await client.get(f"/api/posts/{post['slug']}")).status_code == 200

        assert mock_send.call_count == 1
        # Repeat read after the stamp does not push again.
        with patch("app.infra.webpush.send_push") as mock_send2:
            assert (await client.get(f"/api/posts/{post['slug']}")).status_code == 200
        assert mock_send2.call_count == 0


class TestNoPrematureFire:
    async def test_future_scheduled_fires_nothing_before_crossing(self, client, db_session, auth_headers):
        from app import models

        token = (await _register(client, "sched-future@example.com")).json()["access_token"]
        cat = await client.post("/api/categories", json={"name": "SchedF"}, headers=auth_headers)
        cat_id = cat.json()["id"]
        await _follow_category(client, token, cat_id)

        future = (datetime.now(UTC) + timedelta(days=1)).replace(tzinfo=None)
        post = await _create_scheduled_post(client, auth_headers, "sched-future", future)

        # Invisible to the public and totally silent.
        assert (await client.get(f"/api/posts/{post['slug']}")).status_code == 404
        assert (await client.get("/api/posts", params={"limit": 10})).status_code == 200
        assert await _inbox_total(client, token) == 0
        assert (await db_session.get(models.Post, post["id"])).new_post_notified_at is None

    async def test_draft_scheduled_never_fires(self, client, db_session, auth_headers):
        from app import models

        token = (await _register(client, "sched-draft@example.com")).json()["access_token"]
        cat = await client.post("/api/categories", json={"name": "SchedD"}, headers=auth_headers)
        cat_id = cat.json()["id"]
        await _follow_category(client, token, cat_id)

        past = (datetime.now(UTC) - timedelta(days=1)).replace(tzinfo=None)
        body = {
            "title": "sched-draft",
            "slug": "sched-draft",
            "content": "c",
            "published": False,
            "publish_at": past.isoformat(),
        }
        resp = await client.post("/api/posts", json=body, headers=auth_headers)
        assert resp.status_code == 201, resp.text
        post_id = resp.json()["id"]

        # Crossing with published=False stays private: detail 404, sweep silent.
        assert (await client.get("/api/posts/sched-draft")).status_code == 404
        assert (await client.get("/api/posts", params={"limit": 10})).status_code == 200
        assert await _inbox_total(client, token) == 0
        assert (await db_session.get(models.Post, post_id)).new_post_notified_at is None


class TestNoDoubleFire:
    async def test_immediately_visible_post_stamps_itself_no_double(self, client, db_session, auth_headers):
        """A post that is publicly visible at WRITE time (published with a past
        publish_at = backdated) is announced by create_post immediately — the
        stamp must be set there too, so the crossing sweep later skips it."""
        from app import models

        token = (await _register(client, "sched-immed@example.com")).json()["access_token"]
        cat = await client.post("/api/categories", json={"name": "SchedI"}, headers=auth_headers)
        cat_id = cat.json()["id"]
        await _follow_category(client, token, cat_id)

        past = (datetime.now(UTC) - timedelta(days=1)).replace(tzinfo=None)
        post = await _create_scheduled_post(client, auth_headers, "sched-immed", past, category_id=cat_id)
        assert await _inbox_total(client, token) == 1  # immediate fan-out happened

        p = await db_session.get(models.Post, post["id"])
        assert p.new_post_notified_at is not None  # stamped so the sweep skips it

        # Reads and the bare sweep must not re-fire.
        assert (await client.get(f"/api/posts/{post['slug']}")).status_code == 200
        assert (await client.get("/api/posts", params={"limit": 10})).status_code == 200
        assert await _inbox_total(client, token) == 1

    async def test_update_instead_of_create_path_is_not_double_fired(self, client, db_session, auth_headers):
        """A post created as a draft, scheduled-future, then updated to be
        visible-at-write gets the fan-out from update_post (stamped there); a
        subsequent sweep must not re-fire."""
        from app import models

        token = (await _register(client, "sched-upd@example.com")).json()["access_token"]
        cat = await client.post("/api/categories", json={"name": "SchedU"}, headers=auth_headers)
        cat_id = cat.json()["id"]
        await _follow_category(client, token, cat_id)

        resp = await client.post(
            "/api/posts",
            json={"title": "d", "slug": "sched-upd-draft", "content": "c", "published": False, "category_id": cat_id},
            headers=auth_headers,
        )
        post_id = resp.json()["id"]
        # Schedule it for the future while still a draft (no fan-out).
        await client.put(
            f"/api/posts/{post_id}",
            json={"published": False, "publish_at": (datetime.now(UTC) + timedelta(days=1)).isoformat()},
            headers=auth_headers,
        )
        assert await _inbox_total(client, token) == 0

        # Backdate the schedule (crossing) BEFORE making it public: update_post's
        # transition fires the fan-out now and stamps the post.
        await client.put(
            f"/api/posts/{post_id}",
            json={"published": True, "publish_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat()},
            headers=auth_headers,
        )
        assert await _inbox_total(client, token) == 1
        assert (await db_session.get(models.Post, post_id)).new_post_notified_at is not None

        # Sweep and reads do not duplicate.
        assert (await client.get("/api/posts/sched-upd-draft")).status_code == 200
        assert (await client.get("/api/posts", params={"limit": 10})).status_code == 200
        assert await _inbox_total(client, token) == 1

    async def test_admin_editor_publish_is_stamped_no_double(self, client, db_session, auth_headers):
        """The admin editor's PUT /api/admin/posts/{id} is the front-most publish
        path; it fans out directly (not via crud.update_post), so it must stamp
        the same exactly-once guard — a crossed scheduled post published there
        gets one fan-out, never a second from the fire-on-read sweep."""
        from app import models

        token = (await _register(client, "sched-admin@example.com")).json()["access_token"]
        cat = await client.post("/api/categories", json={"name": "SchedA"}, headers=auth_headers)
        cat_id = cat.json()["id"]
        await _follow_category(client, token, cat_id)

        resp = await client.post(
            "/api/posts",
            json={"title": "d", "slug": "sched-admin-d", "content": "c", "published": False, "category_id": cat_id},
            headers=auth_headers,
        )
        post_id = resp.json()["id"]
        # Schedule it for the future while still a draft (no fan-out).
        await client.put(
            f"/api/posts/{post_id}",
            json={"publish_at": (datetime.now(UTC) + timedelta(days=1)).isoformat()},
            headers=auth_headers,
        )
        assert await _inbox_total(client, token) == 0
        await _cross_now(db_session, post_id)

        # Admin editor publishes the (now crossed) scheduled post: draft->visible
        # transition fans out exactly once and stamps the row.
        resp = await client.put(f"/api/admin/posts/{post_id}", json={"published": True}, headers=auth_headers)
        assert resp.status_code == 200, resp.text
        assert await _inbox_total(client, token) == 1
        assert (await db_session.get(models.Post, post_id)).new_post_notified_at is not None

        # Sweep on a public read must not duplicate the admin-editor fan-out.
        assert (await client.get("/api/posts/sched-admin-d")).status_code == 200
        assert (await client.get("/api/posts", params={"limit": 10})).status_code == 200
        assert await _inbox_total(client, token) == 1


async def test_read_sweep_claims_a_bounded_batch(db_session, monkeypatch):
    """A public read must not fan out an unbounded backlog.

    The periodic worker still passes limit=None and drains everything; the
    read fallback leaves the remaining due posts for later sweeps.
    """
    from datetime import UTC, datetime, timedelta

    from app import models
    from app.repositories import notifications as notif

    async def noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(notif, "record_new_post_notifications", noop)
    monkeypatch.setattr(notif, "dispatch_new_post", noop)
    monkeypatch.setattr(notif, "dispatch_newsletter_new_post", noop)

    past = (datetime.now(UTC) - timedelta(minutes=1)).replace(tzinfo=None)
    for index in range(7):
        db_session.add(
            models.Post(
                title=f"bounded-{index}",
                slug=f"sched-bounded-{index}",
                content="c",
                published=True,
                publish_at=past,
                created_at=past,
            )
        )
    await db_session.commit()

    assert await notif.maybe_notify_due_scheduled_posts(db_session) == 5
    assert await notif.maybe_notify_due_scheduled_posts(db_session) == 2
    assert await notif.maybe_notify_due_scheduled_posts(db_session) == 0


async def test_stamp_due_scheduled_posts_before_cutoff(db_session):
    """The deploy cutoff suppresses only historical due posts, once."""
    from app import models
    from app.repositories import notifications as notif

    now = datetime.now(UTC).replace(tzinfo=None)
    due = models.Post(
        title="cutover-due",
        slug="cutover-due",
        content="c",
        published=True,
        publish_at=now - timedelta(days=1),
    )
    future = models.Post(
        title="cutover-future",
        slug="cutover-future",
        content="c",
        published=True,
        publish_at=now + timedelta(days=1),
    )
    draft = models.Post(
        title="cutover-draft",
        slug="cutover-draft",
        content="c",
        published=False,
        publish_at=now - timedelta(days=1),
    )
    stamped = models.Post(
        title="cutover-stamped",
        slug="cutover-stamped",
        content="c",
        published=True,
        publish_at=now - timedelta(days=1),
        new_post_notified_at=now,
    )
    db_session.add_all([due, future, draft, stamped])
    await db_session.commit()

    assert await notif.stamp_due_scheduled_posts_before(db_session, now, dry_run=True) == 1
    await db_session.refresh(due)
    assert due.new_post_notified_at is None

    assert await notif.stamp_due_scheduled_posts_before(db_session, now) == 1
    await db_session.refresh(due)
    assert due.new_post_notified_at is not None
    assert await notif.stamp_due_scheduled_posts_before(db_session, now) == 0
