"""Admin passkeys: registration, passwordless login, replay and isolation boundaries."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import timedelta

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select, update

from app import models
from app.core.config import settings
from app.repositories._base import utc_now_naive

REGISTER_OPTIONS = "/api/admin/passkeys/register/options"
REGISTER_VERIFY = "/api/admin/passkeys/register/verify"
LIST = "/api/admin/passkeys"
LOGIN_OPTIONS = "/api/admin/passkeys/login/options"
LOGIN_VERIFY = "/api/admin/passkeys/login/verify"
ME = "/api/admin/me"

RP_ID = "example.test"
ORIGIN = "https://example.test"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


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


async def _register(client, headers: dict, authenticator: VirtualAuthenticator, name: str = "Laptop") -> dict:
    options_response = await client.post(REGISTER_OPTIONS, headers=headers)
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
    options_response = await client.post(REGISTER_OPTIONS, headers=auth_headers)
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

    # The second registration advertises the first credential to exclude it.
    second_options = (await client.post(REGISTER_OPTIONS, headers=auth_headers)).json()["options"]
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
    assert stored.sign_count == 1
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
    options_response = await client.post(REGISTER_OPTIONS, headers=auth_headers)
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

    fresh = (await client.post(REGISTER_OPTIONS, headers=auth_headers)).json()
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

    deleted = await client.delete(f"{LIST}/{registered['id']}", headers=auth_headers)
    assert deleted.status_code == 204
    assert (await client.get(LIST, headers=auth_headers)).json() == []
    assert (await client.delete(f"{LIST}/{registered['id']}", headers=auth_headers)).status_code == 404
    assert (await _login_with_passkey(client, authenticator)).status_code == 401


async def test_passkeys_are_scoped_to_owner_and_deleted_with_admin(client, auth_headers, editor_headers, db_session):
    authenticator = VirtualAuthenticator()
    registered = await _register(client, auth_headers, authenticator)

    # Editor cannot see or delete another admin's passkey.
    assert (await client.get(LIST, headers=editor_headers)).json() == []
    assert (await client.delete(f"{LIST}/{registered['id']}", headers=editor_headers)).status_code == 404
    assert (await client.delete(f"{LIST}/{registered['id']}")).status_code == 401

    # Register an editor passkey, then delete that admin via the superuser API.
    editor_authenticator = VirtualAuthenticator()
    await _register(client, editor_headers, editor_authenticator, name="Editor key")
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
