"""Admin passkeys: registration, passwordless login, replay and isolation boundaries."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import timedelta

import cbor2
import pyotp
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select, update

from app import models
from app.core.config import settings
from app.repositories._base import utc_now_naive
from tests.support import auth_header as _auth

REGISTER_OPTIONS = "/api/admin/passkeys/register/options"
REGISTER_VERIFY = "/api/admin/passkeys/register/verify"
STEP_UP_OPTIONS = "/api/admin/passkeys/step-up/options"
STEP_UP_VERIFY = "/api/admin/passkeys/step-up/verify"
LIST = "/api/admin/passkeys"
LOGIN_OPTIONS = "/api/admin/passkeys/login/options"
LOGIN_VERIFY = "/api/admin/passkeys/login/verify"
ME = "/api/admin/me"

RP_ID = "example.test"
ORIGIN = "https://example.test"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


@pytest.fixture(autouse=True)
def _passkey_rp(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "webauthn_rp_id", RP_ID)
    monkeypatch.setattr(settings, "webauthn_origin", ORIGIN)


class VirtualAuthenticator:
    """Minimal platform authenticator producing webauthn-rs-verifiable responses."""

    def __init__(self, *, origin: str = ORIGIN) -> None:
        self.origin = origin
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(16)
        self.sign_count = 0

    @property
    def credential_id_b64(self) -> str:
        return _b64(self.credential_id)

    def _client_data(self, ceremony: str, challenge: str) -> bytes:
        return json.dumps(
            {"type": ceremony, "challenge": challenge, "origin": self.origin, "crossOrigin": False},
            separators=(",", ":"),
        ).encode()

    def registration_credential(self, options: dict) -> dict:
        public_numbers = self.private_key.public_key().public_numbers()
        x = public_numbers.x.to_bytes(32, "big")
        y = public_numbers.y.to_bytes(32, "big")
        cose_key = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: x, -3: y})
        rp_hash = hashlib.sha256(options["rp"]["id"].encode()).digest()
        # UP (0x01) + UV (0x04) + AT (0x40), sign count 0.
        authenticator_data = (
            rp_hash
            + bytes([0x45])
            + (0).to_bytes(4, "big")
            + b"\x00" * 16
            + len(self.credential_id).to_bytes(2, "big")
            + self.credential_id
            + cose_key
        )
        attestation_object = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": authenticator_data})
        client_data = self._client_data("webauthn.create", options["challenge"])
        return {
            "id": self.credential_id_b64,
            "rawId": self.credential_id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64(client_data),
                "attestationObject": _b64(attestation_object),
                "transports": ["internal"],
            },
            "authenticatorAttachment": "platform",
            "clientExtensionResults": {},
        }

    def assertion_credential(self, options: dict) -> dict:
        self.sign_count += 1
        rp_hash = hashlib.sha256(options["rpId"].encode()).digest()
        authenticator_data = rp_hash + bytes([0x05]) + self.sign_count.to_bytes(4, "big")
        client_data = self._client_data("webauthn.get", options["challenge"])
        signature = self.private_key.sign(
            authenticator_data + hashlib.sha256(client_data).digest(),
            ec.ECDSA(hashes.SHA256()),
        )
        return {
            "id": self.credential_id_b64,
            "rawId": self.credential_id_b64,
            "type": "public-key",
            "response": {
                "authenticatorData": _b64(authenticator_data),
                "clientDataJSON": _b64(client_data),
                "signature": _b64(signature),
            },
            "authenticatorAttachment": "platform",
            "clientExtensionResults": {},
        }


async def _admin_step_up(client, headers: dict, authenticator: VirtualAuthenticator) -> str:
    options_response = await client.post(STEP_UP_OPTIONS, headers=headers)
    assert options_response.status_code == 200, options_response.text
    body = options_response.json()
    credential = authenticator.assertion_credential(body["options"])
    verified = await client.post(
        STEP_UP_VERIFY,
        headers=headers,
        json={"challenge_id": body["challenge_id"], "credential": credential},
    )
    assert verified.status_code == 200, verified.text
    return verified.json()["step_up_token"]


async def _register(
    client,
    headers: dict,
    authenticator: VirtualAuthenticator,
    name: str = "Laptop",
    *,
    current_password: str = "testpass123",
    code: str | None = None,
    step_up_token: str | None = None,
) -> dict:
    payload: dict = {"current_password": current_password}
    if code is not None:
        payload["code"] = code
    if step_up_token is not None:
        payload["step_up_token"] = step_up_token
    options_response = await client.post(REGISTER_OPTIONS, headers=headers, json=payload)
    assert options_response.status_code == 200, options_response.text
    body = options_response.json()
    credential = authenticator.registration_credential(body["options"])
    response = await client.post(
        REGISTER_VERIFY,
        headers=headers,
        json={"challenge_id": body["challenge_id"], "name": name, "credential": credential},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _delete_passkey(
    client,
    headers: dict | None,
    passkey_id: int,
    *,
    current_password: str = "testpass123",
    code: str | None = None,
    step_up_token: str | None = None,
):
    payload: dict = {"current_password": current_password}
    if code is not None:
        payload["code"] = code
    if step_up_token is not None:
        payload["step_up_token"] = step_up_token
    return await client.request("DELETE", f"{LIST}/{passkey_id}", headers=headers, json=payload)


async def _login_with_passkey(client, authenticator: VirtualAuthenticator):
    options_response = await client.post(LOGIN_OPTIONS)
    assert options_response.status_code == 200, options_response.text
    body = options_response.json()
    credential = authenticator.assertion_credential(body["options"])
    return await client.post(
        LOGIN_VERIFY,
        json={"challenge_id": body["challenge_id"], "credential": credential},
    )


async def test_register_options_and_passwordless_login(client, auth_headers, db_session):
    authenticator = VirtualAuthenticator()
    options_response = await client.post(
        REGISTER_OPTIONS, headers=auth_headers, json={"current_password": "testpass123"}
    )
    assert options_response.status_code == 200, options_response.text
    options_body = options_response.json()
    assert options_body["options"]["rp"]["id"] == RP_ID
    selection = options_body["options"]["authenticatorSelection"]
    assert selection["residentKey"] == "required"
    assert selection["userVerification"] == "required"

    credential = authenticator.registration_credential(options_body["options"])
    registered = await client.post(
        REGISTER_VERIFY,
        headers=auth_headers,
        json={"challenge_id": options_body["challenge_id"], "name": " My laptop ", "credential": credential},
    )
    assert registered.status_code == 201, registered.text
    row = registered.json()
    assert row["name"] == "My laptop"
    assert row["transports"] == ["internal"]
    assert "credential_id" not in row
    assert "public_key" not in row

    listed = await client.get(LIST, headers=auth_headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [row["id"]]

    # A passkey-only admin cannot enroll a second passkey with password alone.
    blocked_second = await client.post(REGISTER_OPTIONS, headers=auth_headers, json={"current_password": "testpass123"})
    assert blocked_second.status_code == 401
    assert blocked_second.json()["error"]["message"] == "Passkey verification required"
    step_up = await _admin_step_up(client, auth_headers, authenticator)
    # The second registration advertises the first credential to exclude it.
    second_options = (
        await client.post(
            REGISTER_OPTIONS,
            headers=auth_headers,
            json={"current_password": "testpass123", "step_up_token": step_up},
        )
    ).json()["options"]
    assert second_options["excludeCredentials"][0]["id"] == authenticator.credential_id_b64

    login = await _login_with_passkey(client, authenticator)
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    me = await client.get(ME, headers=_auth(token))
    assert me.status_code == 200
    stored = (
        await db_session.execute(
            select(models.AdminPasskeyCredential).where(models.AdminPasskeyCredential.id == row["id"])
        )
    ).scalar_one()
    assert stored.sign_count == 2
    assert stored.last_used_at is not None

    audit = (
        (await db_session.execute(select(models.AuditLog).where(models.AuditLog.action == "admin_passkey.register")))
        .scalars()
        .all()
    )
    assert len(audit) == 1
    assert audit[0].target_summary == f"passkey My laptop (#{row['id']})"


async def test_registration_challenge_is_single_use_and_origin_checked(client, auth_headers, db_session):
    authenticator = VirtualAuthenticator(origin="https://evil.example")
    options_response = await client.post(
        REGISTER_OPTIONS, headers=auth_headers, json={"current_password": "testpass123"}
    )
    body = options_response.json()
    bad_credential = authenticator.registration_credential(body["options"])
    rejected = await client.post(
        REGISTER_VERIFY,
        headers=auth_headers,
        json={"challenge_id": body["challenge_id"], "name": "Bad", "credential": bad_credential},
    )
    assert rejected.status_code == 400

    # Reusing the burned challenge fails even with a correct credential.
    good_authenticator = VirtualAuthenticator()
    good_credential = good_authenticator.registration_credential(body["options"])
    replay = await client.post(
        REGISTER_VERIFY,
        headers=auth_headers,
        json={"challenge_id": body["challenge_id"], "name": "Replay", "credential": good_credential},
    )
    assert replay.status_code == 400

    fresh = (await client.post(REGISTER_OPTIONS, headers=auth_headers, json={"current_password": "testpass123"})).json()
    await db_session.execute(
        update(models.AdminPasskeyChallenge)
        .where(models.AdminPasskeyChallenge.id == fresh["challenge_id"])
        .values(expires_at=utc_now_naive() - timedelta(seconds=1))
    )
    await db_session.commit()
    expired_credential = good_authenticator.registration_credential(fresh["options"])
    expired = await client.post(
        REGISTER_VERIFY,
        headers=auth_headers,
        json={"challenge_id": fresh["challenge_id"], "name": "Expired", "credential": expired_credential},
    )
    assert expired.status_code == 400


async def test_password_login_requires_registered_passkey_as_second_factor(client, auth_headers):
    authenticator = VirtualAuthenticator()
    await _register(client, auth_headers, authenticator)

    password_login = await client.post(
        "/api/admin/login",
        data={"username": "testadmin", "password": "testpass123"},
    )
    assert password_login.status_code == 200, password_login.text
    body = password_login.json()
    assert body.get("access_token") is None
    assert body["two_factor_required"] is True
    assert body["totp_available"] is False
    assert body["passkey_available"] is True
    mfa_token = body["mfa_token"]

    options_response = await client.post(
        "/api/admin/passkeys/login/2fa/options",
        json={"mfa_token": mfa_token},
    )
    assert options_response.status_code == 200, options_response.text
    options_body = options_response.json()
    credential = authenticator.assertion_credential(options_body["options"])
    verified = await client.post(
        "/api/admin/passkeys/login/2fa/verify",
        json={
            "mfa_token": mfa_token,
            "challenge_id": options_body["challenge_id"],
            "credential": credential,
        },
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["access_token"]


async def test_login_rejects_bad_assertions_replay_and_deleted_credentials(client, auth_headers):
    authenticator = VirtualAuthenticator()
    registered = await _register(client, auth_headers, authenticator)

    options = (await client.post(LOGIN_OPTIONS)).json()
    bad_credential = authenticator.assertion_credential(options["options"])
    bad_credential["response"]["signature"] = _b64(b"not-a-signature")
    rejected = await client.post(
        LOGIN_VERIFY,
        json={"challenge_id": options["challenge_id"], "credential": bad_credential},
    )
    assert rejected.status_code == 401

    # Challenge consumed by the failed attempt; replaying it is rejected.
    replay = await client.post(
        LOGIN_VERIFY,
        json={"challenge_id": options["challenge_id"], "credential": bad_credential},
    )
    assert replay.status_code == 401

    # An unrelated/unknown credential id cannot authenticate.
    unknown = VirtualAuthenticator()
    unknown_options = (await client.post(LOGIN_OPTIONS)).json()
    unknown_login = await client.post(
        LOGIN_VERIFY,
        json={
            "challenge_id": unknown_options["challenge_id"],
            "credential": unknown.assertion_credential(unknown_options["options"]),
        },
    )
    assert unknown_login.status_code == 401

    no_step_up_delete = await _delete_passkey(client, auth_headers, registered["id"])
    assert no_step_up_delete.status_code == 401
    step_up = await _admin_step_up(client, auth_headers, authenticator)
    deleted = await _delete_passkey(client, auth_headers, registered["id"], step_up_token=step_up)
    assert deleted.status_code == 204
    assert (await client.get(LIST, headers=auth_headers)).json() == []
    assert (await _delete_passkey(client, auth_headers, registered["id"])).status_code == 404
    assert (await _login_with_passkey(client, authenticator)).status_code == 401


async def test_passkeys_are_scoped_to_owner_and_deleted_with_admin(client, auth_headers, editor_headers, db_session):
    authenticator = VirtualAuthenticator()
    registered = await _register(client, auth_headers, authenticator)

    # Editor cannot see or delete another admin's passkey.
    assert (await client.get(LIST, headers=editor_headers)).json() == []
    assert (
        await _delete_passkey(client, editor_headers, registered["id"], current_password="editorpass123")
    ).status_code == 404
    assert (await _delete_passkey(client, None, registered["id"], current_password="testpass123")).status_code == 401

    # Register an editor passkey, then delete that admin via the superuser API.
    editor_authenticator = VirtualAuthenticator()
    await _register(
        client,
        editor_headers,
        editor_authenticator,
        name="Editor key",
        current_password="editorpass123",
    )
    me = await client.get(ME, headers=editor_headers)
    editor_id = me.json()["id"]
    removal = await client.delete(f"/api/admin/users/{editor_id}", headers=auth_headers)
    assert removal.status_code == 204, removal.text
    leftovers = (
        (
            await db_session.execute(
                select(models.AdminPasskeyCredential).where(models.AdminPasskeyCredential.user_id == editor_id)
            )
        )
        .scalars()
        .all()
    )
    assert leftovers == []
    assert (await _login_with_passkey(client, editor_authenticator)).status_code == 401


async def test_registration_and_deletion_require_password_step_up(client, auth_headers):
    authenticator = VirtualAuthenticator()

    # Missing or wrong current password never yields a registration challenge.
    assert (await client.post(REGISTER_OPTIONS, headers=auth_headers)).status_code == 422
    wrong = await client.post(REGISTER_OPTIONS, headers=auth_headers, json={"current_password": "wrong-password"})
    assert wrong.status_code == 401

    options = (
        await client.post(REGISTER_OPTIONS, headers=auth_headers, json={"current_password": "testpass123"})
    ).json()
    credential = authenticator.registration_credential(options["options"])
    registered = await client.post(
        REGISTER_VERIFY,
        headers=auth_headers,
        json={"challenge_id": options["challenge_id"], "name": "Step-up key", "credential": credential},
    )
    assert registered.status_code == 201, registered.text
    passkey_id = registered.json()["id"]

    wrong_delete = await _delete_passkey(client, auth_headers, passkey_id, current_password="wrong-password")
    assert wrong_delete.status_code == 401
    assert [item["id"] for item in (await client.get(LIST, headers=auth_headers)).json()] == [passkey_id]

    step_up = await _admin_step_up(client, auth_headers, authenticator)
    deleted = await _delete_passkey(client, auth_headers, passkey_id, step_up_token=step_up)
    assert deleted.status_code == 204


async def test_two_factor_enabled_admin_requires_live_code_for_passkey_step_up(client, auth_headers):
    setup = (await client.post("/api/admin/me/2fa/setup", headers=auth_headers)).json()
    enabled = await client.post(
        "/api/admin/me/2fa/enable",
        headers=auth_headers,
        json={"current_password": "testpass123", "code": pyotp.TOTP(setup["secret"]).now()},
    )
    assert enabled.status_code == 200, enabled.text
    recovery_codes = enabled.json()["recovery_codes"]

    missing_code = await client.post(REGISTER_OPTIONS, headers=auth_headers, json={"current_password": "testpass123"})
    assert missing_code.status_code == 401
    wrong_code = await client.post(
        REGISTER_OPTIONS,
        headers=auth_headers,
        json={"current_password": "testpass123", "code": "000000"},
    )
    assert wrong_code.status_code == 401

    authenticator = VirtualAuthenticator()
    options = (
        await client.post(
            REGISTER_OPTIONS,
            headers=auth_headers,
            json={"current_password": "testpass123", "code": pyotp.TOTP(setup["secret"]).now()},
        )
    ).json()
    registered = await client.post(
        REGISTER_VERIFY,
        headers=auth_headers,
        json={
            "challenge_id": options["challenge_id"],
            "name": "2FA admin key",
            "credential": authenticator.registration_credential(options["options"]),
        },
    )
    assert registered.status_code == 201, registered.text

    no_code_delete = await _delete_passkey(client, auth_headers, registered.json()["id"])
    assert no_code_delete.status_code == 401
    deleted = await _delete_passkey(
        client,
        auth_headers,
        registered.json()["id"],
        code=recovery_codes[0],
    )
    assert deleted.status_code == 204


async def test_password_change_revokes_admin_passkeys_and_pending_challenges(client, auth_headers, db_session):
    authenticator = VirtualAuthenticator()
    registered = await _register(client, auth_headers, authenticator)
    # Leave a pending enrollment challenge to prove password rotation clears it.
    step_up = await _admin_step_up(client, auth_headers, authenticator)
    pending = await client.post(
        REGISTER_OPTIONS,
        headers=auth_headers,
        json={"current_password": "testpass123", "step_up_token": step_up},
    )
    assert pending.status_code == 200

    blocked_change = await client.post(
        "/api/admin/password",
        headers=auth_headers,
        json={"current_password": "testpass123", "new_password": "newpass456"},
    )
    assert blocked_change.status_code == 400
    assert "Passkey verification required" in blocked_change.text
    changed = await client.post(
        "/api/admin/password",
        headers=auth_headers,
        json={
            "current_password": "testpass123",
            "new_password": "newpass456",
            "step_up_token": step_up,
        },
    )
    assert changed.status_code == 200, changed.text

    credentials = (await db_session.execute(select(models.AdminPasskeyCredential))).scalars().all()
    challenges = (await db_session.execute(select(models.AdminPasskeyChallenge))).scalars().all()
    assert credentials == []
    assert challenges == []
    assert registered["id"] is not None
    assert (await _login_with_passkey(client, authenticator)).status_code == 401
