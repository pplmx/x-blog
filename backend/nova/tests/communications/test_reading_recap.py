"""Monthly personal reading recap email tests."""

from datetime import datetime

from sqlalchemy import select

from app import models
from app.auth import ReaderAccount
from app.services import reading_recap
from app.services.reading_recap import (
    build_reading_recap_message,
    previous_month_period,
    send_monthly_reading_recap,
)


async def _reader_with_january_read(
    db,
    *,
    email: str,
    locale: str | None = "en",
    display_name: str = "Recap Reader",
    active: bool = True,
    month: int = 1,
    minutes: int = 12,
    category_name: str = "Rust",
) -> tuple[ReaderAccount, models.ReaderNotificationPref]:
    acct = ReaderAccount(
        email=email,
        password="x",
        display_name=display_name,
        locale=locale,
        is_active=active,
    )
    db.add(acct)
    await db.flush()
    pref = models.ReaderNotificationPref(reader_id=acct.id, email_monthly_recap=True)
    db.add(pref)
    category = (
        (await db.execute(select(models.Category).where(models.Category.name == category_name))).scalars().first()
    )
    if category is None:
        category = models.Category(name=category_name)
        db.add(category)
        await db.flush()
    post = models.Post(
        title=f"Recap post {email}",
        slug=f"recap-{email.split('@')[0]}-{month}",
        content="body",
        excerpt="excerpt",
        published=True,
        language="en",
        category_id=category.id,
    )
    db.add(post)
    await db.flush()
    db.add(
        models.ReadingHistory(
            reader_id=acct.id,
            post_id=post.id,
            viewed_at=datetime(2026, month, 15, 10),
            reading_minutes=minutes,
        )
    )
    await db.commit()
    await db.refresh(pref)
    return acct, pref


def _fake_smtp(monkeypatch, flags: list[bool] | None = None) -> list:
    sent: list = []

    def fake_send(messages):
        messages = list(messages)
        sent.extend(messages)
        return flags[: len(messages)] if flags is not None else [True] * len(messages)

    monkeypatch.setattr(reading_recap, "send_messages_flags", fake_send)
    monkeypatch.setattr(reading_recap, "is_email_configured", lambda: True)
    monkeypatch.setenv("WEEKLY_DIGEST_TIMEZONE", "UTC")
    monkeypatch.setenv("SITE_URL", "https://blog.example")
    monkeypatch.setenv("SMTP_FROM", "blog@example.com")
    return sent


def test_previous_month_period_rolls_over_year_and_respects_timezone():
    from zoneinfo import ZoneInfo

    period = previous_month_period(datetime(2026, 1, 10, 12), ZoneInfo("UTC"))
    assert (period.year, period.month, period.key) == (2025, 12, "2025-12")
    assert period.start == datetime(2025, 12, 1)
    assert period.end == datetime(2026, 1, 1)

    shanghai = previous_month_period(datetime(2026, 2, 1, 1), ZoneInfo("Asia/Shanghai"))
    assert (shanghai.year, shanghai.month) == (2026, 1)


