"""Guest email thread-follow contract + fan-out tests.

Comment-thread follow was reader-gated — ``PUT /posts/{id}/subscription``
requires a reader account and the post-page control redirects guests to /login
— yet the blog already emails anonymous addresses for the newsletter
and reply notices. This feature gives an anonymous visitor the same
ability for a discussion: subscribe a post's thread by email (double opt-in,
mirroring ``NewsletterSubscriber``), get one email per new APPROVED comment
with a one-click unsubscribe, and never need an account.

Key properties:
- POST /api/posts/{id}/comment-subscription/guest {email} is auth-free, 202,
  and returns a generic message (no address-existence oracle); a NEW row sends
  exactly ONE double-opt-in confirmation email, a resubscribe sends none;
- confirm/unsubscribe ({token}) are auth-free, idempotent 200 on the happy/
  stale path and a uniform 404 for an unknown token (no token oracle);
- fan-out: on comment approval, every CONFIRMED guest subscriber of the post
  gets a per-comment email (deep link + one-click unsubscribe), pending and
  unsubscribed rows get nothing, and the commenter's own guest address is
  skipped; best effort (SMTP unconfigured never breaks the approval).
"""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.schemas import PostCreate
from tests.support import FakeSMTP, configure_smtp_sink

BASE = "/api/posts/{post_id}/comment-subscription/guest"


async def _create_post(db_session, slug=None):
    from app.services.posts import create_post

    return await create_post(
        db_session,
        PostCreate(
            title=f"Thread {uuid4().hex[:4]}",
            slug=slug or f"guest-thread-{uuid4().hex[:8]}",
            content="# Hi",
            published=True,
        ),
    )


async def _subscribe(client, post_id, email):
    return await client.post(BASE.format(post_id=post_id), json={"email": email})


async def _confirm(client, token):
    return await client.post("/api/posts/comment-subscription/guest/confirm", json={"token": token})


async def _unsubscribe(client, token):
    return await client.post("/api/posts/comment-subscription/guest/unsubscribe", json={"token": token})


async def _digest(client, token, digest_weekly):
    return await client.post(
        "/api/posts/comment-subscription/guest/digest",
        json={"token": token, "digest_weekly": digest_weekly},
    )


async def _comment(client, post_id, content, token=None, nickname="Guest", email=None):
    body = {"content": content, "nickname": nickname, "email": email or "guest@example.com"}
    client_headers = {"Authorization": f"Bearer {token}"} if token else {}
    return await client.post(f"/api/comments/post/{post_id}", json=body, headers=client_headers)


async def _approve(client, auth_headers, comment_id):
    resp = await client.patch(f"/api/comments/{comment_id}/approve", json={"approved": True}, headers=auth_headers)
    assert resp.status_code == 200, resp.text


def _sink(monkeypatch) -> type[FakeSMTP]:
    """Configure SMTP against the shared fake sink and reset its capture per test."""
    return configure_smtp_sink(monkeypatch)


def _to(sink: type[FakeSMTP], address: str) -> list:
    return [m for m in sink.sent if m["To"] == address]


def _plain(msg) -> str:
    parts = [p for p in msg.walk() if p.get_content_type() == "text/plain"]
    return "\n".join(p.get_payload(decode=True).decode("utf-8", "replace") for p in parts)


def _fanout_to(sink: type[FakeSMTP], address: str) -> list:
    """Thread fan-out emails to ``address``, excluding the double-opt-in confirm."""
    return [m for m in _to(sink, address) if "/comment-subscribe/confirm" not in _plain(m)]


