"""Shared test support helpers (not collected as tests)."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage

import pytest


class FakeSMTP:
    """Minimal ``smtplib.SMTP`` stand-in recording every delivered message."""

    instances: list[FakeSMTP] = []
    sent: list[EmailMessage] = []
    fail_on_send: bool = False
    # Recipients that receive an SMTPRecipientsRefused on send_message (used to
    # exercise partial-delivery idempotency in digest tests).
    refuse_to: set[str] | None = None

    def __init__(self, host: str = "localhost", port: int = 0, timeout: float | None = None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.logged_in: tuple[str, str] | None = None
        self.tls_started = False
        FakeSMTP.instances.append(self)

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def starttls(self, context: object = None) -> None:
        self.tls_started = True

    def login(self, user: str, password: str) -> None:
        self.logged_in = (user, password)

    def send_message(self, msg: EmailMessage) -> None:
        if FakeSMTP.fail_on_send:
            raise OSError("smtp down")
        if FakeSMTP.refuse_to and msg["To"] in FakeSMTP.refuse_to:
            raise smtplib.SMTPRecipientsRefused({msg["To"]: (550, b"mailbox full")})
        FakeSMTP.sent.append(msg)

    def quit(self) -> None:
        return None


def reset_fake_smtp() -> None:
    """Clear per-test capture state on the shared fake SMTP sink."""
    FakeSMTP.instances = []
    FakeSMTP.sent = []
    FakeSMTP.fail_on_send = False
    FakeSMTP.refuse_to = None


def configure_smtp_sink(
    monkeypatch: pytest.MonkeyPatch,
    *,
    with_site_headers: bool = False,
) -> type[FakeSMTP]:
    """Point emailer's smtplib.SMTP at the shared fake and reset its capture."""
    reset_fake_smtp()
    monkeypatch.setattr("app.infra.emailer.smtplib.SMTP", FakeSMTP)
    monkeypatch.setenv("SMTP_HOST", "smtp.test.example")
    monkeypatch.setenv("SMTP_PORT", "2525")
    if with_site_headers:
        monkeypatch.setenv("SMTP_FROM", "blog@example.com")
        monkeypatch.setenv("SITE_URL", "https://blog.example.com")
    return FakeSMTP


def auth_header(token: str) -> dict[str, str]:
    """Bearer Authorization header for an access token."""
    return {"Authorization": f"Bearer {token}"}


async def register_reader(client, email: str, password: str = "readerpass123"):
    """POST reader self-registration and return the raw response."""
    return await client.post("/api/reader/register", json={"email": email, "password": password})


async def create_admin_post(client, auth_headers: dict[str, str], *, slug: str, **overrides) -> int:
    """Create a draft admin post via the API and return its id."""
    payload = {
        "title": f"Post {slug}",
        "slug": slug,
        "content": f"# {slug}",
        "published": False,
        **overrides,
    }
    response = await client.post(
        "/api/admin/posts",
        json=payload,
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]