def test_build_recap_message_localizes_and_escapes_topics():
    msg = build_reading_recap_message(
        from_addr="blog@example.com",
        to_email="reader@example.com",
        display_name="<Reader>",
        review={
            "total_posts": 2,
            "total_reading_minutes": 18,
            "active_days": 2,
            "longest_streak": 2,
            "previous_total_posts": 1,
            "previous_total_reading_minutes": 9,
            "top_categories": [{"name": "<b>Rust</b>", "count": 2}],
            "top_tags": [],
            "top_languages": [{"language": "en", "count": 2}],
        },
        base_url="https://blog.example/",
        year=2026,
        month=1,
        locale="en",
    )
    assert msg["Subject"] == "Your January 2026 reading recap"
    plain = msg.get_body(preferencelist=("plain",))
    assert plain is not None
    text = plain.get_content()
    assert "Articles read: 2" in text
    assert "https://blog.example/month-review?month=2026-01" in text
    assert "https://blog.example/notifications" in text
    html_body = msg.get_body(preferencelist=("html",))
    assert html_body is not None
    html = html_body.get_content()
    assert "&lt;Reader&gt;" in html
    assert "&lt;b&gt;Rust&lt;/b&gt;" in html

    with_tz = build_reading_recap_message(
        from_addr="blog@example.com",
        to_email="reader@example.com",
        display_name="Reader",
        review={
            "total_posts": 1,
            "total_reading_minutes": 5,
            "active_days": 1,
            "longest_streak": 1,
            "previous_total_posts": 0,
            "previous_total_reading_minutes": 0,
        },
        base_url="https://blog.example",
        year=2026,
        month=1,
        locale="en",
        tz_name="Asia/Shanghai",
    )
    with_tz_plain = with_tz.get_body(preferencelist=("plain",))
    assert with_tz_plain is not None
    assert "month-review?month=2026-01&tz=Asia%2FShanghai" in with_tz_plain.get_content()

    anonymous = build_reading_recap_message(
        from_addr="blog@example.com",
        to_email="reader@example.com",
        display_name=None,
        review={
            "total_posts": 1,
            "total_reading_minutes": 5,
            "active_days": 1,
            "longest_streak": 1,
            "previous_total_posts": 0,
            "previous_total_reading_minutes": 0,
        },
        base_url="https://blog.example",
        year=2026,
        month=1,
        locale="en",
    )
    anon_plain = anonymous.get_body(preferencelist=("plain",))
    assert anon_plain is not None
    assert "Hello, here is your reading recap" in anon_plain.get_content()
    anon_html = anonymous.get_body(preferencelist=("html",))
    assert anon_html is not None
    assert "Hello, here is your reading recap" in anon_html.get_content()

    zh = build_reading_recap_message(
        from_addr="blog@example.com",
        to_email="reader@example.com",
        display_name="读者",
        review={
            "total_posts": 2,
            "total_reading_minutes": 18,
            "active_days": 2,
            "longest_streak": 2,
            "previous_total_posts": 1,
            "previous_total_reading_minutes": 9,
        },
        base_url="https://blog.example",
        year=2026,
        month=1,
        locale="zh",
    )
    assert zh["Subject"] == "2026年1月阅读回顾"
    zh_plain = zh.get_body(preferencelist=("plain",))
    assert zh_plain is not None
    assert "读完文章：2 篇" in zh_plain.get_content()


async def test_sends_previous_month_recap_and_stamps_idempotently(db_session, monkeypatch):
    sent = _fake_smtp(monkeypatch)
    acct, pref = await _reader_with_january_read(
        db_session,
        email="recap-one@example.com",
        display_name="<Reader>",
    )
    now = datetime(2026, 2, 10, 12)

    summary = await send_monthly_reading_recap(db_session, now_naive=now)
    assert summary == {
        "locked": False,
        "month": "2026-01",
        "readers": 1,
        "emails_sent": 1,
        "skipped": 0,
    }
    assert len(sent) == 1
    assert sent[0]["To"] == acct.email
    assert "January 2026 reading recap" in sent[0]["Subject"]
    refreshed = await db_session.get(models.ReaderNotificationPref, pref.reader_id)
    assert refreshed.monthly_recap_sent_at == now

    second = await send_monthly_reading_recap(db_session, now_naive=now)
    assert second["emails_sent"] == 0
    assert len(sent) == 1


async def test_dry_run_builds_summary_without_sending_or_stamping(db_session, monkeypatch):
    sent = _fake_smtp(monkeypatch)
    _acct, pref = await _reader_with_january_read(db_session, email="recap-dry@example.com")
    summary = await send_monthly_reading_recap(db_session, now_naive=datetime(2026, 2, 10, 12), dry_run=True)
    assert summary == {
        "locked": False,
        "dry_run": True,
        "month": "2026-01",
        "readers": 1,
        "emails_sent": 0,
        "skipped": 0,
    }
    assert sent == []
    refreshed = await db_session.get(models.ReaderNotificationPref, pref.reader_id)
    assert refreshed.monthly_recap_sent_at is None