class TestSubscribeContract:
    async def test_missing_or_invalid_email_is_422(self, client, db_session):
        post = await _create_post(db_session)
        for payload in ({}, {"email": ""}, {"email": "nope"}):
            r = await client.post(BASE.format(post_id=post.id), json=payload)
            assert r.status_code == 422, payload

    async def test_auth_free_and_generic(self, client, db_session):
        post = await _create_post(db_session)
        r = await _subscribe(client, post.id, "guest@example.com")
        assert r.status_code == 202
        assert r.json()["subscribed"] is True

    async def test_confirmation_email_sent_on_new_row_only(self, client, db_session, monkeypatch):
        post = await _create_post(db_session)
        sink = _sink(monkeypatch)
        assert (await _subscribe(client, post.id, "dup@example.com")).status_code == 202
        assert (await _subscribe(client, post.id, "dup@example.com")).status_code == 202
        # Exactly ONE confirmation email for the address, whatever the outcome.
        assert len(_to(sink, "dup@example.com")) == 1
        body = _plain(_to(sink, "dup@example.com")[0])
        assert "/comment-subscribe/confirm" in body

    async def test_email_normalized_lowercase(self, client, db_session):
        from app import models

        post = await _create_post(db_session)
        await _subscribe(client, post.id, "   MiXeD@Example.COM ")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "mixed@example.com"
                )
            )
        ).scalar_one()
        assert row.post_id == post.id
        assert row.is_confirmed is False

    async def test_unknown_post_is_uniform_404(self, client):
        assert (await _subscribe(client, 999999, "nobody@example.com")).status_code == 404

    async def test_subscribe_accepts_digest_weekly_cadence(self, client, db_session):
        """The subscribe body may pick the weekly cadence up front."""
        from app import models

        post = await _create_post(db_session)
        r = await client.post(
            BASE.format(post_id=post.id),
            json={"email": "weekly@example.com", "digest_weekly": True},
        )
        assert r.status_code == 202
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "weekly@example.com"
                )
            )
        ).scalar_one()
        assert row.digest_weekly is True
        # Default stays per-comment.
        r2 = await client.post(BASE.format(post_id=post.id), json={"email": "instant@example.com"})
        assert r2.status_code == 202
        row2 = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "instant@example.com"
                )
            )
        ).scalar_one()
        assert row2.digest_weekly is False


async def test_confirm_after_concurrent_unsubscribe_does_not_reactivate(db_session):
    """A guest-thread confirm racing an unsubscribe must not overwrite it."""
    from sqlalchemy import update

    from app import models
    from app.repositories._base import utc_now_naive
    from app.repositories.subscriptions import confirm_guest_comment_subscription

    post = await _create_post(db_session)
    row = models.GuestCommentSubscription(
        email="race-guest@example.com", post_id=post.id, token="race-guest-token", is_confirmed=False
    )
    db_session.add(row)
    await db_session.commit()
    await db_session.execute(
        update(models.GuestCommentSubscription)
        .where(models.GuestCommentSubscription.id == row.id)
        .values(is_confirmed=False, confirmed_at=None, unsubscribed_at=utc_now_naive())
        .execution_options(synchronize_session=False)
    )
    await db_session.commit()
    assert row.unsubscribed_at is None
    with pytest.raises(ValueError):
        await confirm_guest_comment_subscription(db_session, "race-guest-token")
    await db_session.refresh(row)
    assert row.is_confirmed is False
    assert row.unsubscribed_at is not None


async def test_revoked_guest_rows_excluded_from_recipient_queries(db_session):
    from app import models
    from app.repositories._base import utc_now_naive
    from app.repositories.subscriptions import (
        list_confirmed_guest_comment_subscribers,
        list_confirmed_guest_thread_digest_subs,
    )

    post = await _create_post(db_session)
    now = utc_now_naive()
    db_session.add_all(
        [
            models.GuestCommentSubscription(
                email="revoked-guest-per@example.com",
                post_id=post.id,
                token="revoked-guest-per-token",
                is_confirmed=True,
                digest_weekly=False,
                unsubscribed_at=now,
            ),
            models.GuestCommentSubscription(
                email="revoked-guest-weekly@example.com",
                post_id=post.id,
                token="revoked-guest-weekly-token",
                is_confirmed=True,
                digest_weekly=True,
                unsubscribed_at=now,
            ),
        ]
    )
    await db_session.commit()
    assert await list_confirmed_guest_comment_subscribers(db_session, post.id) == []
    assert await list_confirmed_guest_thread_digest_subs(db_session, now) == []


