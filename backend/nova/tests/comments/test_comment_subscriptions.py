"""Comment-thread subscription contract tests.

A signed-in reader can follow a post's comment thread (``comment_subscriptions``)
and receive a Web Push each time a *new* comment is approved — distinct from
reply notifications, which only target the author of the replied-to
comment. This suite pins the reader-scoped API and the approval fan-out:

- anonymous readers see ``subscribed: false``; only a reader can subscribe;
- subscribe/unsubscribe are idempotent, and private/scheduled/unknown posts
  are uniformly 404 (no draft-existence oracle, same guard as bookmarks);
- the account list shows only publicly-visible followed posts (a followed post
  that turns into a draft stops appearing, and its status read is 404);
- fan-out fires at APPROVAL, targets every follower's push subscriptions,
  deep-links to the new approved comment, excludes the comment's own author
  and (for a reply) the already-notified replied-to reader — who gets exactly
  one push, not two;
- best effort: unconfigured VAPID is a silent no-op; dead (404/410) push
  subscriptions are retired without failing the approval.
"""

from unittest.mock import patch

from sqlalchemy import func, select

from app.schemas import PostCreate
from tests.support import auth_header as _auth


async def _create_post(db_session, slug="thread-sub-post", published=True):
    from app.services.posts import create_post

    return await create_post(
        db_session,
        PostCreate(title="Thread sub post", slug=slug, content="# Hi", published=published),
    )


async def _register(client, email="sub-a@example.com", display_name="A"):
    return await client.post(
        "/api/reader/register",
        json={"email": email, "password": "readerpass123", "display_name": display_name},
    )


async def _token(client, **kw):
    return (await _register(client, **kw)).json()["access_token"]


async def _subscribe(client, endpoint="https://fcm.googleapis.com/fcm/send/abc", headers=None):
    import base64

    from cryptography.hazmat.primitives.asymmetric import ec

    k = ec.generate_private_key(ec.SECP256R1())
    p = k.public_key().public_numbers()
    raw = b"\x04" + p.x.to_bytes(32, "big") + p.y.to_bytes(32, "big")
    p256dh = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    auth_ = base64.urlsafe_b64encode(b"\x00" * 16).rstrip(b"=").decode()
    return await client.post(
        "/api/push/subscribe",
        json={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth_}},
        headers=headers,
    )


async def _follow(client, post_id, token):
    return await client.put(f"/api/posts/{post_id}/subscription", headers=_auth(token))


async def _status(client, post_id, token=None):
    return await client.get(f"/api/posts/{post_id}/subscription", headers=_auth(token) if token else None)


async def _comment(client, post_id, token=None, content="new comment", parent_id=None):
    return await client.post(
        f"/api/comments/post/{post_id}",
        json={"nickname": "C", "email": "c@example.com", "content": content, "parent_id": parent_id},
        headers=_auth(token) if token else None,
    )


async def _approve(client, comment_id, approved=True, auth_headers=None):
    return await client.patch(
        f"/api/comments/{comment_id}/approve",
        json={"approved": approved},
        headers=auth_headers or {},
    )


