"""Monthly reading recap email for opted-in readers.

The weekly digest re-discovers new posts; this recurring email is personal:
once a month it summarizes the previous calendar month's reading activity
from the reader's server-backed history (articles read, minutes, active days,
top topics) and links to the private /month-review page. It is strictly
opt-in (``ReaderNotificationPref.email_monthly_recap``, off by default),
respects deactivated accounts, and stamps ``monthly_recap_sent_at`` only after
SMTP accepts that reader's message so a retry never duplicates mail.

The periodic worker (``xblog.monthly_reading_recap``) and the CLI can both
trigger it; the Postgres advisory lock guards overlapping runs. Best effort:
missing SMTP or a render/send error never raises.
"""

from __future__ import annotations

import asyncio
import html
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from urllib.parse import quote
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app import models
from app.auth import ReaderAccount
from app.core.config import digest_timezone
from app.infra.advisory_lock import acquire_advisory_lock, release_advisory_lock
from app.infra.emailer import SMTPDeliveryInterrupted, _env, is_email_configured, send_messages_flags
from app.middleware.logging import get_logger
from app.repositories._base import utc_now_naive
from app.repositories.reading_history import reader_month_review

_RECAP_LOCK_KEY = 0x78625243
_RECAP_LOCK_KEY_ENV = "X_BLOG_READING_RECAP_LOCK_KEY"


