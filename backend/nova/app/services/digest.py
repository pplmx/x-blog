"""Weekly email digest.

The per-event email channel tells an opted-in reader about
one new post / reply / thread comment as it happens. The weekly digest is the
complementary *periodic* surface: a reader who opts into ``email_weekly_digest``
gets one aggregated HTML email per week listing every public post newly
published in their digest window (the max of their last digest and the rolling
7 days — so a backlog never floods them and a missed digest is bounded).

Design contract (recorded):

- Site-wide, not follow-scoped: the digest is re-discovery of the whole blog;
  per-event mail already covers a reader's follows. Returns posts newest-first.
- Off by default (``email_weekly_digest`` column, server_default false) and
  independent of the per-event ``email_*`` toggles: a reader who wants only the
  weekly email turns this one on.
- Idempotency: ``digest_sent_at`` (naive UTC) is stamped on each reader only
  AFTER SMTP accepts their message, so a failed send leaves the window open for
  retry. A concurrent crons are guarded by a Postgres advisory lock
  (best-effort on connectless fallbacks); two workers racing would at worst
  double-message one reader — a weekly duplicate, never a lost window.
- Best-effort like the fan-out: SMTP down, config missing, or a render error
  never raises — the job reports and returns.
- One SMTP session for all recipients, via ``emailer.send_messages_flags`` so
  digest mail always travels the same single configured path as the fan-out.
- Every reader-controlled value (titles, display names) is HTML-escaped in the
  HTML part; the unsubscribe button points at the prefs page.

Trigger surfaces: the Procrastinate periodic worker (Monday 08:00,
``app.ops.tasks.weekly_digest``), the admin
``POST /api/admin/digests/send-weekly`` endpoint (operator "send now", also the
e2e/verification lever), and the CLI ``python -m app.digest_cli send-weekly``
for a manual run. The worker is a separate process, so there is no per-uvicorn
in-process timer; the advisory lock guards any overlap between the periodic
job and a manual trigger.
"""

from __future__ import annotations

import asyncio
import html
import os
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app import models
from app.auth import ReaderAccount
from app.infra.advisory_lock import acquire_advisory_lock, release_advisory_lock
from app.infra.emailer import (
    SMTPDeliveryInterrupted,
    _env,
    _header_safe_title,
    _is_en_site,
    is_email_configured,
    send_messages_flags,
)
from app.middleware.logging import get_logger
from app.repositories._base import POST_EAGER_CATEGORY, effective_publish_ts, public_post_clause, utc_now_naive
from app.repositories.subscriptions import list_confirmed_guest_thread_digest_subs

#: Rolling window: a reader never receives more than the last 7 days of posts,
#: even if they missed several digests.
WEEKLY_WINDOW_DAYS = 7
#: Postgres advisory-lock key for the digest job (bytes "xBLG" as a bigint).
#: Arbitrary but stable — the lock is a job-level "someone else is running" flag.
_DIGEST_LOCK_KEY = 0x78624C47
#: Env override for the PG-parity test suite: advisory locks are DATABASE-scoped
#: (not schema-scoped), so the xdist workers that each get their own schema
#: would still contend on this one key — the lock-contention test in one worker
#: made every other worker's digest send return ``locked`` (PG-parity red under
#: ``-n``). conftest sets this to a per-worker derivation; production (no env)
#: keeps the stable key above.
_DIGEST_LOCK_KEY_ENV = "X_BLOG_DIGEST_LOCK_KEY"


def _digest_lock_key() -> int:
    return int(os.environ.get(_DIGEST_LOCK_KEY_ENV, str(_DIGEST_LOCK_KEY)))


def _dialect_name(db: AsyncSession) -> str:
    """The bound engine's dialect name (``sqlite`` / ``postgresql`` / ...)."""
    return db.get_bind().dialect.name


def _effective_publish_ts(post: models.Post, now_naive: datetime) -> datetime:
    """The timestamp that puts a post on the "published when" line: its
    scheduled publish_at when set, else its created_at. Shared semantic with
    the RSS/Atom feeds via ``repositories.effective_publish_ts``; this
    thin wrapper pins the ``now`` fallback where the digest code expects it
    naive."""
    return effective_publish_ts(post, fallback=now_naive)


