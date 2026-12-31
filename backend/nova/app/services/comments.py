"""
Comments service: comment read/write orchestration plus the notification
fan-out (thread/reply/mention/reader-follow + guest thread emails) that formerly
lived inline in the comments router.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models
from app.core.config import settings
from app.infra.emailer import (
    EmailItem,
    dispatch_notification_emails,
    email_channel_enabled,
    is_email_configured,
    send_guest_comment_manage_email,
    send_guest_reply_email,
    send_guest_thread_emails,
)
from app.infra.webpush import (
    dispatch_to_subscriptions,
    vapid_configured,
)
from app.middleware.logging import get_logger
from app.repositories._base import (
    is_publicly_visible,
    utc_now_naive,
)
from app.repositories.comments import (
    approve_comment,
    claim_comment_notification,
    create_comment,
    delete_comment,
    delete_guest_comment,
    flag_comment,
    get_comment,
    get_comment_approval_state,
    get_comments_paginated,
    get_guest_comment_by_token,
    like_comment,
    list_public_comment_feed,
    set_comment_featured,
    unsubscribe_reply_notify,
    update_guest_comment,
)
from app.repositories.follows import (
    get_reader_block,
    list_reader_follower_ids,
    readers_who_block,
)
from app.repositories.notifications import (
    notification_copy,
    notification_kind_enabled,
    reader_locale_map,
    reader_notification_prefs_for,
    record_mention_notifications,
    record_reader_follow_notifications,
    record_reader_notification,
    record_thread_comment_notifications,
    resolve_mention_reader_ids,
)

# is approved immediately instead of waiting for a moderator, while
from app.repositories.settings import (
    boolean_setting,
)
from app.repositories.subscriptions import (
    comment_subscription_reader_ids,
    list_confirmed_guest_comment_subscribers,
)

logger = get_logger(__name__)

__all__ = [
    "_maybe_email_guest_manage_link",
    "_maybe_notify_guest_replied_to",
    "_notify_comment_approved",
    "_notify_guest_thread_subscribers",
    "_notify_mentions",
    "_notify_reader_followers",
    "_notify_replied_to",
    "_notify_thread_subscribers",
    "approve_comment",
    "boolean_setting",
    "comment_subscription_reader_ids",
    "create_comment",
    "delete_comment",
    "delete_guest_comment",
    "flag_comment",
    "get_comment_approval_state",
    "get_comment_post",
    "get_comments_paginated",
    "get_guest_comment_by_token",
    "get_public_post",
    "get_reader_block",
    "get_visible_comment",
    "is_publicly_visible",
    "like_comment",
    "list_confirmed_guest_comment_subscribers",
    "list_public_comment_feed",
    "list_reader_follower_ids",
    "notification_copy",
    "notification_kind_enabled",
    "notify_pending_approved_comments",
    "reader_locale_map",
    "reader_notification_prefs_for",
    "readers_who_block",
    "record_mention_notifications",
    "record_reader_follow_notifications",
    "record_reader_notification",
    "record_thread_comment_notifications",
    "resolve_mention_reader_ids",
    "set_comment_featured",
    "unsubscribe_reply_notify",
    "update_guest_comment",
    "utc_now_naive",
]


async def get_public_post(db: AsyncSession, post_id: int) -> models.Post | None:
    """Post by id only when it is publicly visible, else ``None``."""
    # Visibility only needs published/publish_at; avoid the eager category/
    # tags/series/author joins on these hot public comment paths.
    post = await db.get(models.Post, post_id)
    if post is None or not is_publicly_visible(post):
        return None
    return post


async def get_comment_post(db: AsyncSession, post_id: int) -> models.Post | None:
    return await db.get(models.Post, post_id)


async def get_visible_comment(db: AsyncSession, comment_id: int) -> models.Comment | None:
    """Publicly visible comment: approved and on a publicly visible post, else ``None``.

    Public like/flag routes use this guard; a pending or rejected comment must be
    indistinguishable from an unknown id (both 404) so it cannot leak moderation
    state, expose its content through the like response, or accrue public votes.
    """
    comment = await get_comment(db, comment_id)
    if comment is None or not comment.is_approved:
        return None
    post = await db.get(models.Post, comment.post_id)
    if post is None or not is_publicly_visible(post):
        return None
    return comment


async def _notify_thread_subscribers(
    post: models.Post,
    new_comment_id: int,
    exclude_reader_ids: set[int],
    db: AsyncSession,
    commenter_id: int | None = None,
) -> None:
    """Push 'a new comment was approved on a thread you follow' to followers.

    Fired when any comment is approved (this blog moderates every comment:
    followers should only hear about comments they can actually see). Target:
    every reader following the post's thread minus ``exclude_reader_ids`` —
    the comment's own author (no self-notification) and, for a reply, the
    replied-to reader (they already get the targeted reply notification,
    doubling it would push twice). A subscriber who blocked the
    commenter is also dropped: blocking is a receiver-side opt-out,
    so a blocked commenter is invisible to them even mid-thread. Best effort:
    VAPID unconfigured or no subscribers is a silent no-op — moderation must
    never fail because of notifications. Dead (404/410) subscriptions are
    retired by the shared dispatch helper.
    """
    target_ids = [rid for rid in await comment_subscription_reader_ids(db, post.id) if rid not in exclude_reader_ids]
    if commenter_id is not None:
        blocked = await readers_who_block(db, commenter_id, target_ids)
        if blocked:
            target_ids = [rid for rid in target_ids if rid not in blocked]
    # Deactivation silences every channel: a deactivated
    # reader keeps their thread subscription row, but must not get the inbox
    # push below (their email is already filtered in dispatch_notification_emails).
    if target_ids:
        rows = (
            await db.execute(
                select(auth.ReaderAccount.id).filter(
                    auth.ReaderAccount.id.in_(target_ids),
                    auth.ReaderAccount.is_active.is_(True),
                )
            )
        ).all()
        active_ids = {rid for (rid,) in rows}
        target_ids = [rid for rid in target_ids if rid in active_ids]
    target_prefs = await reader_notification_prefs_for(db, target_ids)
    # Inbox/push and email are gated by independent prefs: a reader may silence
    # the in-app 'thread_comment' kind yet still want the email copy, or vice
    # versa. Build both target sets from the same active/unblocked candidates.
    inbox_ids = [rid for rid in target_ids if notification_kind_enabled(target_prefs.get(rid), "thread_comment")]
    email_ids = [rid for rid in target_ids if email_channel_enabled(target_prefs.get(rid), "thread_comment")]
    if not inbox_ids and not email_ids:
        return
    comment_url = f"/posts/{post.slug}#comment-{new_comment_id}"
    # Persist to the durable reader inbox (independent of VAPID) so a reader
    # sees the new comment in-app even if the browser push is missed/unconfigured.
    # Batched: build every follower's row, flush + prune + commit once
    # — the old per-follower record_reader_notification loop paid O(2n) queries
    # and N transactions per approved comment on a big thread.
    if inbox_ids:
        await record_thread_comment_notifications(
            db,
            inbox_ids,
            post_title=post.title or "",
            url=comment_url,
        )
    # Email channel: best-effort off-site copy for thread followers who opted
    # into email for the kind — localized per reader the same way as the inbox
    # rows. One locale query for the whole target set, then per-reader copy.
    if email_ids:
        email_locales = await reader_locale_map(db, email_ids)
        await dispatch_notification_emails(
            db,
            [
                EmailItem(
                    rid,
                    "thread_comment",
                    *notification_copy("thread_comment", post.title or "", email_locales.get(rid)),
                    comment_url,
                )
                for rid in email_ids
            ],
            logger,
        )
    if not inbox_ids or not vapid_configured():
        return
    subscriptions = (
        (await db.execute(select(models.PushSubscription).filter(models.PushSubscription.reader_id.in_(inbox_ids))))
        .scalars()
        .all()
    )
    if not subscriptions:
        return
    payload = {
        "title": settings.thread_notification_title,
        # replace (not .format) so a { } in the post title can't raise and
        # break the approval — this path must stay best-effort.
        "body": settings.thread_notification_body.replace("{post_title}", post.title or ""),
        # Deep-link to the new approved comment (anchor scroll).
        "url": comment_url,
    }
    await dispatch_to_subscriptions(subscriptions, payload, db, logger)


async def _notify_guest_thread_subscribers(
    post: models.Post,
    comment: models.Comment,
    db: AsyncSession,
    *,
    exclude_emails: set[str] | None = None,
) -> None:
    """Guest thread-follow fan-out: email every CONFIRMED
    guest subscriber of the post that a new comment is approved.

    The anonymous counterpart of ``_notify_thread_subscribers`` — a guest
    subscription is keyed by (email, post) with no account, so this goes
    straight through the SMTP path (``send_guest_thread_emails``, like the guest
    reply-email) with a one-click unsubscribe token. Fires only for
    APPROVED comments (every comment is moderated, so subscribers hear about
    comments they can actually see — same rule as the reader fan-out).
    Best effort: never fails the approval; SMTP unconfigured is a silent skip.
    The commenter's own address is skipped — a guest who subscribes and then
    comments must not get an email about their own comment (same self-rule as
    the reader branch), and a signed-in commenter whose reader email matches a
    guest row is skipped too (they already get the reader fan-out above).
    Followers on the weekly digest cadence are excluded here: the
    digest job owns them, so a subscriber is served by exactly one channel.
    """
    subscribers = await list_confirmed_guest_comment_subscribers(db, post.id)
    if not subscribers:
        return
    excluded = {email.strip().casefold() for email in (exclude_emails or set()) if email}
    commenter_email = comment.email.strip().casefold() if comment.email else None
    if comment.reader_id is not None:
        account = await db.get(auth.ReaderAccount, comment.reader_id)
        if account is not None and account.email:
            commenter_email = account.email.strip().casefold()
    if commenter_email:
        excluded.add(commenter_email)
    url = f"/posts/{post.slug}#comment-{comment.id}"
    # Build the recipient list, then deliver ALL messages in ONE SMTP session
    # the old per-subscriber send opened a fresh connection per
    # address in a serial loop — unbounded by any cap and uninterruptible by
    # the request-timeout middleware, so a popular thread stalled the approval.
    recipients = [
        (sub.email, f"/comment-subscribe/unsubscribe?token={sub.token}")
        for sub in subscribers
        if sub.email.strip().casefold() not in excluded
    ]
    try:
        await asyncio.to_thread(
            send_guest_thread_emails,
            recipients,
            post_title=post.title or "",
            comment_url=url,
        )
    except Exception:  # best effort, never fail the approval
        logger.exception("guest thread fan-out email failed for %d recipients", len(recipients))


async def _notify_replied_to(
    parent_reader: auth.ReaderAccount,
    post: models.Post,
    reply_comment_id: int,
    db: AsyncSession,
    commenter_id: int | None = None,
) -> bool:
    """Push 'someone replied to your comment' to the replied-to reader.

    Fired when a *reply is approved* (this blog moderates every comment:
    a reader should only hear about a reply they can actually see — notifying at
    create-time would leak pending/spam replies). Target: the parent comment's
    author if they are a reader with a push subscription. A replied-to reader
    who blocked the replier hears nothing — blocking is a receiver-side
    opt-out, and the reply is exactly the channel a block is meant to silence.
    Best effort: VAPID
    unconfigured or missing subscriptions is a silent no-op — moderation must
    never fail because of notifications. Dead (404/410) subscriptions are retired
    via the shared dispatch helper.
    """
    # Reader-block opt-out: a parent-author who blocked the
    # replier receives nothing — the reply is the channel the block silences.
    if commenter_id is not None and await get_reader_block(db, parent_reader.id, commenter_id):
        return False
    target_prefs = await reader_notification_prefs_for(db, [parent_reader.id])
    # Inbox/push and email are gated by independent prefs: a reader may silence
    # the in-app 'reply' kind yet still want the email copy, or vice versa.
    prefs = target_prefs.get(parent_reader.id)
    inbox_enabled = notification_kind_enabled(prefs, "reply")
    email_enabled = email_channel_enabled(prefs, "reply")
    if not inbox_enabled and not email_enabled:
        return False
    # Localized copy for THIS reader: the durable inbox row
    # and email both carry the reader's language; the push payload below stays
    # the server-global env copy (one payload per browser, not per reader).
    reply_title, reply_body = notification_copy("reply", post.title or "", parent_reader.locale)
    comment_url = f"/posts/{post.slug}#comment-{reply_comment_id}"
    # Persist to the durable reader inbox (independent of VAPID) so the replied-to
    # reader sees the reply in-app even if the browser push is missed/unconfigured.
    if inbox_enabled:
        await record_reader_notification(
            db,
            parent_reader.id,
            kind="reply",
            title=reply_title,
            body=reply_body,
            url=comment_url,
        )
    # Email channel: best-effort off-site copy for the
    # replied-to reader if they opted into email for replies.
    if email_enabled:
        await dispatch_notification_emails(
            db,
            [
                EmailItem(
                    parent_reader.id,
                    "reply",
                    reply_title,
                    reply_body,
                    comment_url,
                )
            ],
            logger,
        )
    if not inbox_enabled or not vapid_configured():
        return True
    payload = {
        "title": settings.reply_notification_title,
        # replace (not .format) so a { } in the post title can't raise and
        # break the comment create — this path must stay best-effort.
        "body": settings.reply_notification_body.replace("{post_title}", post.title or ""),
        # Deep-link to the replied-to comment so tapping the notification lands
        # on the reply, not the top of a long post.
        "url": comment_url,
    }
    subs = (
        (
            await db.execute(
                select(models.PushSubscription).filter(models.PushSubscription.reader_id == parent_reader.id)
            )
        )
        .scalars()
        .all()
    )
    if subs:
        await dispatch_to_subscriptions(subs, payload, db, logger)
    return True


async def _maybe_notify_guest_replied_to(
    parent: models.Comment,
    comment: models.Comment,
    post: models.Post,
    db: AsyncSession,
) -> bool:
    """Best-effort guest reply-email: an approved reply to an
    ANONYMOUS comment that consented notifies the guest at their stored address.

    ``dispatch_notification_emails`` cannot carry this (it targets reader
    accounts + per-kind prefs), so we send straight through the SMTP path. The
    email deep-links to the reply and carries a per-comment token that flips
    ``reply_notify_email`` off (the unsubscribe endpoint), keeping the consent
    revocable without an account. Never raises — the approve that fired this
    must not break on a mail failure (best effort, mirrors every other channel).
    """
    # Only anonymous parents that consented AND have an address qualify
    # (consent with no email is stored off at create time).
    if parent.reader_id is not None or not parent.reply_notify_email or not parent.email:
        return False
    # A guest/admin/reader replying to their own comment (same address) is not
    # "someone replied to me" — skip, mirroring the reader branch's self-reply
    # guard. A reader-authored reply stores no comment.email, so resolve the
    # reader account's address too.
    parent_email = parent.email.strip().casefold()
    replier_email = comment.email.strip().casefold() if comment.email else None
    if comment.reader_id is not None:
        account = await db.get(auth.ReaderAccount, comment.reader_id)
        if account is not None and account.email:
            replier_email = account.email.strip().casefold()
    if replier_email and replier_email == parent_email:
        return False
    if not is_email_configured() or parent.reply_notify_token is None:
        return False
    try:
        sent = await asyncio.to_thread(
            send_guest_reply_email,
            parent.email,
            post_title=post.title or "",
            reply_url=f"/posts/{post.slug}#comment-{comment.id}",
            unsubscribe_url=f"/comment-reply-unsubscribe?token={parent.reply_notify_token}",
        )
        return bool(sent)
    except Exception:  # best effort, never fail the approval
        logger.exception("guest reply-email dispatch failed")
        return False


async def _notify_comment_approved(db: AsyncSession, comment: models.Comment) -> None:
    """Fire the notifications for a comment that just became public.

    Shared by the admin approve endpoint and the verified-reader auto-approve
    path: a reply notifies the replied-to reader, then the
    thread's followers. Best-effort — never fails the approve, mirroring the
    existing approve_comment guarantees.

    Once-only: the fan-out runs at most once per comment, stamped in
    ``Comment.notified_at`` (mirroring Post.new_post_notified_at). ``reviewed_at``
    (the routers' ``before`` guard) only knows the immediately-prior state, so a
    moderator rejecting and re-approving a comment — approve → reject → approve —
    would otherwise fire the whole multi-channel fan-out AGAIN: duplicate pushes,
    duplicate durable inbox rows and duplicate emails to the replied-to reader,
    @-mentions, followers and every guest thread subscriber, for content that
    hasn't changed. Claim the stamp (and commit it) before any channel work, so a
    concurrent re-approve sees it. All call sites are post-commit for their own
    write, so the mid-function commit is safe.
    """
    if comment.notified_at is not None:
        return
    post = await db.get(models.Post, comment.post_id)
    # Never fan out for a comment on a hidden post: a comment created while the
    # post was public can stay pending until after it is drafted/scheduled, and
    # approving it would otherwise leak the non-public title/slug through
    # inbox/push/email while every link 404s. Leave notified_at unset so a later
    # visible approval can still notify.
    if post is None or not is_publicly_visible(post):
        return
    now = utc_now_naive()
    if not await claim_comment_notification(db, comment.id, now):
        # Another approval/auto-approve claimed the stamp first.
        return
    comment.notified_at = now
    await db.commit()
    # NOTE: no db.refresh(comment) here — expire_on_commit=False keeps this
    # object's attributes (incl. the joinedloaded `reader`) without a reload,
    # and a refresh would re-load the relationship via its lazy loader → async
    # MissingGreenlet ( ).
    parent = await db.get(models.Comment, comment.parent_id) if comment.parent_id is not None else None

    # An approved REPLY notifies the replied-to reader (its author is not
    # notified).. A deactivated reader gets no notification —
    # deactivation silences every channel, reply pushes included. Only exclude
    # the parent reader from the thread fan-out when the reply notification
    # actually handled any channel (e.g. reply inbox+email off must fall through
    # to the thread_comment preference).
    parent_reply_handled = False
    if parent is not None and parent.reader_id is not None and parent.reader_id != comment.reader_id:
        parent_reader = await db.get(auth.ReaderAccount, parent.reader_id)
        if post is not None and parent_reader is not None and parent_reader.is_active:
            parent_reply_handled = await _notify_replied_to(
                parent_reader, post, comment.id, db, commenter_id=comment.reader_id
            )

    # Guest reply-email: an approved REPLY to an anonymous
    # comment that consented emails the guest, independent of the reader
    # fan-out above (which only ever sees reader-attributed parents).
    guest_reply_sent_email: str | None = None
    if post is not None and parent is not None and await _maybe_notify_guest_replied_to(parent, comment, post, db):
        guest_reply_sent_email = parent.email

    # Any approved comment notifies the thread's followers, excluding
    # the comment's own author and — on a reply — the replied-to reader, who
    # already got the targeted notification above (no double push).
    if post is not None:
        excluded: set[int] = set()
        if comment.reader_id is not None:
            excluded.add(comment.reader_id)
        if parent_reply_handled and parent is not None and parent.reader_id is not None:
            excluded.add(parent.reader_id)
        await _notify_thread_subscribers(post, comment.id, excluded, db, commenter_id=comment.reader_id)
        # Guest thread-follow: email this post's confirmed
        # guest subscribers. Independent of the reader fan-out above — different
        # rows, no account, straight SMTP.
        await _notify_guest_thread_subscribers(
            post,
            comment,
            db,
            exclude_emails={guest_reply_sent_email} if guest_reply_sent_email else None,
        )

    # @-mention fan-out: an approved comment naming a
    # reader's display name (e.g. "@Riki") notifies them with a deep link to the
    # comment. Best-effort like the reply/thread fan-out; a comment still
    # pending notifies nobody (moderation gate).
    if post is not None and comment.content and "@" in comment.content:
        mentioned_ids = await resolve_mention_reader_ids(db, comment.content)
        if mentioned_ids:
            await _notify_mentions(post, comment, mentioned_ids, db)

    # Reader-to-reader follow fan-out: an approved comment
    # from a reader notifies everyone following that READER (the person-shaped
    # axis of the follow wheel — distinct from the thread followers above,
    # whose subscription is to the POST). The commenter cannot follow themself
    # (enforced at follow time), so no self-exclusion is needed beyond the
    # replied-to reader already notified above — skip them to avoid a double
    # push when the parent reader also follows the commenter.
    if post is not None and comment.reader_id is not None:
        await _notify_reader_followers(post, comment, db)

    # Guest manage email: an approved ANONYMOUS
    # comment that consented to email gets a "your comment is live — manage it"
    # message with the deep link to its token-gated manage page. The token only
    # ever exists for consenting guests, so the send set is exactly
    # the guests already receiving mail; best-effort like every fan-out.
    if post is not None:
        await _maybe_email_guest_manage_link(comment, post)


async def notify_pending_approved_comments(db: AsyncSession, post_id: int) -> int:
    """Re-run approval fan-out for approved comments whose post was hidden.

    A comment approved while its post was drafted/scheduled cannot fan out
    (its title/slug must not leak); its ``notified_at`` stays unset. When that
    post becomes public again, the publish fan-out calls this sweep so those
    comments are announced exactly once via the normal claim gate.
    """
    comment_ids = list(
        (
            await db.scalars(
                select(models.Comment.id)
                .where(
                    models.Comment.post_id == post_id,
                    models.Comment.is_approved.is_(True),
                    models.Comment.notified_at.is_(None),
                )
                .order_by(models.Comment.id)
            )
        ).all()
    )
    if not comment_ids:
        return 0
    notified = 0
    comments = list(
        (
            await db.scalars(
                select(models.Comment).where(models.Comment.id.in_(comment_ids)).order_by(models.Comment.id)
            )
        ).all()
    )
    for comment in comments:
        await _notify_comment_approved(db, comment)
        notified += 1
    return notified


async def _maybe_email_guest_manage_link(comment: models.Comment, post: models.Post) -> None:
    """Best-effort approval-time manage email to an ANONYMOUS commenter.

    Fires when a guest's own comment is approved (the moment it becomes
    permanent on a moderated blog) and that guest has an email + management
    token. A guest has no account, so the emailed deep link is the ONLY way
    they can reach the token-gated manage endpoint — and since the
    token is delivered exclusively by mail, possession of the link proves the
    commenter (or an address they control) holds it, mirroring the
    reply-email argument. Never raises (best effort, like every fan-out): a mail
    failure must not break the approval that fired it.
    """
    # Only anonymous parents that consented AND have an address qualify — the
    # token is set exclusively on such rows at create time.
    if comment.reader_id is not None or not comment.email or comment.reply_notify_token is None:
        return
    if not is_email_configured():
        return
    try:
        await asyncio.to_thread(
            send_guest_comment_manage_email,
            comment.email,
            post_title=post.title or "",
            post_url=f"/posts/{post.slug}#comment-{comment.id}",
            # Flat top-level route: a child under /comments
            # would nest under the /comments page and never mount (Nuxt
            # page-nesting gotcha, per's /comment-reply-unsubscribe).
            manage_url=f"/comment-manage?token={comment.reply_notify_token}",
        )
    except Exception:  # best effort, never fail the approval
        logger.exception("guest comment manage-email dispatch failed")


async def _notify_reader_followers(post: models.Post, comment: models.Comment, db: AsyncSession) -> None:
    """Inbox 'reader you follow commented' fan-out.

    Followers of the COMMENT's reader (not the thread's subscribers — that is
    the separate post-shaped fan-out above) learn the commenter said something
    new. Best-effort like every fan-out: never fails the approving write, syncs
    only the durable inbox (a browser push for this social gesture is a
    follow-up, like email for thread news). The replied-to reader is excluded
    when the comment is a reply — they already got the targeted reply
    notification above, and a double push for the same comment is noise.
    """
    try:
        target_ids = await list_reader_follower_ids(db, comment.reader_id or 0)
        if not target_ids:
            return
        if comment.parent_id is not None:
            parent = await db.get(models.Comment, comment.parent_id)
            if parent is not None and parent.reader_id is not None:
                target_ids = [rid for rid in target_ids if rid != parent.reader_id]
        if not target_ids:
            return
        # Deactivation silences every channel and the per-kind opt-out
        # applies to this kind like any other: reader_comment is a
        # NOTIFICATION_KINDS member with its own ReaderNotificationPref column
        # so an opted-out follower is dropped here — and a missing
        # pref row reads enabled.
        # Reader-block opt-out: a follower who blocked the
        # commenter drops out — blocking is a receiver-side opt-out, so a
        # blocked commenter's activity is invisible to them even if they still
        # follow. Suppressed before the active/prefs filters to keep one pass.
        if comment.reader_id is not None:
            blocked = await readers_who_block(db, comment.reader_id, target_ids)
            if blocked:
                target_ids = [rid for rid in target_ids if rid not in blocked]
        active_rows = (
            await db.execute(
                select(auth.ReaderAccount.id).filter(
                    auth.ReaderAccount.id.in_(target_ids),
                    auth.ReaderAccount.is_active.is_(True),
                )
            )
        ).all()
        active_ids = {rid for (rid,) in active_rows}
        prefs = await reader_notification_prefs_for(db, target_ids)
        target_ids = [
            rid
            for rid in target_ids
            if rid in active_ids and notification_kind_enabled(prefs.get(rid), "reader_comment")
        ]
        if not target_ids:
            return
        commenter = await db.get(auth.ReaderAccount, comment.reader_id)
        who = commenter.display_name if commenter is not None and commenter.display_name else "Reader"
        await record_reader_follow_notifications(
            db,
            target_ids,
            commenter=who,
            post_title=post.title or "",
            url=f"/posts/{post.slug}#comment-{comment.id}",
        )
    except Exception:  # best effort, never fail the caller
        # Log, never rollback: record_reader_follow_notifications is itself
        # best-effort (it swallows its own errors), so anything reaching here is
        # a query-level surprise — and a Session.rollback() here would expire
        # the just-approved Comment mid-request and 500 the approval (the other
        # fan-out helpers log-without-rollback for the same reason; the session
        # dies at request end anyway, so no partial rows leak).
        logger.exception("reader-follow comment fan-out failed")


async def _notify_mentions(
    post: models.Post,
    comment: models.Comment,
    mentioned_ids: list[int],
    db: AsyncSession,
) -> None:
    """Notify each reader @-mentioned in an approved comment.

    Excludes the commenter (a reader can't meaningfully mention themselves),
    skips deactivated readers (deactivation silences every channel), and drops
    readers who switched the 'mention' kind off
    . Writes the durable inbox row and, independently, the email copy
    for readers who opted into email_mention — the two channels are
    gated by different prefs, so an inbox opt-out does not mute the email and
    vice versa. Best effort: never raises, so approval can't fail on
    notifications.
    """
    if comment.reader_id is not None:
        mentioned_ids = [rid for rid in mentioned_ids if rid != comment.reader_id]
    if not mentioned_ids:
        return
    active_rows = (
        await db.execute(
            select(auth.ReaderAccount.id).filter(
                auth.ReaderAccount.id.in_(mentioned_ids),
                auth.ReaderAccount.is_active.is_(True),
            )
        )
    ).all()
    active_ids = {rid for (rid,) in active_rows}
    target_ids = [rid for rid in mentioned_ids if rid in active_ids]
    # Reader-block opt-out: a mentioned reader who blocked
    # the commenter hears nothing — an @-mention by an abusive reader is the
    # exact channel a block exists to silence. Dropped before the prefs split
    # so neither the inbox nor the email copy is written.
    if comment.reader_id is not None:
        blocked = await readers_who_block(db, comment.reader_id, target_ids)
        if blocked:
            target_ids = [rid for rid in target_ids if rid not in blocked]
    target_prefs = await reader_notification_prefs_for(db, target_ids)
    # The two channels are gated by DIFFERENT prefs: a reader may
    # silence the in-app 'mention' kind yet still want the email copy, or vice
    # versa — an inbox opt-out must not mute an explicitly-opted email.
    inbox_ids = [rid for rid in target_ids if notification_kind_enabled(target_prefs.get(rid), "mention")]
    email_ids = [rid for rid in target_ids if email_channel_enabled(target_prefs.get(rid), "mention")]
    if not inbox_ids and not email_ids:
        return

    # The commenter's label for the body: their verified display name when they
    # commented as a reader, else their typed nickname, else a generic label.
    commenter_label = "Reader"
    if comment.reader_id is not None:
        author = await db.get(auth.ReaderAccount, comment.reader_id)
        if author is not None and author.display_name:
            commenter_label = author.display_name
        elif comment.nickname:
            commenter_label = comment.nickname
    elif comment.nickname:
        commenter_label = comment.nickname
    url = f"/posts/{post.slug}#comment-{comment.id}"
    if inbox_ids:
        await record_mention_notifications(
            db,
            inbox_ids,
            # anchor: the landing machinery scrolls to the exact comment.
            post_title=post.title or "",
            commenter=commenter_label,
            url=url,
        )
    # Email copy: same values as the inbox row so both
    # channels agree — localized per reader. One locale
    # query for the whole email target set, then per-reader copy.
    email_locales = await reader_locale_map(db, email_ids)
    if email_ids:
        await dispatch_notification_emails(
            db,
            [
                EmailItem(
                    rid,
                    "mention",
                    *notification_copy(
                        "mention",
                        post.title or "",
                        email_locales.get(rid),
                        commenter=commenter_label,
                    ),
                    url,
                )
                for rid in email_ids
            ],
            logger,
        )
