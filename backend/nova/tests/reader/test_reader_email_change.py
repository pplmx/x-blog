"""Reader email-change with verification contract tests.

Account management is otherwise complete (display name, avatar, password
rotation, locale, data export, account delete) but the login email is
immutable with no verification flow, so a reader whose address changed is
stranded: per-event mail and the weekly digest go to the dead address and the
only "fix" is deleting the account (total data loss). This suite covers the
authenticated request (current password + new email, emailed verification link
to the NEW address) and the one-time token confirm (swap + revoke stale
sessions + auto-login), mirroring the password-reset contract.

Key properties:
- POST /api/reader/me/email/request requires auth (401 anonymous); verifies the
  current password (401 wrong), rejects the current email (400), rejects an
  address already used by another account (409, mirroring register), is 503
  when SMTP is unconfigured; otherwise 202 + a verification mail to the NEW
  address carrying a one-time link. Repeating the request replaces the
  previous pending change (single active flow).
- POST /api/reader/me/email/confirm needs no auth (the emailed link is the
  credential) and is one-time: it swaps the reader's email, clears the pending
  state, bumps token_version (revoking every pre-change session) and returns a
  fresh auto-login session. A second click / unknown / expired token is a 400
  (indistinguishable), and a target that got taken while pending is a 409.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app import auth
from tests.support import FakeSMTP, configure_smtp_sink


async def _register(client, email: str, password: str = "readerpass123"):
    r = await client.post(
        "/api/reader/register",
        json={"email": email, "password": password, "display_name": "E2E Reader"},
    )
    assert r.status_code == 201
    return r.json()["access_token"]


def _verify_link(smtp_sink: type[FakeSMTP], address: str) -> str:
    """Extract the email-change verification link addressed to ``address``."""
    msg = next(m for m in smtp_sink.sent if m["To"] == address)
    for part in msg.walk():
        if part.get_content_type() == "text/plain":
            body = part.get_payload(decode=True).decode("utf-8", "replace")
            for tok in body.split():
                if tok.startswith("http") and "/email-change" in tok:
                    return tok.rstrip('.,"')
    raise AssertionError(f"no email-change link to {address}: {[m['To'] for m in smtp_sink.sent]}")


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _assert_not_persisted(db_session, email: str) -> None:
    """Assert the 503'd request left NO pending email-change state on disk.

    The app's request runs inside the SAME shared ``db_session`` (get_db
    override), so a 503 that never commits still leaves un-flushed token/
    pending attributes on the identity-mapped object. Expunging the session
    detaches that object, then the next query SELECTs the real transaction
    state — which is what the "nothing is persisted" contract is about."""
    db_session.expunge_all()
    acct = (await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == email))).scalar_one()
    assert acct.email_change_token is None
    assert acct.email_change_pending is None
    assert acct.email_change_requested_at is None


@pytest.fixture()
def smtp_sink(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    """Point SMTP at the fake sink and reset its capture per test."""
    return configure_smtp_sink(monkeypatch)


async def test_request_requires_auth(client):
    """Anonymous / non-reader calls are 401 (the request is authenticated)."""
    assert (
        await client.post(
            "/api/reader/me/email/request",
            json={"new_email": "new@example.com", "current_password": "x"},
        )
    ).status_code == 401
    assert (await client.post("/api/reader/me/email/confirm", json={"token": "x"})).status_code == 400


async def test_request_rejects_wrong_password(client):
    token = await _register(client, "alice@example.com")
    r = await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new@example.com", "current_password": "wrongpass"},
        headers=_bearer(token),
    )
    assert r.status_code == 401


async def test_request_rejects_current_email_and_taken_email(client):
    first = await _register(client, "first@example.com")
    await _register(client, "second@example.com")

    # Same address as current is a 400 (nothing to change).
    r = await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "first@example.com", "current_password": "readerpass123"},
        headers=_bearer(first),
    )
    assert r.status_code == 400

    # An address already used by ANOTHER account is a 409 (mirroring register).
    r = await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "second@example.com", "current_password": "readerpass123"},
        headers=_bearer(first),
    )
    assert r.status_code == 409


async def test_request_emails_verification_link_and_stores_pending(client, db_session, smtp_sink):
    token = await _register(client, "alice@example.com")
    r = await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new-alice@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    assert r.status_code == 202
    assert r.json() == {"message": "A verification link is on its way to the new address"}

    # The mail went to the NEW address with the one-time link, not the old one.
    assert not any(m["To"] == "alice@example.com" for m in smtp_sink.sent)
    _verify_link(smtp_sink, "new-alice@example.com")

    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    assert acct.email_change_pending == "new-alice@example.com"
    assert acct.email_change_token
    assert acct.email_change_requested_at is not None
    # The current email is unchanged and the old session still works.
    assert acct.email == "alice@example.com"
    assert (await client.get("/api/reader/me", headers=_bearer(token))).status_code == 200


async def test_request_replaces_previous_pending(client, db_session, smtp_sink):
    token = await _register(client, "alice@example.com")
    for new_email in ("try1@example.com", "try2@example.com"):
        r = await client.post(
            "/api/reader/me/email/request",
            json={"new_email": new_email, "current_password": "readerpass123"},
            headers=_bearer(token),
        )
        assert r.status_code == 202
    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    assert acct.email_change_pending == "try2@example.com"  # single active flow
    # Each request mails its own link to the new address; the last one is the
    # address that now holds the single active pending change.
    assert len(smtp_sink.sent) >= 2
    assert smtp_sink.sent[-1]["To"] == "try2@example.com"


async def test_request_smtp_unconfigured_is_503(client, monkeypatch):
    token = await _register(client, "alice@example.com")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    r = await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    assert r.status_code == 503


async def test_confirm_swaps_email_and_revokes_stale_sessions(client, db_session, smtp_sink):
    token = await _register(client, "alice@example.com")
    await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new-alice@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    link = _verify_link(smtp_sink, "new-alice@example.com")
    confirm_token = link.split("token=")[1]

    r = await client.post("/api/reader/me/email/confirm", json={"token": confirm_token})
    assert r.status_code == 200
    body = r.json()
    assert body["reader"]["email"] == "new-alice@example.com"

    # The old session is revoked (token_version bumped); the fresh token works
    # and reports the new email.
    assert (await client.get("/api/reader/me", headers=_bearer(token))).status_code == 401
    fresh = await client.get("/api/reader/me", headers=_bearer(body["access_token"]))
    assert fresh.status_code == 200
    assert fresh.json()["email"] == "new-alice@example.com"

    # Login with the NEW email + same password succeeds; the old email no longer
    # authenticates anything.
    assert (
        await client.post(
            "/api/reader/login",
            json={"email": "new-alice@example.com", "password": "readerpass123"},
        )
    ).status_code == 200
    # Pending state fully cleared.
    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "new-alice@example.com"))
    ).scalar_one()
    assert acct.email_change_token is None
    assert acct.email_change_pending is None
    assert acct.email_change_requested_at is None


async def test_password_change_invalidates_pending_email_change(client, db_session, smtp_sink):
    token = await _register(client, "alice@example.com")
    await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "attacker@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    link = _verify_link(smtp_sink, "attacker@example.com")
    confirm_token = link.split("token=")[1]

    changed = await client.post(
        "/api/reader/me/password",
        json={"current_password": "readerpass123", "new_password": "newpass456"},
        headers=_bearer(token),
    )
    assert changed.status_code == 200, changed.text
    # The link issued before the password rotation must not swap the email.
    assert (await client.post("/api/reader/me/email/confirm", json={"token": confirm_token})).status_code == 400
    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    assert acct.email == "alice@example.com"
    assert acct.email_change_token is None
    assert acct.email_change_pending is None
    assert acct.email_change_requested_at is None


async def test_confirm_is_one_time_and_unknown_token_is_400(client, smtp_sink):
    token = await _register(client, "alice@example.com")
    await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new-alice@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    link = _verify_link(smtp_sink, "new-alice@example.com")
    confirm_token = link.split("token=")[1]

    assert (await client.post("/api/reader/me/email/confirm", json={"token": confirm_token})).status_code == 200
    # A second click finds no pending token -> 400 (like password-reset confirm).
    assert (await client.post("/api/reader/me/email/confirm", json={"token": confirm_token})).status_code == 400
    # Unknown / malformed tokens -> 400.
    r = await client.post("/api/reader/me/email/confirm", json={"token": "x" * 40})
    assert r.status_code == 400


async def test_confirm_expired_link_is_400_and_clears_pending(client, db_session, smtp_sink):
    token = await _register(client, "alice@example.com")
    await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new-alice@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    link = _verify_link(smtp_sink, "new-alice@example.com")
    confirm_token = link.split("token=")[1]

    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    acct.email_change_requested_at = acct.email_change_requested_at - timedelta(minutes=61)
    await db_session.commit()

    r = await client.post("/api/reader/me/email/confirm", json={"token": confirm_token})
    assert r.status_code == 400
    # The stale pending state is cleared so a re-request starts clean.
    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    assert acct.email_change_token is None
    assert acct.email_change_pending is None


async def test_confirm_409_when_target_taken_while_pending(client, db_session, smtp_sink):
    token = await _register(client, "alice@example.com")
    await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "sneaky@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    link = _verify_link(smtp_sink, "sneaky@example.com")
    confirm_token = link.split("token=")[1]

    # Someone else registers the target address while the link is pending.
    await _register(client, "sneaky@example.com")

    r = await client.post("/api/reader/me/email/confirm", json={"token": confirm_token})
    assert r.status_code == 409
    # The stale pending is cleared; the original account keeps its old email.
    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    assert acct.email == "alice@example.com"
    assert acct.email_change_token is None


async def test_request_send_refused_is_503_and_nothing_persisted(client, db_session, smtp_sink, monkeypatch):
    """A refused RFC-level send (e.g. the address provably bounces) is a 503 and
    nothing is staged — the docstring's core "nothing is persisted then" claim
    ."""
    token = await _register(client, "alice@example.com")

    def _refuse(*_args, **_kwargs) -> bool:
        return False

    monkeypatch.setattr("app.routers.reader.emailer.send_email_change_email", _refuse)
    r = await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new-alice@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    assert r.status_code == 503
    await _assert_not_persisted(db_session, "alice@example.com")
    assert not smtp_sink.sent  # no mail left the server


async def test_request_send_exception_is_503_and_nothing_persisted(client, db_session, smtp_sink, monkeypatch):
    """A raising send (SMTP connection error) is a 503 and nothing is staged."""
    token = await _register(client, "alice@example.com")

    def _boom(*_args, **_kwargs) -> bool:
        raise OSError("smtp down")

    monkeypatch.setattr("app.routers.reader.emailer.send_email_change_email", _boom)
    r = await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new-alice@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    assert r.status_code == 503
    await _assert_not_persisted(db_session, "alice@example.com")
    assert not smtp_sink.sent


async def test_deactivation_clears_pending_link_and_blocks_old_confirm(client, auth_headers, db_session, smtp_sink):
    token = await _register(client, "alice@example.com")
    await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new-alice@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    confirm_token = _verify_link(smtp_sink, "new-alice@example.com").split("token=")[1]
    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    rid = acct.id

    down = await client.post(f"/api/admin/readers/{rid}/deactivate", headers=auth_headers)
    assert down.status_code == 200, down.text
    await db_session.refresh(acct)
    assert acct.email_change_token is None
    assert acct.email_change_pending is None
    assert acct.email_change_requested_at is None

    up = await client.post(f"/api/admin/readers/{rid}/activate", headers=auth_headers)
    assert up.status_code == 200, up.text
    confirm = await client.post("/api/reader/me/email/confirm", json={"token": confirm_token})
    assert confirm.status_code == 400
    await db_session.refresh(acct)
    assert acct.email == "alice@example.com"


async def test_confirm_cas_rejects_concurrent_deactivation(client, db_session, smtp_sink):
    from sqlalchemy import update

    token = await _register(client, "alice@example.com")
    await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new-alice@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    confirm_token = _verify_link(smtp_sink, "new-alice@example.com").split("token=")[1]
    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    expected_version = acct.token_version or 0
    await db_session.execute(
        update(auth.ReaderAccount)
        .where(auth.ReaderAccount.id == acct.id)
        .values(is_active=False, token_version=expected_version + 1)
        .execution_options(synchronize_session=False)
    )
    await db_session.commit()
    assert acct.is_active is True  # stale pre-deactivation snapshot

    response = await client.post("/api/reader/me/email/confirm", json={"token": confirm_token})
    assert response.status_code == 400
    await db_session.refresh(acct)
    assert acct.email == "alice@example.com"
    assert acct.is_active is False
    assert acct.token_version == expected_version + 1


async def test_confirm_old_link_after_rerequest_is_400(client, smtp_sink):
    """Re-requesting replaces the pending token, so the FIRST link is dead — its
    confirm answers 400 (single active flow), and only the newest link redeems."""
    token = await _register(client, "alice@example.com")
    await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "try1@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    first = _verify_link(smtp_sink, "try1@example.com").split("token=")[1]
    await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "try2@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    second = _verify_link(smtp_sink, "try2@example.com").split("token=")[1]

    assert (await client.post("/api/reader/me/email/confirm", json={"token": first})).status_code == 400
    assert (await client.post("/api/reader/me/email/confirm", json={"token": second})).status_code == 200


async def test_email_change_requires_totp_when_enabled(client, smtp_sink):
    import pyotp

    token = await _register(client, "totp-email-change@example.com")
    setup = await client.post("/api/reader/me/2fa/setup", headers=_bearer(token))
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    enabled = await client.post(
        "/api/reader/me/2fa/enable",
        headers=_bearer(token),
        json={"current_password": "readerpass123", "code": pyotp.TOTP(secret).now()},
    )
    assert enabled.status_code == 200, enabled.text
    body_base = {"new_email": "totp-new@example.com", "current_password": "readerpass123"}
    blocked = await client.post(
        "/api/reader/me/email/request",
        json=body_base,
        headers=_bearer(token),
    )
    assert blocked.status_code == 401
    assert blocked.json()["error"]["message"] == "Invalid authentication code"
    allowed = await client.post(
        "/api/reader/me/email/request",
        json={**body_base, "code": pyotp.TOTP(secret).now()},
        headers=_bearer(token),
    )
    assert allowed.status_code == 202, allowed.text
    assert smtp_sink.sent


@pytest.mark.usefixtures("smtp_sink")
async def test_failing_send_does_not_clear_a_newer_pending_request(client, db_session, monkeypatch):
    from sqlalchemy import update

    from app.repositories._base import utc_now_naive
    from app.services import reader as reader_service

    token = await _register(client, "alice@example.com")
    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    reader_id = acct.id

    async def fake_to_thread(_func, *_args, **_kwargs):
        # Request B lands while request A is still waiting on SMTP.
        await db_session.execute(
            update(auth.ReaderAccount)
            .where(auth.ReaderAccount.id == reader_id)
            .values(
                email_change_token="newer-token",
                email_change_pending="newer@example.com",
                email_change_requested_at=utc_now_naive(),
            )
            .execution_options(synchronize_session=False)
        )
        await db_session.commit()
        return False

    monkeypatch.setattr(reader_service.asyncio, "to_thread", fake_to_thread)
    r = await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "first@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    assert r.status_code == 503

    db_session.expunge_all()
    acct = (await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.id == reader_id))).scalar_one()
    assert acct.email_change_token == "newer-token"
    assert acct.email_change_pending == "newer@example.com"


@pytest.mark.usefixtures("smtp_sink")
async def test_request_rejects_when_token_version_changes_after_password_check(client, db_session, monkeypatch):
    from sqlalchemy import update

    from app.services import reader as reader_service

    token = await _register(client, "alice@example.com")
    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    reader_id = acct.id
    new_version = (acct.token_version or 0) + 1

    async def fake_verify(_plain, _hashed):
        await db_session.execute(
            update(auth.ReaderAccount)
            .where(auth.ReaderAccount.id == reader_id)
            .values(token_version=new_version)
            .execution_options(synchronize_session=False)
        )
        await db_session.commit()
        return True

    monkeypatch.setattr(reader_service.auth, "verify_password_async", fake_verify)
    r = await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    assert r.status_code == 401

    db_session.expunge_all()
    acct = (await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.id == reader_id))).scalar_one()
    assert acct.token_version == new_version
    assert acct.email_change_token is None
    assert acct.email_change_pending is None


async def test_confirm_missing_requested_at_is_400_and_clears(client, db_session, smtp_sink):
    """A pending row with no request time is treated as expired: 400 + clear."""
    token = await _register(client, "alice@example.com")
    await client.post(
        "/api/reader/me/email/request",
        json={"new_email": "new-alice@example.com", "current_password": "readerpass123"},
        headers=_bearer(token),
    )
    link = _verify_link(smtp_sink, "new-alice@example.com")
    confirm_token = link.split("token=")[1]

    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    acct.email_change_requested_at = None
    await db_session.commit()

    r = await client.post("/api/reader/me/email/confirm", json={"token": confirm_token})
    assert r.status_code == 400
    acct = (
        await db_session.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email == "alice@example.com"))
    ).scalar_one()
    assert acct.email_change_token is None
    assert acct.email_change_pending is None