async def collect_digest_posts(db: AsyncSession, now_naive: datetime) -> list[models.Post]:
    """Every public post whose effective publish time falls in the rolling
    sub-window most recent digest could start from (last ``WEEKLY_WINDOW_DAYS``
    days), newest first. Per-recipient tightening (a reader with a more recent
    ``digest_sent_at``) happens in ``send_weekly_digest`` over this superset —
    one query, no N+1.

    The SQL predicate keeps ``publish_at`` comparisons naive (it is always
    written naive) and bounds the ``publish_at``-less branch on ``created_at``:
    the ORM default stores AWARE ``datetime.now(UTC)``, so on SQLite the value
    carries a ``+00:00`` suffix (sqlite3 adapter) while on Postgres the column
    is a naive timestamp — bind the lower bound in the matching form per
    dialect. The exact intra-day filter for unscheduled posts happens in Python
    via ``_effective_publish_ts``."""
    window_start = now_naive - timedelta(days=WEEKLY_WINDOW_DAYS)
    scheduled_in_window = and_(
        models.Post.publish_at.isnot(None),
        models.Post.publish_at >= window_start,
        models.Post.publish_at <= now_naive,
    )
    # Unscheduled posts: created_at is never in the future, so only the lower
    # bound is needed; SQL bounds the fetch, Python filters exactly. On SQLite
    # created_at was stored with its UTC offset (aware ORM default bound by the
    # sqlite3 adapter); match format so string ordering stays aligned.
    created_lo: datetime = window_start.replace(tzinfo=UTC) if _dialect_name(db) == "sqlite" else window_start
    unscheduled_recent = and_(
        models.Post.publish_at.is_(None),
        models.Post.created_at >= created_lo,
    )
    rows = (
        await db.scalars(
            select(models.Post)
            .where(models.Post.published.is_(True), or_(scheduled_in_window, unscheduled_recent))
            # category is lazy-loaded; eager-load so building messages under
            # an AsyncSession never triggers a blocking lazy load.
            .options(*POST_EAGER_CATEGORY)
        )
    ).all()
    kept = [p for p in rows if _effective_publish_ts(p, now_naive) >= window_start]
    kept.sort(key=lambda p: _effective_publish_ts(p, now_naive), reverse=True)
    return kept


def digest_window_start(pref: models.ReaderNotificationPref, now_naive: datetime) -> datetime:
    """Where a reader's digest window begins: their last digest if one was ever
    sent, else the rolling 7-day cut. The outcome is always "bounded to the
    last week"."""

    if pref.digest_sent_at is None:
        roll = now_naive - timedelta(days=WEEKLY_WINDOW_DAYS)
        return roll
    return max(pref.digest_sent_at, now_naive - timedelta(days=WEEKLY_WINDOW_DAYS))


async def collect_digest_recipients(
    db: AsyncSession, now_naive: datetime
) -> list[tuple[models.ReaderNotificationPref, ReaderAccount, datetime]]:
    """Opted-in, active readers with a registered address, each with their
    window start. A missing prefs row reads as no digest (off by default)."""
    rows = (
        await db.execute(
            select(models.ReaderNotificationPref, ReaderAccount)
            .join(ReaderAccount, ReaderAccount.id == models.ReaderNotificationPref.reader_id)
            .where(
                models.ReaderNotificationPref.email_weekly_digest.is_(True),
                ReaderAccount.is_active.is_(True),
            )
        )
    ).all()
    return [(pref, acct, digest_window_start(pref, now_naive)) for pref, acct in rows]


def newsletter_digest_window_start(sub: models.NewsletterSubscriber, now_naive: datetime) -> datetime:
    """Where a guest subscriber's digest window begins: their last guest digest
    if one was ever sent, else the rolling 7-day cut — the mirror of
    ``digest_window_start`` for the reader prefs, so a backlog never floods a
    guest either."""
    if sub.digest_sent_at is None:
        return now_naive - timedelta(days=WEEKLY_WINDOW_DAYS)
    return max(sub.digest_sent_at, now_naive - timedelta(days=WEEKLY_WINDOW_DAYS))


