"""Reader password-reset contract tests.

The last reader self-service gap: a reader who forgot their password had no
recovery path (in-account change requires an existing session), and
password-reset was repeatedly deferred for "needs SMTP infra" — which
built. This flow ships it as a stateless signed reset token + reset email.

Critical properties:
- POST /api/reader/password-reset/request always returns the *same* 202 for a
  known and an unknown email (no account-existence oracle); the only 503 is
  the account-agnostic pre-lookup SMTP-unconfigured condition; send failures
  are swallowed (no status oracle); only active accounts get mail, so
  deactivation state is never probed either.
- POST /api/reader/password-reset/confirm redeems a valid token: sets the new
  password (8..72), bumps token_version so all pre-change JWTs *and* the used
  reset token die, and returns a fresh reader session for non-2FA accounts.
  A 2FA-enabled account gets no access token and must complete /login/2fa after
  the reset — mailbox control alone never bypasses the second factor.
- The reset token has its own audience: it can never be replayed as a reader
  credential, and an expired/wrong-audience/wrong-version token is a 400.
"""

import time
import urllib.parse

import jwt as pyjwt
import pyotp
import pytest
from sqlalchemy import select

from app.auth import (
    ALGORITHM,
    READER_PASSWORD_RESET_AUDIENCE,
    SECRET_KEY,
)
from tests.support import FakeSMTP, configure_smtp_sink
from tests.support import auth_header as _auth


@pytest.fixture()
def smtp_sink(monkeypatch) -> type[FakeSMTP]:
    """Configure SMTP against the fake sink and reset its capture per test."""
    return configure_smtp_sink(monkeypatch, with_site_headers=True)


async def _register(client, email="reset@example.com", password="readerpass123"):
    return await client.post(
        "/api/reader/register",
        json={"email": email, "password": password},
    )


async def _request(client, email, **extra):
    return await client.post("/api/reader/password-reset/request", json={"email": email, **extra})


async def _confirm(client, token, new_password="newpass456", **extra):
    return await client.post(
        "/api/reader/password-reset/confirm",
        json={"token": token, "new_password": new_password, **extra},
    )


def _reset_link() -> str | None:
    """The reset URL from the single captured email (text part), or None."""
    if not FakeSMTP.sent:
        return None
    msg = FakeSMTP.sent[-1]
    text = next(p for p in msg.walk() if p.get_content_type() == "text/plain").get_content()
    for line in text.splitlines():
        if "https://" in line:
            return line.strip()
    return None


def _token_from_link() -> str | None:
    link = _reset_link()
    if not link:
        return None
    return urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("token", [None])[0]


class TestRequest:
    async def test_known_email_sends_one_reset_mail(self, client, smtp_sink):
        await _register(client)
        resp = await _request(client, "RESET@example.com")  # case-insensitive lookup
        assert resp.status_code == 202, resp.text
        assert len(FakeSMTP.sent) == 1
        assert FakeSMTP.sent[0]["To"] == "reset@example.com"
        # The reset page deep link carries the token.
        assert "/reset-password?token=" in _reset_link()

    async def test_unknown_email_is_identical_202_and_no_mail(self, client, smtp_sink):
        resp = await _request(client, "nobody@example.com")
        assert resp.status_code == 202, resp.text
        assert len(FakeSMTP.sent) == 0

    async def test_case_insensitive_lookup(self, client, smtp_sink):
        await _register(client, email="Mixed@Example.com")
        resp = await _request(client, "mIXeD@example.COM")
        assert resp.status_code == 202
        assert len(FakeSMTP.sent) == 1
        assert FakeSMTP.sent[0]["To"] == "mixed@example.com"

    async def test_deactivated_reader_gets_no_mail_but_same_202(self, client, smtp_sink, db_session):
        await _register(client)
        from app.auth import ReaderAccount

        reader = (
            await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == "reset@example.com"))
        ).scalar_one_or_none()
        assert reader is not None
        reader.is_active = False
        await db_session.commit()
        resp = await _request(client, "reset@example.com")
        assert resp.status_code == 202, resp.text
        assert len(FakeSMTP.sent) == 0  # no mail, same generic response

    async def test_send_failure_does_not_reveal_account_existence(self, client, smtp_sink, monkeypatch):
        await _register(client)

        def _refuse(*_args, **_kwargs) -> bool:
            return False

        monkeypatch.setattr("app.services.reader.emailer.send_password_reset_email", _refuse)
        known = await _request(client, "reset@example.com")
        unknown = await _request(client, "ghost@example.com")
        assert known.status_code == 202
        assert unknown.status_code == 202
        assert known.json() == unknown.json()

        def _boom(*_args, **_kwargs) -> bool:
            raise OSError("smtp down")

        monkeypatch.setattr("app.services.reader.emailer.send_password_reset_email", _boom)
        known_boom = await _request(client, "reset@example.com")
        unknown_boom = await _request(client, "ghost@example.com")
        assert known_boom.status_code == 202
        assert unknown_boom.status_code == 202
        assert known_boom.json() == unknown_boom.json()

    async def test_missing_smtp_config_is_account_agnostic_503(self, client, monkeypatch):
        monkeypatch.delenv("SMTP_HOST", raising=False)
        await _register(client)
        known = await _request(client, "reset@example.com")
        assert known.status_code == 503
        unknown = await _request(client, "ghost@example.com")
        assert unknown.status_code == 503
        # Identical error detail — the 503 reveals config, never account state.
        assert known.json()["error"]["message"] == unknown.json()["error"]["message"]

    async def test_invalid_email_is_422(self, client):
        resp = await _request(client, "not-an-email")
        assert resp.status_code == 422