class TestConfirmAndUnsubscribe:
    async def test_confirm_flips_confirmed_and_is_idempotent(self, client, db_session, monkeypatch):
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "cf@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(models.GuestCommentSubscription.email == "cf@example.com")
            )
        ).scalar_one()
        assert (await _confirm(client, row.token)).status_code == 200
        await db_session.refresh(row)
        assert row.is_confirmed is True
        # Second click is a 200, still confirmed.
        assert (await _confirm(client, row.token)).status_code == 200

    async def test_unsubscribe_flips_off_and_is_idempotent(self, client, db_session, monkeypatch):
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "un@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(models.GuestCommentSubscription.email == "un@example.com")
            )
        ).scalar_one()
        await _confirm(client, row.token)
        assert (await _unsubscribe(client, row.token)).status_code == 200
        await db_session.refresh(row)
        assert row.is_confirmed is False
        assert (await _unsubscribe(client, row.token)).status_code == 200

    async def test_unknown_token_is_404(self, client):
        assert (await _confirm(client, "bogus")).status_code == 404
        assert (await _unsubscribe(client, "bogus")).status_code == 404
        assert (await _digest(client, "bogus", True)).status_code == 404

    async def test_unsubscribe_pending_row_stamps_and_blocks_confirm(self, client, db_session, monkeypatch):
        """Unsubscribing a still-pending row must revoke the old confirm link."""
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "pending-unsub@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "pending-unsub@example.com"
                )
            )
        ).scalar_one()
        assert row.is_confirmed is False
        assert (await _unsubscribe(client, row.token)).status_code == 200
        await db_session.refresh(row)
        assert row.is_confirmed is False
        assert row.unsubscribed_at is not None
        # The original confirmation link is now a spent consent cycle (400).
        assert (await _confirm(client, row.token)).status_code == 400

    async def test_unsubscribe_stamps_unsubscribed_at(self, client, db_session, monkeypatch):
        """Unsubscribing marks the row's consent as cancelled."""
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "stamp@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "stamp@example.com"
                )
            )
        ).scalar_one()
        await _confirm(client, row.token)
        await _unsubscribe(client, row.token)
        await db_session.refresh(row)
        assert row.is_confirmed is False
        assert row.unsubscribed_at is not None

    async def test_replaying_old_confirm_link_after_unsubscribe_is_400(self, client, db_session, monkeypatch):
        """The consent-restart gate must cover the guest thread too
        : replaying the ORIGINAL confirmation link after an
        unsubscribe silently re-subscribed before — now it is a 400."""
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "replay@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "replay@example.com"
                )
            )
        ).scalar_one()
        await _confirm(client, row.token)
        await _unsubscribe(client, row.token)
        resp = await _confirm(client, row.token)
        assert resp.status_code == 400
        assert "unsubscribed" in resp.json()["error"]["message"]
        await db_session.refresh(row)
        assert row.is_confirmed is False  # not silently re-subscribed

    async def test_resubscribing_unsubscribed_address_restarts_opt_in(self, client, db_session, monkeypatch):
        """Re-subscribing a cancelled address rotates the token and sends a
        FRESH double-opt-in email — no more dead-end that claimed
        success while no mail would ever arrive."""
        from uuid import uuid4

        from app import models

        post = await _create_post(db_session)
        sink = _sink(monkeypatch)
        email = f"again-{uuid4().hex[:6]}@example.com"
        await _subscribe(client, post.id, email)
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(models.GuestCommentSubscription.email == email)
            )
        ).scalar_one()
        await _confirm(client, row.token)
        await _unsubscribe(client, row.token)
        await db_session.refresh(row)
        old_token = row.token

        assert (await _subscribe(client, post.id, email)).status_code == 202
        await db_session.refresh(row)
        # Token rotated, consent reset, cancellation cleared — a fresh cycle.
        assert row.token != old_token
        assert row.is_confirmed is False
        assert row.unsubscribed_at is None
        # Exactly ONE confirmation email for this address in total, and the
        # second (re-activation) one carries the NEW token's link.
        confirm_msgs = _to(sink, email)
        assert len(confirm_msgs) == 2
        assert "/comment-subscribe/confirm" in _plain(confirm_msgs[0])
        assert "/comment-subscribe/confirm" in _plain(confirm_msgs[1])

    async def test_reactivated_row_confirms_with_fresh_token(self, client, db_session, monkeypatch):
        """After a re-subscribe rotates the token, only the NEW confirmation
        link confirms; the old token no longer resolves (rotated away -> 404),
        so a stale link from a cancelled cycle can never re-activate."""
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "fresh@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "fresh@example.com"
                )
            )
        ).scalar_one()
        await _confirm(client, row.token)
        await _unsubscribe(client, row.token)
        await db_session.refresh(row)
        old_token = row.token
        await _subscribe(client, post.id, "fresh@example.com")
        await db_session.refresh(row)

        # Old (rotated) link: 404 — gone, no oracle. New link: 200 and confirmed.
        assert (await _confirm(client, old_token)).status_code == 404
        assert (await _confirm(client, row.token)).status_code == 200
        await db_session.refresh(row)
        assert row.is_confirmed is True

    async def test_confirm_reports_digest_weekly_cadence(self, client, db_session, monkeypatch):
        """The confirm response rides the stored cadence back so the confirm page
        can seed its weekly-summary toggle (newsletter parity)."""
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "seed@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "seed@example.com"
                )
            )
        ).scalar_one()
        body = (await _confirm(client, row.token)).json()
        assert body["confirmed"] is True
        assert body["digest_weekly"] is False
        assert (await _digest(client, row.token, True)).status_code == 200
        body = (await _confirm(client, row.token)).json()
        assert body["digest_weekly"] is True

    async def test_digest_flip_is_idempotent(self, client, db_session, monkeypatch):
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "flip@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "flip@example.com"
                )
            )
        ).scalar_one()
        assert (await _digest(client, row.token, True)).json() == {"digest_weekly": True, "updated": True}
        await db_session.refresh(row)
        assert row.digest_weekly is True
        # Re-flipping to the same value is a 200 (idempotent).
        assert (await _digest(client, row.token, True)).status_code == 200
        assert (await _digest(client, row.token, False)).json() == {"digest_weekly": False, "updated": True}
        await db_session.refresh(row)
        assert row.digest_weekly is False