async def collect_newsletter_digest_recipients(
    db: AsyncSession, now_naive: datetime
) -> list[tuple[models.NewsletterSubscriber, datetime]]:
    """Guest subscribers on the weekly cadence: double opt-in complete AND
    ``digest_weekly`` set. ``digest_weekly`` defaults false, so every existing
    address stays per-post until it opts in; a pending address is never mailed
    (the confirm link must complete first — same gate as the per-post fan-out)."""
    subs = (
        await db.scalars(
            select(models.NewsletterSubscriber).where(
                models.NewsletterSubscriber.is_confirmed.is_(True),
                models.NewsletterSubscriber.unsubscribed_at.is_(None),
                models.NewsletterSubscriber.digest_weekly.is_(True),
            )
        )
    ).all()
    return [(sub, newsletter_digest_window_start(sub, now_naive)) for sub in subs]


def guest_thread_digest_window_start(sub: models.GuestCommentSubscription, now_naive: datetime) -> datetime:
    """Where a guest thread-follower's digest window begins: their last thread
    digest if one was ever sent, else the rolling 7-day cut — the mirror of
    ``newsletter_digest_window_start`` for the (email, post) follow row, so a
    backlog never floods a follower and a missed digest is bounded
    ."""
    if sub.digest_sent_at is None:
        return now_naive - timedelta(days=WEEKLY_WINDOW_DAYS)
    return max(sub.digest_sent_at, now_naive - timedelta(days=WEEKLY_WINDOW_DAYS))