class TestSubscribeToggleStatus:
    async def test_anonymous_status_is_false(self, client, db_session):
        post = await _create_post(db_session)
        resp = await _status(client, post.id)
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"post_id": post.id, "subscribed": False}

    async def test_status_404_for_private_or_unknown_post(self, client, db_session):
        draft = await _create_post(db_session, slug="thread-draft", published=False)
        assert (await _status(client, draft.id)).status_code == 404
        assert (await _status(client, 999999)).status_code == 404

    async def test_reader_subscribe_idempotent_single_row(self, client, db_session):
        from app import models

        post = await _create_post(db_session)
        token = await _token(client)
        r1 = await _follow(client, post.id, token)
        r2 = await _follow(client, post.id, token)
        # First subscribe is 201; a re-subscribe is 200 (idempotent, matching
        # the bookmark PUT contract).
        assert r1.status_code == 201, r1.text
        assert r2.status_code == 200, r2.text
        assert (
            await db_session.execute(
                select(func.count())
                .select_from(models.CommentSubscription)
                .where(models.CommentSubscription.post_id == post.id)
            )
        ).scalar() == 1
        assert (await _status(client, post.id, token)).json()["subscribed"] is True

    async def test_anonymous_subscribe_and_delete_are_401(self, client, db_session):
        post = await _create_post(db_session)
        assert (await _follow(client, post.id, token=None)).status_code in (401, 403)
        assert (await client.delete(f"/api/posts/{post.id}/subscription")).status_code in (401, 403)

    async def test_unsubscribe_idempotent_and_flips_status(self, client, db_session):
        post = await _create_post(db_session)
        token = await _token(client)
        await _follow(client, post.id, token)
        assert (await _status(client, post.id, token)).json()["subscribed"] is True
        assert (await client.delete(f"/api/posts/{post.id}/subscription", headers=_auth(token))).status_code == 204
        assert (await client.delete(f"/api/posts/{post.id}/subscription", headers=_auth(token))).status_code == 204
        assert (await _status(client, post.id, token)).json()["subscribed"] is False

    async def test_account_list_omits_non_public_posts(self, client, db_session):
        from app.schemas import PostUpdate

        post = await _create_post(db_session, slug="thread-visible")
        token = await _token(client)
        await _follow(client, post.id, token)
        listed = await client.get("/api/reader/me/post-subscriptions", headers=_auth(token))
        assert listed.status_code == 200, listed.text
        assert listed.json()["total"] == 1
        assert listed.json()["items"][0]["slug"] == "thread-visible"

        # The post becomes a draft -> the read path must not leak it.
        from app.services import posts as crud

        await crud.update_post(db_session, post.id, PostUpdate(published=False))
        relisted = await client.get("/api/reader/me/post-subscriptions", headers=_auth(token))
        assert relisted.json()["total"] == 0
        # And the status read now 404s (private), so the anonymous-visible
        # rule matches bookmarks/comments exactly.
        assert (await _status(client, post.id, token)).status_code == 404


