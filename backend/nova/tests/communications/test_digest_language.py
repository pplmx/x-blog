"""Weekly-digest content-language preference tests."""

from __future__ import annotations

from datetime import datetime
from email.message import EmailMessage
from secrets import token_urlsafe

import pytest
from sqlalchemy import select

from app import models
from app.auth import ReaderAccount
from app.repositories._base import utc_now_naive
from app.services.digest import send_weekly_digest
from tests.support import FakeSMTP, configure_smtp_sink


@pytest.fixture()
def smtp_sink(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    return configure_smtp_sink(monkeypatch, with_site_headers=True)


async def _post(db_session, title: str, slug: str, language: str) -> None:
    db_session.add(
        models.Post(
            title=title,
            slug=slug,
            content="Body",
            excerpt="Excerpt",
            language=language,
            published=True,
            publish_at=utc_now_naive(),
        )
    )
    await db_session.flush()


async def _reader_pref(db_session, email: str, *, language: str | None) -> int:
    account = ReaderAccount(email=email, password="x", display_name=email.split("@")[0])
    db_session.add(account)
    await db_session.flush()
    db_session.add(
        models.ReaderNotificationPref(
            reader_id=account.id,
            email_weekly_digest=True,
            digest_language=language,
        )
    )
    await db_session.flush()
    return account.id


async def _guest_sub(db_session, email: str, *, language: str | None) -> models.NewsletterSubscriber:
    row = models.NewsletterSubscriber(
        email=email,
        token=token_urlsafe(32),
        is_confirmed=True,
        confirmed_at=datetime.now(),
        digest_weekly=True,
        digest_language=language,
    )
    db_session.add(row)
    await db_session.flush()
    return row


def _plain_text(msg: EmailMessage) -> str:
    parts = [p for p in msg.walk() if p.get_content_type() == "text/plain"]
    decoded: list[str] = []
    for part in parts:
        payload = part.get_payload(decode=True)
        decoded.append(payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload))
    return "\n".join(decoded)


class TestDigestLanguageFiltering:
    async def test_filters_posts_per_reader_and_guest_language(self, db_session, smtp_sink):
        await _post(db_session, "English Story", "lang-en-post", "en")
        await _post(db_session, "中文故事", "lang-zh-post", "zh")
        await _reader_pref(db_session, "reader-en@example.com", language="en")
        await _reader_pref(db_session, "reader-all@example.com", language=None)
        await _guest_sub(db_session, "guest-zh@example.com", language="zh")
        await _guest_sub(db_session, "guest-all@example.com", language=None)

        summary = await send_weekly_digest(db_session)
        assert summary["readers"] == 2
        assert summary["subscribers"] == 2

        by_to = {m["To"]: m for m in smtp_sink.sent}
        en_body = _plain_text(by_to["reader-en@example.com"])
        assert "English Story" in en_body
        assert "中文故事" not in en_body
        all_reader = _plain_text(by_to["reader-all@example.com"])
        assert "English Story" in all_reader
        assert "中文故事" in all_reader
        zh_body = _plain_text(by_to["guest-zh@example.com"])
        assert "中文故事" in zh_body
        assert "English Story" not in zh_body
        all_guest = _plain_text(by_to["guest-all@example.com"])
        assert "English Story" in all_guest
        assert "中文故事" in all_guest

    async def test_recipient_with_no_matching_language_is_skipped(self, db_session, smtp_sink):
        await _post(db_session, "English Story", "lang-only-en", "en")
        reader_id = await _reader_pref(db_session, "only-zh@example.com", language="zh")
        await _guest_sub(db_session, "guest-zh-only@example.com", language="zh")

        summary = await send_weekly_digest(db_session)
        assert summary["readers"] == 0
        assert summary["subscribers"] == 0
        assert summary["skipped"] == 2
        assert smtp_sink.sent == []
        pref = await db_session.get(models.ReaderNotificationPref, reader_id)
        assert pref is not None and pref.digest_sent_at is None


class TestDigestLanguageEndpoints:
    async def test_newsletter_subscribe_confirm_and_token_preference(self, client, db_session):
        response = await client.post(
            "/api/newsletter/subscribe",
            json={
                "email": "lang-sub@example.com",
                "digest_weekly": True,
                "digest_language": "en",
            },
        )
        assert response.status_code == 202
        sub = (
            await db_session.execute(
                select(models.NewsletterSubscriber).where(models.NewsletterSubscriber.email == "lang-sub@example.com")
            )
        ).scalar_one()
        assert sub.digest_language == "en"

        confirmed = await client.post("/api/newsletter/confirm", json={"token": sub.token})
        assert confirmed.status_code == 200
        assert confirmed.json() == {
            "confirmed": True,
            "digest_weekly": True,
            "digest_language": "en",
        }

        changed = await client.post(
            "/api/newsletter/digest-language",
            json={"token": sub.token, "language": "zh"},
        )
        assert changed.status_code == 200
        assert changed.json() == {"digest_language": "zh"}
        cleared = await client.post(
            "/api/newsletter/digest-language",
            json={"token": sub.token, "language": None},
        )
        assert cleared.json() == {"digest_language": None}
        assert (
            await client.post(
                "/api/newsletter/digest-language",
                json={"token": "x" * 40, "language": "en"},
            )
        ).status_code == 404
        assert (
            await client.post(
                "/api/newsletter/digest-language",
                json={"token": sub.token, "language": "fr"},
            )
        ).status_code == 422

    async def test_reader_digest_language_preference_endpoint(self, client):
        registered = await client.post(
            "/api/reader/register",
            json={"email": "lang-reader@example.com", "password": "readerpass123"},
        )
        assert registered.status_code == 201
        headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}

        initial = await client.get("/api/reader/me/notification-preferences", headers=headers)
        assert initial.status_code == 200
        assert initial.json()["digest_language"] is None

        updated = await client.put(
            "/api/reader/me/notification-preferences/digest-language",
            json={"language": "en"},
            headers=headers,
        )
        assert updated.status_code == 200
        assert updated.json()["digest_language"] == "en"

        cleared = await client.put(
            "/api/reader/me/notification-preferences/digest-language",
            json={"language": None},
            headers=headers,
        )
        assert cleared.json()["digest_language"] is None
        bad = await client.put(
            "/api/reader/me/notification-preferences/digest-language",
            json={"language": "fr"},
            headers=headers,
        )
        assert bad.status_code == 422
        assert (
            await client.put(
                "/api/reader/me/notification-preferences/digest-language",
                json={"language": "en"},
            )
        ).status_code == 401