@dataclass(frozen=True)
class RecapPeriod:
    year: int
    month: int
    start: datetime
    end: datetime

    @property
    def key(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


def _recap_lock_key() -> int:
    return int(os.environ.get(_RECAP_LOCK_KEY_ENV, str(_RECAP_LOCK_KEY)))


def _digest_timezone() -> ZoneInfo:
    return digest_timezone()


def previous_month_period(now_naive: datetime, zone: ZoneInfo) -> RecapPeriod:
    """The calendar month immediately before ``now_naive`` in ``zone``.

    Returns naive-UTC [start, end) bounds so SQL comparisons stay aligned with
    the history columns, while the recalled month itself follows the site's
    digest timezone (the same zone used by the periodic worker).
    """
    aware = now_naive if now_naive.tzinfo is not None else now_naive.replace(tzinfo=UTC)
    local_now = aware.astimezone(zone)
    if local_now.month == 1:
        year, month = local_now.year - 1, 12
    else:
        year, month = local_now.year, local_now.month - 1
    start = datetime(year, month, 1, tzinfo=zone)
    end_year = year + 1 if month == 12 else year
    end_month = 1 if month == 12 else month + 1
    end = datetime(end_year, end_month, 1, tzinfo=zone)
    return RecapPeriod(
        year=year,
        month=month,
        start=start.astimezone(UTC).replace(tzinfo=None),
        end=end.astimezone(UTC).replace(tzinfo=None),
    )


async def collect_recap_recipients(
    db: AsyncSession, period_end: datetime
) -> list[tuple[models.ReaderNotificationPref, ReaderAccount]]:
    """Active readers opted into the monthly recap, not yet sent this period."""
    rows = (
        await db.execute(
            select(models.ReaderNotificationPref, ReaderAccount)
            .join(ReaderAccount, ReaderAccount.id == models.ReaderNotificationPref.reader_id)
            .where(
                models.ReaderNotificationPref.email_monthly_recap.is_(True),
                ReaderAccount.is_active.is_(True),
            )
        )
    ).all()
    return [
        (pref, acct)
        for pref, acct in rows
        if acct.email and (pref.monthly_recap_sent_at is None or pref.monthly_recap_sent_at < period_end)
    ]


def _month_label(year: int, month: int, en: bool) -> str:
    if en:
        return datetime(year, month, 1).strftime("%B %Y")
    return f"{year}年{month}月"


def _top_names(items: list[dict] | None, key: str) -> str:
    return ", ".join(str(item.get(key, "")) for item in (items or []) if item.get(key))


def build_reading_recap_message(
    *,
    from_addr: str,
    to_email: str,
    display_name: str | None,
    review: dict,
    base_url: str,
    year: int,
    month: int,
    locale: str = "zh",
    manage_url: str | None = None,
    tz_name: str | None = None,
) -> EmailMessage:
    """Build the localized text + HTML monthly recap email.

    Every reader-controlled string (display name, taxonomy names) is
    HTML-escaped in the HTML part; plain-text values stay raw. Links are
    absolute so mail clients can open the month review and prefs directly.
    """
    en = locale in ("en", "en-US")
    base = base_url.rstrip("/")
    manage = manage_url or f"{base}/notifications"
    review_url = f"{base}/month-review?month={year:04d}-{month:02d}"
    if tz_name:
        review_url = f"{review_url}&tz={quote(tz_name, safe='')}"
    label = _month_label(year, month, en)
    name = display_name or ""
    totals = {
        "posts": int(review.get("total_posts", 0)),
        "minutes": int(review.get("total_reading_minutes", 0)),
        "active_days": int(review.get("active_days", 0)),
        "streak": int(review.get("longest_streak", 0)),
        "prev_posts": int(review.get("previous_total_posts", 0)),
        "prev_minutes": int(review.get("previous_total_reading_minutes", 0)),
    }
    categories = _top_names(review.get("top_categories"), "name")
    tags = _top_names(review.get("top_tags"), "name")
    languages = _top_names(review.get("top_languages"), "language")

    if en:
        subject = f"Your {label} reading recap"
        greeting = f"{name}, " if name else "Hello, "
        text_lines = [
            f"{greeting}here is your reading recap for {label}.",
            "",
            f"Articles read: {totals['posts']}",
            f"Minutes read: {totals['minutes']}",
            f"Active days: {totals['active_days']}",
            f"Longest streak: {totals['streak']} days",
            f"Last month: {totals['prev_posts']} articles · {totals['prev_minutes']} minutes",
        ]
        if categories:
            text_lines.append(f"Top categories: {categories}")
        if tags:
            text_lines.append(f"Top tags: {tags}")
        if languages:
            text_lines.append(f"Languages: {languages}")
        text_lines.extend(
            [
                "",
                f"View your month in review: {review_url}",
                "",
                f"Manage or turn off monthly recaps: {manage}",
            ]
        )
        html_greeting = f"{html.escape(name)}, " if name else "Hello, "
        html_topics = []
        if categories:
            html_topics.append(f"<li><strong>Top categories:</strong> {html.escape(categories)}</li>")
        if tags:
            html_topics.append(f"<li><strong>Top tags:</strong> {html.escape(tags)}</li>")
        if languages:
            html_topics.append(f"<li><strong>Languages:</strong> {html.escape(languages)}</li>")
        html_body = (
            '<div style="font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;'
            'max-width:640px;margin:0 auto;padding:24px">'
            f'<h1 style="font-size:20px">Your {html.escape(label)} reading recap</h1>'
            f"<p>{html_greeting}here is your reading recap for {html.escape(label)}.</p>"
            '<ul style="line-height:1.6">'
            f"<li><strong>Articles read:</strong> {totals['posts']}</li>"
            f"<li><strong>Minutes read:</strong> {totals['minutes']}</li>"
            f"<li><strong>Active days:</strong> {totals['active_days']}</li>"
            f"<li><strong>Longest streak:</strong> {totals['streak']} days</li>"
            f"<li><strong>Last month:</strong> {totals['prev_posts']} articles · {totals['prev_minutes']} minutes</li>"
            f"{''.join(html_topics)}"
            "</ul>"
            f'<p><a href="{html.escape(review_url, quote=True)}">View your month in review</a></p>'
            '<p style="color:#888;font-size:13px">'
            f'<a href="{html.escape(manage, quote=True)}">Manage or turn off monthly recaps</a>.</p>'
            "</div>"
        )
    else:
        subject = f"{label}阅读回顾"
        greeting = f"{name}，" if name else "你好，"
        text_lines = [
            f"{greeting}这是你 {label} 的阅读回顾。",
            "",
            f"读完文章：{totals['posts']} 篇",
            f"阅读时长：{totals['minutes']} 分钟",
            f"活跃天数：{totals['active_days']} 天",
            f"最长连续阅读：{totals['streak']} 天",
            f"上月：{totals['prev_posts']} 篇 · {totals['prev_minutes']} 分钟",
        ]
        if categories:
            text_lines.append(f"常读分类：{categories}")
        if tags:
            text_lines.append(f"常读标签：{tags}")
        if languages:
            text_lines.append(f"阅读语言：{languages}")
        text_lines.extend(
            [
                "",
                f"查看月度回顾：{review_url}",
                "",
                f"管理或关闭月度回顾：{manage}",
            ]
        )
        html_greeting = f"{html.escape(name)}，" if name else "你好，"
        html_topics = []
        if categories:
            html_topics.append(f"<li><strong>常读分类：</strong>{html.escape(categories)}</li>")
        if tags:
            html_topics.append(f"<li><strong>常读标签：</strong>{html.escape(tags)}</li>")
        if languages:
            html_topics.append(f"<li><strong>阅读语言：</strong>{html.escape(languages)}</li>")
        html_body = (
            '<div style="font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;'
            'max-width:640px;margin:0 auto;padding:24px">'
            f'<h1 style="font-size:20px">{html.escape(label)}阅读回顾</h1>'
            f"<p>{html_greeting}这是你 {html.escape(label)} 的阅读回顾。</p>"
            '<ul style="line-height:1.6">'
            f"<li><strong>读完文章：</strong>{totals['posts']} 篇</li>"
            f"<li><strong>阅读时长：</strong>{totals['minutes']} 分钟</li>"
            f"<li><strong>活跃天数：</strong>{totals['active_days']} 天</li>"
            f"<li><strong>最长连续阅读：</strong>{totals['streak']} 天</li>"
            f"<li><strong>上月：</strong>{totals['prev_posts']} 篇 · {totals['prev_minutes']} 分钟</li>"
            f"{''.join(html_topics)}"
            "</ul>"
            f'<p><a href="{html.escape(review_url, quote=True)}">查看月度回顾</a></p>'
            '<p style="color:#888;font-size:13px">'
            f'<a href="{html.escape(manage, quote=True)}">管理或关闭月度回顾</a>。</p>'
            "</div>"
        )

    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content("\n".join(text_lines))
    msg.add_alternative(html_body, subtype="html")
    return msg


async def send_monthly_reading_recap(
    db: AsyncSession,
    *,
    now_naive: datetime | None = None,
    logger=None,
    dry_run: bool = False,
) -> dict:
    """Deliver the previous-month reading recap to opted-in active readers.

    Summary keys: ``locked``, ``month`` (YYYY-MM), ``readers`` (messages built
    or sent), ``emails_sent`` (SMTP-accepted), ``skipped`` (opted-in readers
    with no reads/missing address or delivery skipped), ``dry_run`` on previews
    and ``reason`` for machine-readable skip/error outcomes.
    """
    log = logger or get_logger("reading_recap")
    now = now_naive or utc_now_naive()
    zone = _digest_timezone()
    period = previous_month_period(now, zone)
    lease = await acquire_advisory_lock(db, _recap_lock_key())
    if not lease.acquired:
        log.info("monthly_reading_recap_locked")
        return {
            "locked": True,
            "month": period.key,
            "readers": 0,
            "emails_sent": 0,
            "skipped": 0,
            "reason": "locked",
        }
    try:
        deliveries: list[tuple[models.ReaderNotificationPref, ReaderAccount, dict]] = []
        skipped = 0
        for pref, acct in await collect_recap_recipients(db, period.end):
            if not acct.email:
                skipped += 1
                continue
            review = await reader_month_review(
                db,
                pref.reader_id,
                year=period.year,
                month=period.month,
                tz=zone,
                top_limit=3,
            )
            if int(review.get("total_posts", 0)) == 0:
                skipped += 1
                continue
            deliveries.append((pref, acct, review))

        if dry_run:
            return {
                "locked": False,
                "dry_run": True,
                "month": period.key,
                "readers": len(deliveries),
                "emails_sent": 0,
                "skipped": skipped,
            }
        if not deliveries:
            return {
                "locked": False,
                "month": period.key,
                "readers": 0,
                "emails_sent": 0,
                "skipped": skipped,
                "reason": "no_recipients",
            }
        if not is_email_configured():
            return {
                "locked": False,
                "month": period.key,
                "readers": 0,
                "emails_sent": 0,
                "skipped": skipped + len(deliveries),
                "reason": "smtp_not_configured",
            }

        base_url = _env("SITE_URL") or "http://localhost:3000"
        from_addr = _env("SMTP_FROM") or "no-reply@localhost"
        built = [
            build_reading_recap_message(
                from_addr=from_addr,
                to_email=acct.email,
                display_name=acct.display_name,
                review=review,
                base_url=base_url,
                year=period.year,
                month=period.month,
                locale=acct.locale or "zh",
                tz_name=str(zone),
            )
            for _pref, acct, review in deliveries
        ]
        # End the read transaction before the external SMTP call.
        await db.commit()
        smtp_interrupted = False
        try:
            delivered = await asyncio.to_thread(send_messages_flags, built)
        except SMTPDeliveryInterrupted as exc:
            delivered = [*exc.flags, *([False] * (len(built) - len(exc.flags)))]
            smtp_interrupted = True
            log.exception("monthly reading recap SMTP connection interrupted")
        except Exception:  # best effort; retryable on the next tick
            log.exception("monthly reading recap SMTP delivery failed")
            return {
                "locked": False,
                "month": period.key,
                "readers": 0,
                "emails_sent": 0,
                "skipped": skipped + len(deliveries),
                "reason": "smtp_error",
            }
        if smtp_interrupted and not any(delivered):
            return {
                "locked": False,
                "month": period.key,
                "readers": 0,
                "emails_sent": 0,
                "skipped": skipped + len(deliveries),
                "reason": "smtp_error",
            }
        for (pref, _acct, _review), was_sent in zip(deliveries, delivered, strict=True):
            if was_sent:
                await db.execute(
                    update(models.ReaderNotificationPref)
                    .where(models.ReaderNotificationPref.reader_id == pref.reader_id)
                    .values(monthly_recap_sent_at=now)
                    .execution_options(synchronize_session=False)
                )
                set_committed_value(pref, "monthly_recap_sent_at", now)
        await db.commit()
        return {
            "locked": False,
            "month": period.key,
            "readers": len(deliveries),
            "emails_sent": sum(delivered),
            "skipped": skipped,
        }
    finally:
        await release_advisory_lock(lease, _recap_lock_key())