class TestThreadFanOut:
    async def _setup(self, client, db_session, monkeypatch, guest_email, post=None):
        from app import models

        post = post or await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, guest_email)
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(models.GuestCommentSubscription.email == guest_email)
            )
        ).scalar_one()
        await _confirm(client, row.token)
        return post, row

    async def test_confirmed_guest_gets_email_per_approved_comment(self, client, db_session, monkeypatch, auth_headers):
        post, _ = await self._setup(client, db_session, monkeypatch, "fan@example.com")
        sink = FakeSMTP
        created = await _comment(client, post.id, "a new thread comment", email="other@example.com")
        await _approve(client, auth_headers, created.json()["id"])
        msgs = _fanout_to(sink, "fan@example.com")
        assert len(msgs) == 1
        body = _plain(msgs[0])
        assert f"/posts/{post.slug}#comment-" in body  # deep link
        assert "/comment-subscribe/unsubscribe" in body  # one-click unsubscribe

    async def test_pending_subscriber_gets_nothing(self, client, db_session, monkeypatch, auth_headers):
        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "pending@example.com")  # never confirmed
        created = await _comment(client, post.id, "chatter", email="x@example.com")
        await _approve(client, auth_headers, created.json()["id"])
        assert _fanout_to(FakeSMTP, "pending@example.com") == []

    async def test_unsubscribed_rows_stay_silent(self, client, db_session, monkeypatch, auth_headers):
        from app import models

        post, _ = await self._setup(client, db_session, monkeypatch, "gone@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "gone@example.com"
                )
            )
        ).scalar_one()
        await _unsubscribe(client, row.token)
        created = await _comment(client, post.id, "after unsub", email="x@example.com")
        await _approve(client, auth_headers, created.json()["id"])
        assert _fanout_to(FakeSMTP, "gone@example.com") == []

    async def test_commenters_own_guest_email_is_skipped(self, client, db_session, monkeypatch, auth_headers):
        post, _ = await self._setup(client, db_session, monkeypatch, "mine@example.com")
        # The same guest who follows the thread comments on it afterward.
        created = await _comment(client, post.id, "also following", email="mine@example.com")
        await _approve(client, auth_headers, created.json()["id"])
        assert _fanout_to(FakeSMTP, "mine@example.com") == []

    async def test_crlf_post_title_does_not_break_confirm_or_fanout(
        self, client, db_session, monkeypatch, auth_headers
    ):
        from app import models

        post = await _create_post(db_session)
        post.title = "Line one\nLine two"
        await db_session.commit()
        _sink(monkeypatch)
        await _subscribe(client, post.id, "crlf@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "crlf@example.com"
                )
            )
        ).scalar_one()
        confirms = _to(FakeSMTP, "crlf@example.com")
        assert len(confirms) == 1
        assert "\n" not in confirms[0]["Subject"] and "\r" not in confirms[0]["Subject"]
        await _confirm(client, row.token)
        created = await _comment(client, post.id, "new comment", email="other@example.com")
        await _approve(client, auth_headers, created.json()["id"])
        fanout = _fanout_to(FakeSMTP, "crlf@example.com")
        assert len(fanout) == 1
        assert "\n" not in fanout[0]["Subject"] and "\r" not in fanout[0]["Subject"]

    async def test_replied_to_guest_who_also_follows_thread_gets_one_email(
        self, client, db_session, monkeypatch, auth_headers
    ):
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "dual@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "dual@example.com"
                )
            )
        ).scalar_one()
        await _confirm(client, row.token)
        parent = await client.post(
            f"/api/comments/post/{post.id}",
            json={
                "nickname": "Dual",
                "email": "dual@example.com",
                "content": "parent comment",
                "reply_notify_email": True,
            },
        )
        assert parent.status_code == 201, parent.text
        await _approve(client, auth_headers, parent.json()["id"])

        FakeSMTP.sent.clear()
        reply = await client.post(
            f"/api/comments/post/{post.id}",
            json={
                "nickname": "Replier",
                "email": "other@example.com",
                "content": "a reply",
                "parent_id": parent.json()["id"],
            },
        )
        assert reply.status_code == 201, reply.text
        await _approve(client, auth_headers, reply.json()["id"])
        msgs = FakeSMTP.sent
        assert len(msgs) == 1, [m["Subject"] for m in msgs]
        assert msgs[0]["To"] == "dual@example.com"
        assert "/comment-reply-unsubscribe" in _plain(msgs[0])

    async def test_digest_weekly_subscriber_gets_no_per_comment_mail(
        self, client, db_session, monkeypatch, auth_headers
    ):
        """A follower on the weekly cadence is served by the digest only — one
        channel per subscriber, so the approval fan-out stays silent."""
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await _subscribe(client, post.id, "dig@example.com")
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "dig@example.com"
                )
            )
        ).scalar_one()
        assert (await _digest(client, row.token, True)).status_code == 200
        await _confirm(client, row.token)
        created = await _comment(client, post.id, "for the weekly shrinker", email="other@example.com")
        await _approve(client, auth_headers, created.json()["id"])
        assert _fanout_to(FakeSMTP, "dig@example.com") == []
        # They still got exactly ONE mail so far: the double-opt-in confirm.
        assert len(_to(FakeSMTP, "dig@example.com")) == 1

    async def test_all_confirmed_subscribers_are_emailed(self, client, db_session, monkeypatch, auth_headers):
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        for email in ("one@example.com", "two@example.com", "three@example.com"):
            await _subscribe(client, post.id, email)
            row = (
                await db_session.execute(
                    select(models.GuestCommentSubscription).where(models.GuestCommentSubscription.email == email)
                )
            ).scalar_one()
            await _confirm(client, row.token)
        # Reset the instance counter so the count below isolates the approval's
        # fan-out from the 3 per-confirmation sessions above.
        FakeSMTP.instances = []
        created = await _comment(client, post.id, "broadcast", email="other@example.com")
        await _approve(client, auth_headers, created.json()["id"])
        assert len(_fanout_to(FakeSMTP, "one@example.com")) == 1
        assert len(_fanout_to(FakeSMTP, "two@example.com")) == 1
        assert len(_fanout_to(FakeSMTP, "three@example.com")) == 1
        # Round-433 capacity regression: every recipient must be delivered over
        # ONE SMTP session. The old per-subscriber send opened a fresh
        # connection per address in a serial loop (3 subscribers = 3 SMTP
        # connects inside one approval request); the batched fan-out must spin
        # up exactly one.
        assert len(FakeSMTP.instances) == 1, FakeSMTP.instances

    async def test_reader_comment_also_fans_out(self, client, db_session, monkeypatch, auth_headers):
        from uuid import uuid4 as _u4

        post, _ = await self._setup(client, db_session, monkeypatch, "rfan@example.com")
        token = (
            await client.post(
                "/api/reader/register",
                json={"email": f"reader{_u4().hex[:4]}@example.com", "password": "readerpass123"},
            )
        ).json()["access_token"]
        created = await _comment(client, post.id, "reader take", token=token, nickname="R")
        await _approve(client, auth_headers, created.json()["id"])
        assert len(_fanout_to(FakeSMTP, "rfan@example.com")) == 1

    async def test_smtp_unconfigured_never_breaks_approval(self, client, db_session, monkeypatch, auth_headers):
        post, _ = await self._setup(client, db_session, monkeypatch, "off@example.com")
        monkeypatch.delenv("SMTP_HOST", raising=False)
        monkeypatch.delenv("SMTP_PORT", raising=False)
        created = await _comment(client, post.id, "no email infra", email="x@example.com")
        resp = await client.patch(
            f"/api/comments/{created.json()['id']}/approve",
            json={"approved": True},
            headers=auth_headers,
        )
        assert resp.status_code == 200