class TestConfirm:
    async def test_valid_token_sets_new_password_and_auto_logs_in(self, client, smtp_sink):
        reg = await _register(client)
        old_token = reg.json()["access_token"]
        await _request(client, "reset@example.com")
        reset_token = _token_from_link()
        assert reset_token

        resp = await _confirm(client, reset_token)
        assert resp.status_code == 200, resp.text
        fresh = resp.json()["access_token"]
        assert resp.json()["reader"]["email"] == "reset@example.com"

        # New password works; old is dead.
        assert (
            await client.post("/api/reader/login", json={"email": "reset@example.com", "password": "newpass456"})
        ).status_code == 200
        assert (
            await client.post("/api/reader/login", json={"email": "reset@example.com", "password": "readerpass123"})
        ).status_code == 401
        # Pre-reset reader JWT revoked (token_version bump); fresh session works.
        assert (await client.get("/api/reader/me", headers=_auth(old_token))).status_code == 401
        assert (await client.get("/api/reader/me", headers=_auth(fresh))).status_code == 200

    async def test_2fa_reader_reset_requires_login_and_code(self, client, smtp_sink):
        reg = await _register(client)
        token = reg.json()["access_token"]
        setup = (await client.post("/api/reader/me/2fa/setup", headers=_auth(token))).json()
        code = pyotp.TOTP(setup["secret"]).now()
        (
            await client.post(
                "/api/reader/me/2fa/enable",
                headers=_auth(token),
                json={"current_password": "readerpass123", "code": code},
            )
        ).raise_for_status()

        await _request(client, "reset@example.com")
        reset_token = _token_from_link()
        assert reset_token
        resp = await _confirm(client, reset_token)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["access_token"] is None
        assert body["two_factor_required"] is True

        login = await client.post(
            "/api/reader/login",
            json={"email": "reset@example.com", "password": "newpass456"},
        )
        assert login.status_code == 200
        assert login.json()["two_factor_required"] is True
        assert login.json()["mfa_token"]
        code = pyotp.TOTP(setup["secret"]).now()
        final = await client.post(
            "/api/reader/login/2fa",
            json={"mfa_token": login.json()["mfa_token"], "code": code},
        )
        assert final.status_code == 200, final.text
        assert final.json()["access_token"]

    async def test_reset_invalidates_pending_email_change(self, client, db_session, smtp_sink):
        from app.auth import ReaderAccount

        reg = await _register(client)
        token = reg.json()["access_token"]
        await client.post(
            "/api/reader/me/email/request",
            json={"new_email": "attacker@example.com", "current_password": "readerpass123"},
            headers=_auth(token),
        )
        msg = FakeSMTP.sent[-1]
        text = next(p for p in msg.walk() if p.get_content_type() == "text/plain").get_content()
        email_link = next(tok for tok in text.split() if "http" in tok and "/email-change" in tok).rstrip('.,"')
        email_token = urllib.parse.parse_qs(urllib.parse.urlparse(email_link).query)["token"][0]

        await _request(client, "reset@example.com")
        reset_token = _token_from_link()
        assert reset_token
        reset = await _confirm(client, reset_token)
        assert reset.status_code == 200, reset.text

        confirm = await client.post("/api/reader/me/email/confirm", json={"token": email_token})
        assert confirm.status_code == 400
        acct = (
            await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == "reset@example.com"))
        ).scalar_one()
        assert acct.email == "reset@example.com"
        assert acct.email_change_token is None
        assert acct.email_change_pending is None
        assert acct.email_change_requested_at is None

    async def test_reset_token_is_single_use(self, client, smtp_sink):
        await _register(client)
        await _request(client, "reset@example.com")
        reset_token = _token_from_link()
        assert (await _confirm(client, reset_token)).status_code == 200
        # Replaying the same token after success is a 400 (ver no longer matches).
        replay = await _confirm(client, reset_token, new_password="another456")
        assert replay.status_code == 400
        # The password from the first reset is untouched.
        assert (
            await client.post("/api/reader/login", json={"email": "reset@example.com", "password": "readerpass123"})
        ).status_code == 401
        assert (
            await client.post("/api/reader/login", json={"email": "reset@example.com", "password": "newpass456"})
        ).status_code == 200

    async def test_expired_token_rejected(self, client, smtp_sink):
        await _register(client)
        expired = pyjwt.encode(
            {
                "sub": "1",
                "ver": 0,
                "aud": READER_PASSWORD_RESET_AUDIENCE,
                "exp": int(time.time()) - 60,
            },
            SECRET_KEY,
            algorithm=ALGORITHM,
        )
        resp = await _confirm(client, expired)
        assert resp.status_code == 400, resp.text
        assert "Invalid or expired" in resp.json()["error"]["message"]

    async def test_tampered_token_rejected(self, client, smtp_sink):
        await _register(client)
        resp = await _confirm(client, "not.a.real.token")
        assert resp.status_code == 400
        assert "Invalid or expired" in resp.json()["error"]["message"]

    async def test_reader_jwt_cannot_redeem_as_reset(self, client, smtp_sink):
        """A reader JWT (aud=x-blog-reader) must never unlock a password reset."""
        reg = await _register(client)
        reader_token = reg.json()["access_token"]
        resp = await _confirm(client, reader_token)
        assert resp.status_code == 400

    async def test_reset_token_cannot_auth_as_reader(self, client, smtp_sink):
        """The reset token's own audience keeps it off /api/reader/me."""
        await _register(client)
        await _request(client, "reset@example.com")
        reset_token = _token_from_link()
        assert (await client.get("/api/reader/me", headers=_auth(reset_token))).status_code == 401

    async def test_new_password_validation(self, client, smtp_sink):
        await _register(client)
        await _request(client, "reset@example.com")
        reset_token = _token_from_link()
        too_short = await _confirm(client, reset_token, new_password="short")
        assert too_short.status_code == 422
        too_long = await _confirm(client, reset_token, new_password="x" * 73)
        assert too_long.status_code == 422

    async def test_reset_compare_and_swap_allows_one_winner(self, client, smtp_sink, db_session):
        """Two confirmations that read the same epoch cannot both redeem."""
        from app.auth import ReaderAccount, consume_password_reset, get_password_hash

        await _register(client)
        await _request(client, "reset@example.com")
        reset_token = _token_from_link()
        assert reset_token
        reader = (
            await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == "reset@example.com"))
        ).scalar_one()
        expected = reader.token_version or 0

        assert await consume_password_reset(db_session, reader.id, expected, get_password_hash("firstpass456")) is True
        # The second confirm read the same token_version before the first wrote.
        assert (
            await consume_password_reset(db_session, reader.id, expected, get_password_hash("secondpass456"))
        ) is False
        await db_session.commit()
        await db_session.refresh(reader)

        assert (
            await client.post("/api/reader/login", json={"email": "reset@example.com", "password": "firstpass456"})
        ).status_code == 200
        assert (
            await client.post("/api/reader/login", json={"email": "reset@example.com", "password": "secondpass456"})
        ).status_code == 401
        # The link itself is spent by the winning bump.
        assert (await _confirm(client, reset_token, new_password="thirdpass456")).status_code == 400