async def test_skips_inactive_readers_and_readers_without_reads(db_session, monkeypatch):
    sent = _fake_smtp(monkeypatch)
    await _reader_with_january_read(db_session, email="recap-inactive@example.com", active=False)
    _acct, pref = await _reader_with_january_read(db_session, email="recap-no-reads@example.com", month=2)
    summary = await send_monthly_reading_recap(db_session, now_naive=datetime(2026, 2, 10, 12))
    assert summary["readers"] == 0
    assert summary["emails_sent"] == 0
    assert summary["skipped"] == 1
    assert sent == []
    refreshed = await db_session.get(models.ReaderNotificationPref, pref.reader_id)
    assert refreshed.monthly_recap_sent_at is None


async def test_missing_smtp_skips_without_stamping(db_session, monkeypatch):
    sent = _fake_smtp(monkeypatch)
    monkeypatch.setattr(reading_recap, "is_email_configured", lambda: False)
    _acct, pref = await _reader_with_january_read(db_session, email="recap-smtp@example.com")
    summary = await send_monthly_reading_recap(db_session, now_naive=datetime(2026, 2, 10, 12))
    assert summary["reason"] == "smtp_not_configured"
    assert summary["emails_sent"] == 0
    assert summary["skipped"] == 1
    assert sent == []
    refreshed = await db_session.get(models.ReaderNotificationPref, pref.reader_id)
    assert refreshed.monthly_recap_sent_at is None


async def test_connection_interrupted_after_partial_delivery_stamps_accepted(db_session, monkeypatch):
    """Connection-level SMTP drops keep already-accepted recap flags."""
    from app.infra.emailer import SMTPDeliveryInterrupted

    first_sent = _fake_smtp(monkeypatch)
    _acct_one, pref_one = await _reader_with_january_read(db_session, email="recap-int-a@example.com")
    _acct_two, pref_two = await _reader_with_january_read(db_session, email="recap-int-b@example.com")

    def interrupted(_messages):
        raise SMTPDeliveryInterrupted(OSError("connection dropped"), [True])

    monkeypatch.setattr(reading_recap, "send_messages_flags", interrupted)
    summary = await send_monthly_reading_recap(db_session, now_naive=datetime(2026, 2, 10, 12))
    assert summary["emails_sent"] == 1
    stamps = []
    for pref in (pref_one, pref_two):
        refreshed = await db_session.get(models.ReaderNotificationPref, pref.reader_id)
        stamps.append(refreshed.monthly_recap_sent_at is not None)
    assert sorted(stamps) == [False, True]
    assert first_sent == []


async def test_partial_delivery_stamps_only_accepted_recipients(db_session, monkeypatch):
    _fake_smtp(monkeypatch, flags=[True, False])
    _acct_one, pref_one = await _reader_with_january_read(db_session, email="recap-a@example.com")
    _acct_two, pref_two = await _reader_with_january_read(db_session, email="recap-b@example.com")
    now = datetime(2026, 2, 10, 12)
    first = await send_monthly_reading_recap(db_session, now_naive=now)
    assert first["emails_sent"] == 1
    rows = {
        row.reader_id: row
        for row in (
            await db_session.execute(
                select(models.ReaderNotificationPref).where(
                    models.ReaderNotificationPref.reader_id.in_([pref_one.reader_id, pref_two.reader_id])
                )
            )
        ).scalars()
    }
    stamps = sorted(row.monthly_recap_sent_at is not None for row in rows.values())
    assert stamps == [False, True]

    sent_retry = _fake_smtp(monkeypatch, flags=[True])
    second = await send_monthly_reading_recap(db_session, now_naive=now)
    assert second["readers"] == 1
    assert second["emails_sent"] == 1
    assert len(sent_retry) == 1
    for pref in (pref_one, pref_two):
        refreshed = await db_session.get(models.ReaderNotificationPref, pref.reader_id)
        assert refreshed.monthly_recap_sent_at == now
