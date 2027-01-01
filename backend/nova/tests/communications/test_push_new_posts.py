"""Contract tests for new-post Web Push notifications.

Covers:
- subscribe carries want_new_posts / new_post_category_id prefs (defaults False/None,
  unknown category -> 422, resubscribe upserts prefs).
- publishing a post fans out to opted-in subscriptions only, scoped by
  followed category (category match, category-less posts reach only
  all-posts subscribers), with dead-endpoint retirement and fail-closed
  behaviour when VAPID is unconfigured.
- the fan-out fires only on the draft/scheduled -> published transition
  (create-as-published, or an update that makes the post visible), never
  on draft creation, scheduled future posts, or edits of already-published
  posts.
"""

from datetime import UTC, datetime, timedelta
from typing import NoReturn
from unittest.mock import patch

from sqlalchemy import func, select

from app.core.config import settings
from app.core.encoding import b64url_encode

ENDPOINT = "https://updates.push.services.mozilla.com/wpush/v2/AAAAAAAAAAAAAAAAAAAA"
OTHER = "https://fcm.googleapis.com/fcm/send/BBBBBBBBBBBBBBBBBBBBBBBB"


def _subscribe_body(endpoint: str = ENDPOINT, prefix: int = 4, **extra) -> dict:
    point = b"\x04" + bytes([prefix] * 32) + bytes([prefix + 1] * 32)
    keys = {"p256dh": b64url_encode(point), "auth": b64url_encode(bytes([prefix]) * 16)}
    return {"endpoint": endpoint, "keys": keys, **extra}