class TestThreadFanout:
    _COUNTER = 0

    async def _post(self, client, db_session):
        self._COUNTER += 1
        return await _create_post(db_session, slug=f"thread-fanout-{self._COUNTER}")

    async def test_approving_comment_notifies_subscribers_deep_linked(self, client, db_session, auth_headers):
        post = await self._post(client, db_session)
        token_a = await _token(client, email=f"fan-a{self._COUNTER}@example.com", display_name="A")
        token_b = await _token(client, email=f"fan-b{self._COUNTER}@example.com", display_name="B")
        await _subscribe(
            client, endpoint=f"https://fcm.googleapis.com/fcm/send/a{self._COUNTER}", headers=_auth(token_a)
        )
        await _subscribe(
            client, endpoint=f"https://fcm.googleapis.com/fcm/send/b{self._COUNTER}", headers=_auth(token_b)
        )
        await _follow(client, post.id, token_a)
        await _follow(client, post.id, token_b)
        created = await _comment(client, post.id)  # anonymous author, no self-notify to worry about
        assert created.status_code == 201, created.text
        with patch("app.infra.webpush.send_push") as mock_send:
            resp = await _approve(client, created.json()["id"], auth_headers=auth_headers)
            assert resp.status_code == 200, resp.text
            assert mock_send.called
            calls = mock_send.call_args_list
            assert len(calls) == 2
            for call in calls:
                payload = call.kwargs["payload"]
                assert payload["url"] == f"/posts/{post.slug}#comment-{created.json()['id']}"
                assert payload["title"]

    async def test_pending_comment_sends_nothing(self, client, db_session, auth_headers):
        post = await self._post(client, db_session)
        token = await _token(client, email=f"fan-a{self._COUNTER}@example.com", display_name="A")
        await _subscribe(client, endpoint=f"https://fcm.googleapis.com/fcm/send/a{self._COUNTER}", headers=_auth(token))
        await _follow(client, post.id, token)
        with patch("app.infra.webpush.send_push") as mock_send:
            created = await _comment(client, post.id)
            assert created.status_code == 201, created.text
            assert not mock_send.called, "a pending comment must not push yet"

    async def test_rejecting_comment_sends_nothing(self, client, db_session, auth_headers):
        post = await self._post(client, db_session)
        token = await _token(client, email=f"fan-a{self._COUNTER}@example.com", display_name="A")
        await _subscribe(client, endpoint=f"https://fcm.googleapis.com/fcm/send/a{self._COUNTER}", headers=_auth(token))
        await _follow(client, post.id, token)
        created = await _comment(client, post.id)
        with patch("app.infra.webpush.send_push") as mock_send:
            resp = await _approve(client, created.json()["id"], approved=False, auth_headers=auth_headers)
            assert resp.status_code == 200, resp.text
            assert not mock_send.called

    async def test_comment_author_is_not_notified_as_subscriber(self, client, db_session, auth_headers):
        """The comment's own author must not get a thread push about their own
        comment, even if they are subscribed (no self-notification)."""
        post = await self._post(client, db_session)
        token_a = await _token(client, email=f"fan-a{self._COUNTER}@example.com", display_name="A")
        await _subscribe(
            client, endpoint=f"https://fcm.googleapis.com/fcm/send/a{self._COUNTER}", headers=_auth(token_a)
        )
        await _follow(client, post.id, token_a)
        created = await _comment(client, post.id, token=token_a)
        assert created.status_code == 201, created.text
        with patch("app.infra.webpush.send_push") as mock_send:
            await _approve(client, created.json()["id"], auth_headers=auth_headers)
            assert not mock_send.called

    async def test_reapprove_after_reject_does_not_refire_fanout(self, client, db_session, auth_headers):
        """approve → reject → approve must fire the multi-channel fan-out exactly
        ONCE. The comment was already public, so re-approving it (content
        unchanged) must not re-send a push the subscriber already got — the
        routers' `before` guard only knows the immediately-prior state, so this
        regression is what Comment.notified_at pins down."""
        from app import models

        post = await self._post(client, db_session)
        token_a = await _token(client, email=f"fan-a{self._COUNTER}@example.com", display_name="A")
        await _subscribe(
            client, endpoint=f"https://fcm.googleapis.com/fcm/send/a{self._COUNTER}", headers=_auth(token_a)
        )
        await _follow(client, post.id, token_a)
        created = await _comment(client, post.id)
        comment_id = created.json()["id"]

        with patch("app.infra.webpush.send_push") as mock_send:
            assert (await _approve(client, comment_id, auth_headers=auth_headers)).status_code == 200
            assert len(mock_send.call_args_list) == 1
            # Reject, then approve again — subscriber A saw the first push, the
            # fan-out must not re-fire for the unchanged content.
            assert (await _approve(client, comment_id, approved=False, auth_headers=auth_headers)).status_code == 200
            assert (await _approve(client, comment_id, auth_headers=auth_headers)).status_code == 200
            assert len(mock_send.call_args_list) == 1

        # The once-only stamp is persisted: the comment knows it was already
        # public, so any later re-approve (or the admin batch path) no-ops.
        stamp = await db_session.get(models.Comment, comment_id)
        assert stamp is not None and stamp.notified_at is not None

    async def test_reply_dispatches_single_push_per_parent_reader(self, client, db_session, auth_headers):
        """A replied-to reader who ALSO follows the thread gets exactly one push
        (the targeted reply notification), not a second thread-follow push."""
        from app.repositories.comments import approve_comment

        post = await self._post(client, db_session)
        token_a = await _token(client, email=f"fan-a{self._COUNTER}@example.com", display_name="A")
        token_b = await _token(client, email=f"fan-b{self._COUNTER}@example.com", display_name="B")
        token_c = await _token(client, email=f"fan-c{self._COUNTER}@example.com", display_name="C")
        a_endpoint = f"https://fcm.googleapis.com/fcm/send/a{self._COUNTER}"
        c_endpoint = f"https://fcm.googleapis.com/fcm/send/c{self._COUNTER}"
        await _subscribe(client, endpoint=a_endpoint, headers=_auth(token_a))
        await _subscribe(client, endpoint=c_endpoint, headers=_auth(token_c))
        # A (parent) and C both follow the thread.
        await _follow(client, post.id, token_a)
        await _follow(client, post.id, token_c)
        parent = await _comment(client, post.id, token=token_a, content="parent")
        assert parent.status_code == 201
        await approve_comment(db_session, parent.json()["id"], approved=True)
        # B replies to A's comment; B does not follow the thread.
        reply = await _comment(client, post.id, token=token_b, content="reply", parent_id=parent.json()["id"])
        assert reply.status_code == 201, reply.text
        with patch("app.infra.webpush.send_push") as mock_send:
            await _approve(client, reply.json()["id"], auth_headers=auth_headers)
            assert mock_send.called
            by_endpoint = {call.kwargs["endpoint"] for call in mock_send.call_args_list}
            # A: exactly one push (the reply notification, deep-linked to the
            # new reply per's acceptance "tapped the notification opens
            # scrolled to the reply it mentions") — no duplicate thread push.
            # C: one thread push, also deep-linked to the new reply.
            assert by_endpoint == {a_endpoint, c_endpoint}
            for call in mock_send.call_args_list:
                assert call.kwargs["payload"]["url"] == f"/posts/{post.slug}#comment-{reply.json()['id']}"

    async def test_unconfigured_vapid_is_silent_noop(self, client, db_session, auth_headers):
        post = await self._post(client, db_session)
        token = await _token(client, email=f"fan-a{self._COUNTER}@example.com", display_name="A")
        await _subscribe(client, endpoint=f"https://fcm.googleapis.com/fcm/send/a{self._COUNTER}", headers=_auth(token))
        await _follow(client, post.id, token)
        created = await _comment(client, post.id)
        # _notify_thread_subscribers calls the by-name import in the comments
        # service, so
        # patch that binding (patching app.infra.webpush.vapid_configured alone would
        # leave the comments service's vapid_configured — a separate reference —
        # unpatched).
        with (
            patch("app.services.comments.vapid_configured", return_value=False),
            patch("app.infra.webpush.send_push") as mock_send,
        ):
            resp = await _approve(client, created.json()["id"], auth_headers=auth_headers)
            assert resp.status_code == 200, resp.text
            assert not mock_send.called

    async def test_thread_dispatch_retires_dead_subscription(self, client, db_session, auth_headers):
        from pywebpush import WebPushException

        post = await self._post(client, db_session)
        token = await _token(client, email=f"fan-a{self._COUNTER}@example.com", display_name="A")
        endpoint = f"https://fcm.googleapis.com/fcm/send/a{self._COUNTER}"
        await _subscribe(client, endpoint=endpoint, headers=_auth(token))
        await _follow(client, post.id, token)
        created = await _comment(client, post.id)

        class DeadPush(WebPushException):
            def __init__(self):
                super().__init__("gone")
                self.response = type("R", (), {"status_code": 410})()

        with patch("app.infra.webpush.send_push", side_effect=DeadPush) as mock_send:
            resp = await _approve(client, created.json()["id"], auth_headers=auth_headers)
            assert resp.status_code == 200, resp.text
            assert mock_send.called
        from app import models

        remaining = (
            (
                await db_session.execute(
                    select(models.PushSubscription).where(models.PushSubscription.endpoint == endpoint)
                )
            )
            .scalars()
            .all()
        )
        assert remaining == []