class TestThreadWeeklyDigest:
    """The weekly thread-digest job: a confirmed follower on the
    weekly cadence gets ONE summary email per (address, thread) with that
    window's approved comments instead of a mail per comment; the window starts
    at the last send and the job never raises."""

    async def _run(self, db_session, **kw):
        from app.services.digest import send_weekly_digest

        return await send_weekly_digest(db_session, **kw)

    async def _confirm_digest_row(self, client, db_session, email, post_id):
        from app import models

        await _subscribe(client, post_id, email)
        row = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(models.GuestCommentSubscription.email == email)
            )
        ).scalar_one()
        assert (await _digest(client, row.token, True)).status_code == 200
        await _confirm(client, row.token)
        return row

    async def test_confirmed_weekly_follower_gets_one_digest_email(self, client, db_session, monkeypatch, auth_headers):
        post = await _create_post(db_session)
        _sink(monkeypatch)
        row = await self._confirm_digest_row(client, db_session, "dwk@example.com", post.id)
        created = await _comment(client, post.id, "digest me", email="other@example.com")
        await _approve(client, auth_headers, created.json()["id"])

        summary = await self._run(db_session)
        assert summary["thread_subscribers"] == 1

        msgs = _to(FakeSMTP, "dwk@example.com")
        assert len(msgs) == 2  # the double-opt-in confirm + ONE digest
        assert "本周 1 条新评论" in msgs[1]["Subject"]
        body = _plain(msgs[1])
        assert f"/posts/{post.slug}#comment-{created.json()['id']}" in body
        assert "/comment-subscribe/unsubscribe" in body
        html_parts = [
            part.get_payload(decode=True).decode("utf-8", "replace")
            for part in msgs[1].walk()
            if part.get_content_type() == "text/html"
        ]
        assert html_parts and f"/comment-subscribe/unsubscribe?token={row.token}" in html_parts[0]
        await db_session.refresh(row)
        assert row.digest_sent_at is not None

    async def test_digest_aggregates_only_approved_comments_in_window(
        self, client, db_session, monkeypatch, auth_headers
    ):
        from datetime import UTC, datetime, timedelta

        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        await self._confirm_digest_row(client, db_session, "scope@example.com", post.id)
        # Approved BEFORE the window (10 days ago) — must not appear.
        old = await _comment(client, post.id, "old news", email="other@example.com")
        old_row = await db_session.get(models.Comment, old.json()["id"])
        old_row.created_at = datetime.now(UTC) - timedelta(days=10)
        await db_session.commit()
        await _approve(client, auth_headers, old.json()["id"])
        # Still PENDING in the window — must not appear (moderation gate).
        pending = await _comment(client, post.id, "still pending", email="other2@example.com")
        # Fresh approved comment — appears.
        fresh = await _comment(client, post.id, "fresh news", email="other3@example.com")
        await _approve(client, auth_headers, fresh.json()["id"])

        await self._run(db_session)
        digest = _to(FakeSMTP, "scope@example.com")[-1]
        body = _plain(digest)
        assert f"#comment-{fresh.json()['id']}" in body
        assert f"#comment-{old.json()['id']}" not in body
        assert f"#comment-{pending.json()['id']}" not in body

    async def test_digest_is_idempotent_after_stamp(self, client, db_session, monkeypatch, auth_headers):
        post = await _create_post(db_session)
        _sink(monkeypatch)
        await self._confirm_digest_row(client, db_session, "once@example.com", post.id)
        created = await _comment(client, post.id, "one summary lap", email="other@example.com")
        await _approve(client, auth_headers, created.json()["id"])

        assert (await self._run(db_session))["thread_subscribers"] == 1
        # The window now starts at the stamped send time: no new comments -> no mail.
        assert (await self._run(db_session))["thread_subscribers"] == 0
        assert len(_to(FakeSMTP, "once@example.com")) == 2  # confirm + the one digest

    async def test_pending_and_unsubscribed_rows_never_get_a_digest(
        self, client, db_session, monkeypatch, auth_headers
    ):
        from app import models

        post = await _create_post(db_session)
        _sink(monkeypatch)
        # Weekly cadence but never confirmed — the confirm gate still applies.
        await _subscribe(client, post.id, "pend@example.com")
        pend = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "pend@example.com"
                )
            )
        ).scalar_one()
        await _digest(client, pend.token, True)
        # Confirmed weekly then unsubscribed — consent revoked.
        await _subscribe(client, post.id, "gone@example.com")
        gone = (
            await db_session.execute(
                select(models.GuestCommentSubscription).where(
                    models.GuestCommentSubscription.email == "gone@example.com"
                )
            )
        ).scalar_one()
        await _digest(client, gone.token, True)
        await _confirm(client, gone.token)
        await _unsubscribe(client, gone.token)
        # One healthy weekly control.
        await self._confirm_digest_row(client, db_session, "ctl@example.com", post.id)
        created = await _comment(client, post.id, "for the control", email="other@example.com")
        await _approve(client, auth_headers, created.json()["id"])

        summary = await self._run(db_session)
        assert summary["thread_subscribers"] == 1
        # pend/gone still hold only their subscribe-time confirm email.
        assert len(_to(FakeSMTP, "pend@example.com")) == 1
        assert len(_to(FakeSMTP, "gone@example.com")) == 1
        assert len(_to(FakeSMTP, "ctl@example.com")) == 2  # confirm + digest

    async def test_smtp_unconfigured_never_breaks_the_job(self, client, db_session, monkeypatch, auth_headers):
        post = await _create_post(db_session)
        _sink(monkeypatch)
        row = await self._confirm_digest_row(client, db_session, "offwk@example.com", post.id)
        created = await _comment(client, post.id, "no smtp", email="other@example.com")
        await _approve(client, auth_headers, created.json()["id"])

        monkeypatch.delenv("SMTP_HOST", raising=False)
        monkeypatch.delenv("SMTP_PORT", raising=False)
        summary = await self._run(db_session)
        assert summary["reason"] == "smtp_not_configured"
        await db_session.refresh(row)
        assert row.digest_sent_at is None