async def _create_category(client, auth_headers, name: str) -> int:
    resp = await client.post("/api/categories", json={"name": name, "slug": name.lower()}, headers=auth_headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _create_post(client, auth_headers, slug: str = "np-post", **payload) -> None:
    body = {
        "title": f"T {slug}",
        "slug": slug,
        "content": "content",
        "excerpt": "excerpt",
        "published": True,
        **payload,
    }
    resp = await client.post("/api/posts", json=body, headers=auth_headers)
    assert resp.status_code == 201, resp.text


async def _update_post(client, auth_headers, post_id: int, **payload) -> None:
    resp = await client.put(f"/api/posts/{post_id}", json=payload, headers=auth_headers)
    assert resp.status_code == 200, resp.text


class TestSubscribePrefs:
    async def test_defaults_to_off(self, client, db_session):
        from app import models

        await client.post("/api/push/subscribe", json=_subscribe_body())
        row = (await db_session.execute(select(models.PushSubscription))).scalar_one()
        assert row.want_new_posts is False
        assert row.new_post_category_id is None

    async def test_stores_new_post_prefs(self, client, db_session, auth_headers):
        from app import models

        cat_id = await _create_category(client, auth_headers, "推送分类")
        await client.post(
            "/api/push/subscribe",
            json=_subscribe_body(want_new_posts=True, new_post_category_id=cat_id),
        )
        row = (await db_session.execute(select(models.PushSubscription))).scalar_one()
        assert row.want_new_posts is True
        assert row.new_post_category_id == cat_id

    async def test_rejects_unknown_category(self, client):
        resp = await client.post(
            "/api/push/subscribe",
            json=_subscribe_body(want_new_posts=True, new_post_category_id=999999),
        )
        assert resp.status_code == 422

    async def test_rejects_out_of_range_category_id(self, client):
        resp = await client.post(
            "/api/push/subscribe",
            json=_subscribe_body(want_new_posts=True, new_post_category_id=2_147_483_648),
        )
        assert resp.status_code == 422

    async def test_resubscribe_upserts_prefs(self, client, db_session, auth_headers):
        from app import models

        cat_id = await _create_category(client, auth_headers, "再订阅")
        await client.post("/api/push/subscribe", json=_subscribe_body())
        first = (await db_session.execute(select(models.PushSubscription))).scalar_one().id
        await client.post(
            "/api/push/subscribe",
            json=_subscribe_body(want_new_posts=True, new_post_category_id=cat_id),
        )
        assert (await db_session.execute(select(func.count()).select_from(models.PushSubscription))).scalar_one() == 1
        row = (await db_session.execute(select(models.PushSubscription))).scalar_one()
        assert row.id == first
        assert row.want_new_posts is True
        assert row.new_post_category_id == cat_id


class TestPublishFanOut:
    async def test_publishes_to_opted_in_only(self, client, auth_headers, db_session):
        # One all-posts subscriber, one who never opted in.
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))
        await client.post("/api/push/subscribe", json=_subscribe_body(endpoint=OTHER, prefix=8))

        captured = []
        with patch("app.infra.webpush.send_push") as mock_send:
            mock_send.side_effect = lambda **kw: captured.append(kw["payload"])
            await _create_post(client, auth_headers, slug="np-only-opted")

        assert mock_send.call_count == 1
        assert captured[0]["title"] == settings.post_notification_title
        assert captured[0]["url"] == "/posts/np-only-opted"

    async def test_category_scope_matches_only_followed_category(self, client, auth_headers, db_session):
        cat_a = await _create_category(client, auth_headers, "A类")
        cat_b = await _create_category(client, auth_headers, "B类")
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True, new_post_category_id=cat_a))
        await client.post(
            "/api/push/subscribe",
            json=_subscribe_body(endpoint=OTHER, prefix=8, want_new_posts=True, new_post_category_id=cat_b),
        )

        with patch("app.infra.webpush.send_push") as mock_send:
            await _create_post(client, auth_headers, slug="in-cat-a", category_id=cat_a)
        assert mock_send.call_count == 1
        call = mock_send.call_args.kwargs["payload"]
        assert call["url"] == "/posts/in-cat-a"

    async def test_category_scope_also_receives_from_all_posts_subscriber(self, client, auth_headers):
        cat_a = await _create_category(client, auth_headers, "C类")
        # Followed-category (cat_a) + a global all-posts subscriber.
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True, new_post_category_id=cat_a))
        await client.post(
            "/api/push/subscribe",
            json=_subscribe_body(endpoint=OTHER, prefix=8, want_new_posts=True),
        )

        with patch("app.infra.webpush.send_push") as mock_send:
            await _create_post(client, auth_headers, slug="in-cat-c", category_id=cat_a)
        assert mock_send.call_count == 2

    async def test_category_less_post_reaches_only_all_posts_subscribers(self, client, auth_headers):
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True, new_post_category_id=777))
        await client.post(
            "/api/push/subscribe",
            json=_subscribe_body(endpoint=OTHER, prefix=8, want_new_posts=True),
        )

        with patch("app.infra.webpush.send_push") as mock_send:
            await _create_post(client, auth_headers, slug="no-category")
        assert mock_send.call_count == 1
        assert mock_send.call_args.kwargs["payload"]["url"] == "/posts/no-category"

    async def test_reader_bound_subscriber_with_new_post_pref_off_is_skipped(self, client, auth_headers):
        # A reader-bound push subscription is dropped when that reader turns
        # the 'new_post' notification kind off: the opt-out
        # gates both the durable inbox row and the browser push.
        reg = await client.post(
            "/api/reader/register",
            json={"email": "push-pref-off@example.com", "password": "readerpass123"},
        )
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True), headers=headers)
        resp = await client.patch(
            "/api/reader/me/notification-preferences",
            json={"kind": "new_post", "enabled": False},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text

        with patch("app.infra.webpush.send_push") as mock_send:
            await _create_post(client, auth_headers, slug="pref-off-post")
        assert mock_send.call_count == 0

    async def test_reader_bound_subscriber_with_pref_on_still_receives(self, client, auth_headers):
        # Positive control: the default (all-on) pref keeps the reader-bound
        # subscription in the fan-out — the opt-out is opt-in to opt out.
        reg = await client.post(
            "/api/reader/register",
            json={"email": "push-pref-on@example.com", "password": "readerpass123"},
        )
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True), headers=headers)

        with patch("app.infra.webpush.send_push") as mock_send:
            await _create_post(client, auth_headers, slug="pref-on-post")
        assert mock_send.call_count == 1

    async def test_draft_create_does_not_notify(self, client, auth_headers):
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))
        with patch("app.infra.webpush.send_push") as mock_send:
            await _create_post(client, auth_headers, slug="draft", published=False)
        assert mock_send.call_count == 0

    async def test_scheduled_future_post_does_not_notify(self, client, auth_headers):
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))
        future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        with patch("app.infra.webpush.send_push") as mock_send:
            await _create_post(client, auth_headers, slug="scheduled", publish_at=future)
        assert mock_send.call_count == 0

    async def test_draft_to_published_transition_notifies(self, client, auth_headers):
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))
        resp = await client.post(
            "/api/posts",
            json={
                "title": "draft later",
                "slug": "draft-later",
                "content": "c",
                "published": False,
            },
            headers=auth_headers,
        )
        post_id = resp.json()["id"]
        with patch("app.infra.webpush.send_push") as mock_send:
            await _update_post(client, auth_headers, post_id, published=True)
        assert mock_send.call_count == 1

    async def test_edit_of_published_post_does_not_re_notify(self, client, auth_headers):
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))
        resp = await client.post(
            "/api/posts",
            json={"title": "pub", "slug": "pub-post", "content": "c", "published": True},
            headers=auth_headers,
        )
        post_id = resp.json()["id"]
        with patch("app.infra.webpush.send_push") as mock_send:
            await _update_post(client, auth_headers, post_id, content="edited")
        assert mock_send.call_count == 0

    async def test_admin_editor_publish_fans_out(self, client, auth_headers):
        """The admin editor's PUT /api/admin/posts/{id} is the primary publish
        path — a draft→published transition made there must fan out exactly like
        the /api/posts update path (regression: it used to skip the fan-out, so
        an editor-published post notified nobody)."""
        # auth_headers is the ADMIN token; the admin editor publishes via PUT
        # /api/admin/posts/{id}, not /api/posts/{id}.
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))
        resp = await client.post(
            "/api/admin/posts",
            json={"title": "editor draft", "slug": "editor-draft", "content": "c", "published": False},
            headers=auth_headers,
        )
        assert resp.status_code == 201, resp.text
        post_id = resp.json()["id"]
        with patch("app.infra.webpush.send_push") as mock_send:
            publish = await client.put(
                f"/api/admin/posts/{post_id}",
                json={"published": True},
                headers=auth_headers,
            )
            assert publish.status_code == 200, publish.text
        assert mock_send.call_count == 1

    async def test_admin_editor_edit_of_published_does_not_re_notify(self, client, auth_headers):
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))
        resp = await client.post(
            "/api/admin/posts",
            json={"title": "editor pub", "slug": "editor-pub", "content": "c", "published": True},
            headers=auth_headers,
        )
        post_id = resp.json()["id"]
        with patch("app.infra.webpush.send_push") as mock_send:
            edit = await client.put(
                f"/api/admin/posts/{post_id}",
                json={"content": "edited"},
                headers=auth_headers,
            )
            assert edit.status_code == 200, edit.text
        assert mock_send.call_count == 0

    async def test_dead_endpoint_retired_on_publish(self, client, auth_headers, db_session):
        from pywebpush import WebPushException

        from app import models

        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))

        def _gone(**_) -> NoReturn:
            class GoneResponse:
                status_code = 410

            raise WebPushException("gone", response=GoneResponse())

        with patch("app.infra.webpush.send_push", side_effect=_gone):
            await _create_post(client, auth_headers, slug="dead-sub")
        assert (await db_session.execute(select(func.count()).select_from(models.PushSubscription))).scalar_one() == 0

    async def test_binding_restamp_without_prefs_preserves_existing_preferences(self, client, db_session):
        from app import models

        reg = await client.post(
            "/api/reader/register",
            json={"email": "restamp-prefs@example.com", "password": "readerpass123"},
        )
        assert reg.status_code == 201, reg.text
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        subscribed = await client.post(
            "/api/push/subscribe", json=_subscribe_body(want_new_posts=True), headers=headers
        )
        assert subscribed.status_code == 200, subscribed.text
        body = _subscribe_body()
        body.pop("want_new_posts", None)
        body.pop("new_post_category_id", None)
        restamped = await client.post("/api/push/subscribe", json=body, headers=headers)
        assert restamped.status_code == 200, restamped.text
        row = (
            await db_session.execute(
                select(models.PushSubscription).where(models.PushSubscription.endpoint == ENDPOINT)
            )
        ).scalar_one()
        assert row.want_new_posts is True

    async def test_retry_rechecks_subscription_preference(self, client, auth_headers, db_session, monkeypatch):
        from app import models
        from app.ops import periodic

        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))
        subscription = (
            await db_session.execute(
                select(models.PushSubscription).where(models.PushSubscription.endpoint == ENDPOINT)
            )
        ).scalar_one()
        subscription.want_new_posts = False
        await db_session.commit()
        await _create_post(client, auth_headers, slug="retry-scope-post")
        post = (
            await db_session.execute(select(models.Post).where(models.Post.slug == "retry-scope-post"))
        ).scalar_one()

        class _SessionContext:
            async def __aenter__(self):
                return db_session

            async def __aexit__(self, *_args):
                return False

        monkeypatch.setattr(periodic, "AsyncSessionLocal", lambda: _SessionContext())
        with patch("app.infra.webpush.send_push") as mock_send:
            result = await periodic.retry_new_post_push(post.id, [ENDPOINT])
        assert mock_send.call_count == 0
        assert result["sent"] == 0

    async def test_fails_closed_when_unconfigured(self, client, auth_headers, monkeypatch):
        await client.post("/api/push/subscribe", json=_subscribe_body(want_new_posts=True))
        monkeypatch.delenv("VAPID_PUBLIC_KEY", raising=False)
        monkeypatch.delenv("VAPID_PRIVATE_KEY", raising=False)
        with patch("app.infra.webpush.send_push") as mock_send:
            await _create_post(client, auth_headers, slug="unconfigured")
        assert mock_send.call_count == 0