def _format_date(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%d")


def _thread_created_lower_bound(db: AsyncSession, window_start: datetime) -> datetime:
    """The comment ``created_at >=`` bound in the form the dialect stores.

    ``Comment.created_at`` is stored AWARE on SQLite (the ORM default carries
    ``+00:00`` via the sqlite3 adapter) but NAIVE on Postgres, so a naive
    ``window_start`` must be adapted per dialect for string ordering to stay
    aligned — the same split ``collect_digest_posts`` already makes."""
    if _dialect_name(db) == "sqlite":
        return window_start.replace(tzinfo=UTC)
    return window_start


def _comment_snippet(comment: models.Comment, *, limit: int = 140) -> str:
    """A safe plain-text line for a digest entry: the first non-blank line of a
    comment's markdown with the common block/heading markers peeled off, then
    truncated. Just a summary flavor — the item deep-links onto the comment."""
    for line in (comment.content or "").splitlines():
        line = line.strip()
        if not line:
            continue
        for marker in ("#", ">", "- ", "* ", "+ "):
            if line.startswith(marker):
                line = line[len(marker) :].lstrip()
        return line[:limit]
    return ""


def _comment_created_at_naive(value: datetime) -> datetime:
    """Normalize a comment timestamp to naive UTC for Python-side window checks.

    ``Comment.created_at`` is stored as naive UTC on PostgreSQL while SQLite's
    ORM adapter can surface an aware value; both represent the same instant."""
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


async def collect_guest_thread_digest_deliveries(
    db: AsyncSession, now_naive: datetime
) -> list[tuple[models.GuestCommentSubscription, datetime, list[models.Comment]]]:
    """Confirmed guest thread-followers on the weekly cadence, each with their
    window start plus the APPROVED comments on their followed post created in
    that window (the moderation gate — only visible comments are summarized,
    the same rule as the per-comment fan-out). One row per (email, post) keeps
    one digest per followed thread; ``digest_weekly`` defaults false, so no
    follow is weekly until it opts in.

    Comments and reader-account emails are loaded in batches across all
    followers (bounded to the rolling 7-day window) instead of querying per
    subscription — subscriber count must not multiply digest query count."""
    # The subscription query joins the post and applies public_post_clause, so
    # follow rows that outlive an unpublished/rescheduled/deleted post never
    # summarize comments from a non-public thread.
    subs = await list_confirmed_guest_thread_digest_subs(db, now_naive)
    if not subs:
        return []
    windows = [(sub, guest_thread_digest_window_start(sub, now_naive)) for sub in subs]
    min_window_start = min(window_start for _, window_start in windows)
    comments = list(
        (
            await db.scalars(
                select(models.Comment)
                .where(
                    models.Comment.post_id.in_({sub.post_id for sub in subs}),
                    models.Comment.is_approved.is_(True),
                    models.Comment.created_at >= _thread_created_lower_bound(db, min_window_start),
                )
                .order_by(models.Comment.created_at.asc(), models.Comment.id.asc())
            )
        ).all()
    )
    if not comments:
        return []
    comments_by_post: dict[int, list[models.Comment]] = {}
    for comment in comments:
        comments_by_post.setdefault(comment.post_id, []).append(comment)
    reader_ids = {comment.reader_id for comment in comments if comment.reader_id is not None}
    account_emails: dict[int, str | None] = {}
    if reader_ids:
        account_emails = {
            acc.id: acc.email.strip().casefold() if acc.email else None
            for acc in (await db.scalars(select(ReaderAccount).where(ReaderAccount.id.in_(reader_ids)))).all()
        }

    out: list[tuple[models.GuestCommentSubscription, datetime, list[models.Comment]]] = []
    for sub, window_start in windows:
        window_comments = [
            comment
            for comment in comments_by_post.get(sub.post_id, [])
            if comment.created_at is not None and _comment_created_at_naive(comment.created_at) >= window_start
        ]
        if not window_comments:
            continue
        # A confirmed follower who also commented this week must not have their
        # own comments replayed back at them: the digest summarizes "what
        # happened on this thread", and their own words are already on their
        # screen. Same self-exclusion the per-comment channel makes —
        # _notify_guest_thread_subscribers skips the commenter's email (round
        # 393; a subscriber-with-own-comment used to get them echoed weekly).
        sub_email = sub.email.strip().casefold()
        own_ids = set()
        for c in window_comments:
            if (c.email and c.email.strip().casefold() == sub_email) or (
                c.reader_id is not None and account_emails.get(c.reader_id) == sub_email
            ):
                own_ids.add(c.id)

        visible = [c for c in window_comments if c.id not in own_ids]
        if not visible:
            continue
        out.append((sub, window_start, visible))
    return out


def build_guest_thread_digest_message(
    *,
    from_addr: str,
    to_email: str,
    post: models.Post,
    comments: Iterable[models.Comment],
    base_url: str,
    window_start: datetime,
    now_naive: datetime,
    unsubscribe_url: str,
    locale: str = "zh",
) -> EmailMessage:
    """One weekly summary of a followed thread: the approved comments created
    in the window, oldest first, each deep-linked onto the comment, carrying
    the same per-subscription token unsubscribe footer as per-comment thread
    mail so the consent stays revocable from the digest itself.

    Guests have no account or stored locale, so ``locale`` is the site's
    configured language parity and the footer links straight to the
    unsubscribe page, not reader prefs. The post title and comment nicknames /
    snippets are user-controlled, so they are HTML-escaped in the HTML part.
    """
    en = locale in ("en", "en-US")
    base = base_url.rstrip("/")
    items = list(comments)
    unsubscribe = f"{base}{unsubscribe_url}"
    title = _header_safe_title(post.title)
    window = f"{_format_date(window_start)} ~ {_format_date(now_naive)}"
    if en:
        subject = f"{len(items)} new comment{'s' if len(items) != 1 else ''} on {title} this week"
        text_lines = [
            f"Here are the {len(items)} new comment{'s' if len(items) != 1 else ''} on {title} this week ({window}):",
            "",
        ]
        html_parts = [
            "<p>"
            f"Here are the {len(items)} new comment{'s' if len(items) != 1 else ''} "
            f"on {html.escape(title)} this week ({html.escape(window)}):"
            "</p><ul>"
        ]
        view = "View"
        footer = f"\n\nIf you no longer want these emails, click the link below to unsubscribe:\n{unsubscribe}"
    else:
        subject = f"《{title}》本周 {len(items)} 条新评论"
        text_lines = [f"《{title}》本周（{window}）有 {len(items)} 条新评论：", ""]
        html_parts = [f"<p>《{html.escape(title)}》本周（{html.escape(window)}）有 {len(items)} 条新评论：</p><ul>"]
        view = "查看"
        footer = f"\n\n如果你不想再收到这类邮件，请点击下面的链接取消订阅：\n{unsubscribe}"
    for c in items:
        link = f"{base}/posts/{post.slug}#comment-{c.id}"
        name = c.nickname or "Guest"
        snippet = _comment_snippet(c)
        text_lines.append(f"• {name}: {snippet}")
        text_lines.append(f"  {link}")
        html_parts.append(
            f"<li><strong>{html.escape(name)}</strong>: {html.escape(snippet)} "
            f'<a href="{html.escape(link, quote=True)}">{view}</a></li>'
        )
    text_lines.append(footer)
    html_parts.append("</ul>")
    if en:
        html_parts.append(
            f"<p>If you no longer want these emails, "
            f'<a href="{html.escape(unsubscribe, quote=True)}">unsubscribe</a>.</p>'
        )
    else:
        html_parts.append(
            f"<p>如果你不想再收到这类邮件，请"
            f'<a href="{html.escape(unsubscribe, quote=True)}">点击这里取消订阅</a>。</p>'
        )
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content("\n".join(text_lines))
    msg.add_alternative("".join(html_parts), subtype="html")
    return msg


def build_digest_message(
    *,
    from_addr: str,
    to_email: str,
    display_name: str | None,
    posts: Iterable[models.Post],
    base_url: str,
    window_start: datetime,
    now_naive: datetime,
    locale: str = "zh",
    manage_url: str | None = None,
    is_guest: bool = False,
) -> EmailMessage:
    """One aggregated digest: text + HTML parts in the reader's language.

    ``locale`` selects the copy — ``zh`` (the default and
    today's behavior) keeps the original 本周精选 copy, ``en`` renders an
    English digest. The reader's stored locale is threaded through by
    ``send_weekly_digest`` (NULL reads as zh), so an English reader's digest
    arrives in English while a zh reader's stays untouched.

    ``manage_url`` overrides the footer's "manage / turn off" target — guest
    newsletter subscribers get their token unsubscribe
    page instead of the reader /notifications prefs page; readers keep the
    default. ``is_guest`` picks the matching footer COPY (a guest has no
    notification-preferences page, so the label describes the unsubscribe
    link, not "preferences").
    """
    en = locale in ("en", "en-US")
    posts = list(posts)
    base = base_url.rstrip("/")
    manage = manage_url or f"{base}/notifications"
    # Guest vs reader footer copy: a guest has no notification-preferences
    # page, so the manage link must read as plain cancellation, not prefs.
    if is_guest:
        en_manage_text = "Don't want the weekly digest? Unsubscribe from this newsletter"
        en_unsubscribe_label = "Unsubscribe from this newsletter"
        zh_manage_text = "不想再收到每周精选？退订订阅"
        zh_unsubscribe_label = "退订这个订阅"
    else:
        en_manage_text = "Manage or turn off the weekly digest"
        en_unsubscribe_label = "Turn it off in your notification preferences"
        zh_manage_text = "管理或关闭每周精选"
        zh_unsubscribe_label = "在通知偏好中关闭"
    # display_name is user-controlled. Escape it for the HTML part so markup
    # can never render (A&B -> A&amp;B in HTML source, displayed as A&B); the
    # TEXT part uses the RAW name — HTML entities like &amp; are meaningless in
    # plain text and previously displayed literally as "A&amp;B" to the reader
    # in text-only mail clients.
    html_name_zh = f"{html.escape(display_name or '')}，" if display_name else None
    text_name_zh = f"{display_name or ''}，" if display_name else None
    if en:
        html_greeting = f"{html.escape(display_name or '')}, " if display_name else "Hello,"
        text_greeting = f"{display_name or ''}, " if display_name else "Hello,"
        subject = f"Weekly digest: {len(posts)} new post{'s' if len(posts) != 1 else ''}"
        window = f"{_format_date(window_start)} ~ {_format_date(now_naive)}"
        text = (
            f"{text_greeting}\n"
            f"Here are the {len(posts)} new post{'s' if len(posts) != 1 else ''} "
            f"published this week ({window}):\n\n"
            + "\n".join(_digest_lines(posts, now_naive, base))
            + "\n\n—\n"
            + en_manage_text
            + f": {manage}"
        )
        html_body = (
            '<div style="font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;'
            'max-width:640px;margin:0 auto;padding:24px">'
            f'<h1 style="font-size:20px">This week\'s digest · {len(posts)} '
            f"new post{'s' if len(posts) != 1 else ''}</h1>"
            f"<p>{html_greeting} here are the {len(posts)} new post{'s' if len(posts) != 1 else ''} "
            f"published this week ({window}):</p>"
            f'<ol style="line-height:1.6">{_digest_items(posts, now_naive, base)}</ol>'
            f'<p style="color:#888;font-size:13px">Don\'t want the weekly digest? '
            f'<a href="{manage}">{en_unsubscribe_label}</a>.</p>'
            "</div>"
        )
    else:
        html_greeting = html_name_zh or "你好，"
        text_greeting = text_name_zh or "你好，"
        subject = f"本周精选：{len(posts)} 篇新文章"
        text = (
            f"{text_greeting}\n"
            f"本周精选（{_format_date(window_start)} ~ {_format_date(now_naive)}）共 {len(posts)} 篇新文章：\n\n"
            + "\n".join(_digest_lines(posts, now_naive, base))
            + "\n\n—\n"
            + zh_manage_text
            + f"：{manage}"
        )
        html_body = (
            '<div style="font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;'
            'max-width:640px;margin:0 auto;padding:24px">'
            f'<h1 style="font-size:20px">本周精选 · {len(posts)} 篇新文章</h1>'
            f"<p>{html_greeting}这是过去一周发布的新文章"
            f"（{_format_date(window_start)} ~ {_format_date(now_naive)}）：</p>"
            f'<ol style="line-height:1.6">{_digest_items(posts, now_naive, base)}</ol>'
            f'<p style="color:#888;font-size:13px">不想再收到每周精选？'
            f'<a href="{manage}">{zh_unsubscribe_label}</a>。</p>'
            "</div>"
        )

    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    return msg


def _digest_lines(posts: Iterable[models.Post], now_naive: datetime, base: str) -> list[str]:
    """Plain-text bullet lines for one digest (shared structure between the en
    and zh copies — only the surrounding copy is localized)."""
    lines: list[str] = []
    for post in posts:
        ts = _effective_publish_ts(post, now_naive)
        date = _format_date(ts)
        cat = post.category.name if post.category else ""
        label = f"{cat} · {date}" if cat else date
        excerpt = (post.excerpt or "").strip()
        lines.append(f"- {post.title}（{label}）{base}/posts/{post.slug}")
        if excerpt:
            lines.append(f"    {excerpt}")
    return lines


def _digest_items(posts: Iterable[models.Post], now_naive: datetime, base: str) -> str:
    """HTML list items (shared between locales; copy lives in the callers)."""
    items: list[str] = []
    for post in posts:
        ts = _effective_publish_ts(post, now_naive)
        date = _format_date(ts)
        cat = post.category.name if post.category else ""
        label = f"{html.escape(cat)} · {date}" if cat else date
        excerpt = (post.excerpt or "").strip()
        item = (
            f'<li><a href="{base}/posts/{html.escape(post.slug, quote=True)}">'
            f'{html.escape(post.title)}</a> <span style="color:#888">({label})</span>'
        )
        if excerpt:
            item += f'<p style="margin:4px 0 12px;color:#555">{html.escape(excerpt)}</p>'
        items.append(item + "</li>")
    return "\n".join(items)


async def send_weekly_digest(
    db: AsyncSession, *, now_naive: datetime | None = None, logger=None, dry_run: bool = False
) -> dict:
    """Run the weekly digest job: collect eligible posters for each opted-in
    reader, render, deliver over one SMTP session, then stamp ``digest_sent_at``
    on exactly the readers whose mail went out. ``dry_run=True`` builds but
    neither sends nor stamps — the report reflects exactly who/what would go
    out. Returns a summary dict and never raises (mail is best-effort like
    ``emailer.dispatch_notification_emails``).

    Summary keys: ``locked`` (another worker held the advisory lock),
    ``readers`` (delivered), ``subscribers`` (guest NEWSLETTER delivered),
    ``thread_subscribers`` (guest THREAD digests delivered), ``emails_sent``
    (SMTP-accepted), ``posts`` (distinct posts eligible in the rolling window),
    ``skipped`` (opted-in recipients with nothing in window or no address),
    ``reason`` (machine-readable skip/error label when nothing was delivered;
    absent on a normal empty-delivery)."""
    log = logger or get_logger("digest")
    now = now_naive or utc_now_naive()
    lease = await acquire_advisory_lock(db, _digest_lock_key())
    if not lease.acquired:
        log.info("weekly_digest_locked")
        return {
            "locked": True,
            "readers": 0,
            "subscribers": 0,
            "thread_subscribers": 0,
            "emails_sent": 0,
            "posts": 0,
            "skipped": 0,
            "reason": "locked",
        }
    try:
        posts = await collect_digest_posts(db, now)
        deliveries: list[tuple[models.ReaderNotificationPref, ReaderAccount, datetime, list[models.Post]]] = []
        guest_deliveries: list[tuple[models.NewsletterSubscriber, datetime, list[models.Post]]] = []
        skipped = 0
        for pref, acct, window_start in await collect_digest_recipients(db, now):
            if not acct.email:
                skipped += 1
                continue
            eligible = [p for p in posts if _effective_publish_ts(p, now) >= window_start]
            if pref.digest_language:
                eligible = [p for p in eligible if p.language == pref.digest_language]
            if not eligible:
                skipped += 1
                continue
            deliveries.append((pref, acct, window_start, eligible))
        # Guest subscribers on the weekly cadence run through the SAME job (one
        # advisory lock, one SMTP session, the same window stamping).
        for sub, window_start in await collect_newsletter_digest_recipients(db, now):
            eligible = [p for p in posts if _effective_publish_ts(p, now) >= window_start]
            if sub.digest_language:
                eligible = [p for p in eligible if p.language == sub.digest_language]
            if not eligible:
                skipped += 1
                continue
            guest_deliveries.append((sub, window_start, eligible))
        # Guest thread-followers on the weekly cadence:
        # one digest per (email, post) aggregated from the APPROVED comments in
        # the window — the periodic channel for the otherwise per-comment
        # fan-out, in the same job so a single trigger serves all three.
        thread_deliveries = await collect_guest_thread_digest_deliveries(db, now)

        if dry_run:
            # No SMTP, no stamping — report exactly who/what would go out
            # (independent of SMTP config; it's a preview, even when nobody is
            # eligible today).
            return {
                "locked": False,
                "dry_run": True,
                "readers": len(deliveries),
                "subscribers": len(guest_deliveries),
                "thread_subscribers": len(thread_deliveries),
                "thread_comments": sum(len(comments) for _, _, comments in thread_deliveries),
                "emails_sent": 0,
                "posts": len(posts),
                "skipped": skipped,
            }

        if not deliveries and not guest_deliveries and not thread_deliveries:
            return {
                "locked": False,
                "readers": 0,
                "subscribers": 0,
                "thread_subscribers": 0,
                "emails_sent": 0,
                "posts": len(posts),
                "skipped": skipped,
                "reason": "no_recipients",
            }

        base_url = _env("SITE_URL") or "http://localhost:3000"
        from_addr = _env("SMTP_FROM") or "no-reply@localhost"
        guest_locale = "en" if _is_en_site() else "zh"
        built: list[EmailMessage] = []
        reader_targets: list[models.ReaderNotificationPref] = []
        guest_targets: list[models.NewsletterSubscriber] = []
        thread_targets: list[models.GuestCommentSubscription] = []
        for pref, acct, window_start, eligible in deliveries:
            built.append(
                build_digest_message(
                    from_addr=from_addr,
                    to_email=acct.email,
                    display_name=acct.display_name,
                    posts=eligible,
                    base_url=base_url,
                    window_start=window_start,
                    now_naive=now,
                    # NULL locale reads as the zh site default (build_digest_message
                    # defaults to "zh" and notification_copy treats non-en as zh).
                    locale=acct.locale or "zh",
                )
            )
            reader_targets.append(pref)
        for sub, window_start, eligible in guest_deliveries:
            # Guests have no account or stored locale — the digest renders in
            # the site's configured language parity and its "manage /
            # turn off" footer is the token unsubscribe page, not reader prefs.
            built.append(
                build_digest_message(
                    from_addr=from_addr,
                    to_email=sub.email,
                    display_name=None,
                    posts=eligible,
                    base_url=base_url,
                    window_start=window_start,
                    now_naive=now,
                    locale=guest_locale,
                    manage_url=f"{base_url.rstrip('/')}/newsletter/unsubscribe?token={sub.token}",
                    is_guest=True,
                )
            )
            guest_targets.append(sub)
        thread_post_ids = {sub.post_id for sub, _, _ in thread_deliveries}
        thread_posts_by_id: dict[int, models.Post] = {}
        if thread_post_ids:
            thread_posts_by_id = {
                post.id: post
                for post in (
                    await db.scalars(
                        select(models.Post).where(
                            models.Post.id.in_(thread_post_ids),
                            public_post_clause(now),
                        )
                    )
                ).all()
            }
        for sub, window_start, comments in thread_deliveries:
            # A follow row can outlive its post (an admin deleting the post does
            # not cascade to the additive table), so skip a post that is gone —
            # the job must never raise and never mail a dead thread.
            post = thread_posts_by_id.get(sub.post_id)
            if post is None:
                continue
            built.append(
                build_guest_thread_digest_message(
                    from_addr=from_addr,
                    to_email=sub.email,
                    post=post,
                    comments=comments,
                    base_url=base_url,
                    window_start=window_start,
                    now_naive=now,
                    locale=guest_locale,
                    unsubscribe_url=f"/comment-subscribe/unsubscribe?token={sub.token}",
                )
            )
            thread_targets.append(sub)

        if not is_email_configured():
            return {
                "locked": False,
                "readers": 0,
                "subscribers": 0,
                "thread_subscribers": 0,
                "emails_sent": 0,
                "posts": len(posts),
                "skipped": skipped + len(deliveries) + len(guest_deliveries) + len(thread_deliveries),
                "reason": "smtp_not_configured",
            }

        # Release the read transaction before the external SMTP call so the
        # pooled connection/snapshot is not held open for the whole batch.
        await db.commit()
        smtp_interrupted = False
        try:
            # Per-message flags: a mid-batch failure (one refused recipient)
            # must not stall the rest — and only messages the server accepted
            # stamp digest_sent_at, so a partial delivery never re-mails anyone
            # who already got theirs on the next run.
            delivered = await asyncio.to_thread(send_messages_flags, built)
        except SMTPDeliveryInterrupted as exc:
            delivered = [*exc.flags, *([False] * (len(built) - len(exc.flags)))]
            smtp_interrupted = True
            log.exception("weekly digest SMTP connection interrupted")
        except Exception:  # best effort, retryable
            log.exception("weekly digest SMTP delivery failed")
            return {
                "locked": False,
                "readers": 0,
                "subscribers": 0,
                "thread_subscribers": 0,
                "emails_sent": 0,
                "posts": len(posts),
                "skipped": skipped + len(deliveries) + len(guest_deliveries) + len(thread_deliveries),
                "reason": "smtp_error",
            }
        if smtp_interrupted and not any(delivered):
            return {
                "locked": False,
                "readers": 0,
                "subscribers": 0,
                "thread_subscribers": 0,
                "emails_sent": 0,
                "posts": len(posts),
                "skipped": skipped + len(deliveries) + len(guest_deliveries) + len(thread_deliveries),
                "reason": "smtp_error",
            }

        # Stamp idempotency ONLY on delivered recipients, after SMTP accepted
        # the specific message (never a batch-wide assumption) — readers,
        # newsletter guests and thread followers stamped from their own slices
        # of the acceptance flags.
        n_readers, n_guests = len(reader_targets), len(guest_targets)
        reader_flags = delivered[:n_readers]
        guest_flags = delivered[n_readers : n_readers + n_guests]
        thread_flags = delivered[n_readers + n_guests :]
        # Targeted UPDATEs ignore rows deleted by another session while SMTP
        # was running; ORM dirty stamps would raise StaleDataError and roll
        # back every other recipient's idempotency stamp.
        for pref, was_sent in zip(reader_targets, reader_flags, strict=True):
            if was_sent:
                await db.execute(
                    update(models.ReaderNotificationPref)
                    .where(models.ReaderNotificationPref.reader_id == pref.reader_id)
                    .values(digest_sent_at=now)
                    .execution_options(synchronize_session=False)
                )
                set_committed_value(pref, "digest_sent_at", now)
        for sub, was_sent in zip(guest_targets, guest_flags, strict=True):
            if was_sent:
                await db.execute(
                    update(models.NewsletterSubscriber)
                    .where(models.NewsletterSubscriber.id == sub.id)
                    .values(digest_sent_at=now)
                    .execution_options(synchronize_session=False)
                )
                set_committed_value(sub, "digest_sent_at", now)
        for sub, was_sent in zip(thread_targets, thread_flags, strict=True):
            if was_sent:
                await db.execute(
                    update(models.GuestCommentSubscription)
                    .where(models.GuestCommentSubscription.id == sub.id)
                    .values(digest_sent_at=now)
                    .execution_options(synchronize_session=False)
                )
                set_committed_value(sub, "digest_sent_at", now)
        await db.commit()
        return {
            "locked": False,
            "readers": len(deliveries),
            "subscribers": len(guest_deliveries),
            "thread_subscribers": len(thread_deliveries),
            "emails_sent": sum(delivered),
            "posts": len(posts),
            "skipped": skipped,
        }
    finally:
        await release_advisory_lock(lease, _digest_lock_key())
