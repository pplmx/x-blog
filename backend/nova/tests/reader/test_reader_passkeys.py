"""Reader passkeys as a TOTP-alternative second factor."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time

import cbor2
import pyotp
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from app import auth, models
from app.core.config import settings
from tests.support import auth_header as _auth

REGISTER_OPTIONS = "/api/reader/me/passkeys/register/options"
REGISTER_VERIFY = "/api/reader/me/passkeys/register/verify"
LIST = "/api/reader/me/passkeys"
LOGIN = "/api/reader/login"
LOGIN_2FA = "/api/reader/login/2fa"
LOGIN_PASSKEY_OPTIONS = "/api/reader/login/2fa/passkey/options"
LOGIN_PASSKEY_VERIFY = "/api/reader/login/2fa/passkey/verify"
PASSWORDLESS_OPTIONS = "/api/reader/login/passkey/options"
PASSWORDLESS_VERIFY = "/api/reader/login/passkey/verify"
STEP_UP_OPTIONS = "/api/reader/me/passkeys/step-up/options"
STEP_UP_VERIFY = "/api/reader/me/passkeys/step-up/verify"
ME = "/api/reader/me"
PASSWORD_PATH = "/api/reader/me/password"
PASSWORD = "readerpass123"
RP_ID = "example.test"
ORIGIN = "https://example.test"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


@pytest.fixture(autouse=True)
def _passkey_rp(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "webauthn_rp_id", RP_ID)
    monkeypatch.setattr(settings, "webauthn_origin", ORIGIN)


class VirtualAuthenticator:
    def __init__(self) -> None:
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(16)
        self.sign_count = 0

    @property
    def credential_id_b64(self) -> str:
        return _b64(self.credential_id)

    def _client_data(self, ceremony: str, challenge: str) -> bytes:
        return json.dumps(
            {"type": ceremony, "challenge": challenge, "origin": ORIGIN, "crossOrigin": False},
            separators=(",", ":"),
        ).encode()

    def registration_credential(self, options: dict) -> dict:
        numbers = self.private_key.public_key().public_numbers()
        cose_key = cbor2.dumps(
            {
                1: 2,
                3: -7,
                -1: 1,
                -2: numbers.x.to_bytes(32, "big"),
                -3: numbers.y.to_bytes(32, "big"),
            }
        )
        rp_hash = hashlib.sha256(options["rp"]["id"].encode()).digest()
        authenticator_data = (
            rp_hash
            + bytes([0x45])
            + (0).to_bytes(4, "big")
            + b"\x00" * 16
            + len(self.credential_id).to_bytes(2, "big")
            + self.credential_id
            + cose_key
        )
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": authenticator_data})
        client_data = self._client_data("webauthn.create", options["challenge"])
        return {
            "id": self.credential_id_b64,
            "rawId": self.credential_id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": _b64(client_data),
                "attestationObject": _b64(attestation),
                "transports": ["internal"],
            },
            "authenticatorAttachment": "platform",
            "clientExtensionResults": {},
        }

    def assertion_credential(self, options: dict, *, challenge: str | None = None) -> dict:
        self.sign_count += 1
        rp_hash = hashlib.sha256(options["rpId"].encode()).digest()
        authenticator_data = rp_hash + bytes([0x05]) + self.sign_count.to_bytes(4, "big")
        client_data = self._client_data("webauthn.get", challenge or options["challenge"])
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


async def _register_reader(client, email: str) -> tuple[str, int]:
    response = await client.post("/api/reader/register", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    body = response.json()
    return body["access_token"], body["reader"]["id"]


async def _register_passkey(
    client,
    token: str,
    authenticator: VirtualAuthenticator,
    *,
    name: str = "Phone",
    password: str = PASSWORD,
    code: str | None = None,
) -> dict:
    payload = {"current_password": password}
    if code is not None:
        payload["code"] = code
    options_response = await client.post(
        REGISTER_OPTIONS,
        headers=_auth(token),
        json=payload,
    )
    assert options_response.status_code == 200, options_response.text
    body = options_response.json()
    credential = authenticator.registration_credential(body["options"])
    response = await client.post(
        REGISTER_VERIFY,
        headers=_auth(token),
        json={"challenge_id": body["challenge_id"], "name": name, "credential": credential},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _step_up_token(client, token: str, authenticator: VirtualAuthenticator) -> str:
    options_response = await client.post(STEP_UP_OPTIONS, headers=_auth(token))
    assert options_response.status_code == 200, options_response.text
    body = options_response.json()
    credential = authenticator.assertion_credential(body["options"])
    verified = await client.post(
        STEP_UP_VERIFY,
        headers=_auth(token),
        json={"challenge_id": body["challenge_id"], "credential": credential},
    )
    assert verified.status_code == 200, verified.text
    return verified.json()["step_up_token"]


async def _password_login(client, email: str, password: str = PASSWORD) -> dict:
    response = await client.post(LOGIN, json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


async def _passkey_passwordless_login(client, authenticator: VirtualAuthenticator):
    options_response = await client.post(PASSWORDLESS_OPTIONS)
    assert options_response.status_code == 200, options_response.text
    body = options_response.json()
    credential = authenticator.assertion_credential(body["options"])
    return await client.post(
        PASSWORDLESS_VERIFY,
        json={"challenge_id": body["challenge_id"], "credential": credential},
    )


async def _passkey_second_factor(
    client,
    mfa_token: str,
    authenticator: VirtualAuthenticator,
):
    options_response = await client.post(LOGIN_PASSKEY_OPTIONS, json={"mfa_token": mfa_token})
    assert options_response.status_code == 200, options_response.text
    body = options_response.json()
    credential = authenticator.assertion_credential(body["options"])
    return await client.post(
        LOGIN_PASSKEY_VERIFY,
        json={"mfa_token": mfa_token, "challenge_id": body["challenge_id"], "credential": credential},
    )


async def test_reader_registers_lists_and_deletes_passkey_with_password_proof(client):
    token, _ = await _register_reader(client, "pk-manage@example.com")
    authenticator = VirtualAuthenticator()

    wrong_password = await client.post(
        REGISTER_OPTIONS,
        headers=_auth(token),
        json={"current_password": "wrong-password"},
    )
    assert wrong_password.status_code == 401
    assert (await client.get(LIST, headers=_auth(token))).json() == []

    registered = await _register_passkey(client, token, authenticator, name=" My phone ")
    assert registered["name"] == "My phone"
    assert registered["transports"] == ["internal"]
    assert "credential_id" not in registered
    assert [row["id"] for row in (await client.get(LIST, headers=_auth(token))).json()] == [registered["id"]]

    # The next registration excludes the already-registered credential and
    # requires a fresh passkey step-up token.
    step_up = await _step_up_token(client, token, authenticator)
    blocked_next = await client.post(REGISTER_OPTIONS, headers=_auth(token), json={"current_password": PASSWORD})
    assert blocked_next.status_code == 401
    assert blocked_next.json()["error"]["message"] == "Passkey verification required"
    next_options = await client.post(
        REGISTER_OPTIONS,
        headers=_auth(token),
        json={"current_password": PASSWORD, "step_up_token": step_up},
    )
    assert next_options.status_code == 200, next_options.text
    options = next_options.json()["options"]
    assert options["excludeCredentials"][0]["id"] == authenticator.credential_id_b64

    # A registration challenge is single-use: registering a second key burns it.
    second_authenticator = VirtualAuthenticator()
    second_registration = await client.post(
        REGISTER_VERIFY,
        headers=_auth(token),
        json={
            "challenge_id": next_options.json()["challenge_id"],
            "name": "Tablet",
            "credential": second_authenticator.registration_credential(options),
        },
    )
    assert second_registration.status_code == 201
    replay_again = await client.post(
        REGISTER_VERIFY,
        headers=_auth(token),
        json={
            "challenge_id": next_options.json()["challenge_id"],
            "name": "Replay",
            "credential": VirtualAuthenticator().registration_credential(options),
        },
    )
    assert replay_again.status_code == 400

    wrong_delete = await client.request(
        "DELETE",
        f"{LIST}/{registered['id']}",
        headers=_auth(token),
        json={"current_password": "wrong-password"},
    )
    assert wrong_delete.status_code == 401
    no_step_up_delete = await client.request(
        "DELETE",
        f"{LIST}/{registered['id']}",
        headers=_auth(token),
        json={"current_password": PASSWORD},
    )
    assert no_step_up_delete.status_code == 401
    assert no_step_up_delete.json()["error"]["message"] == "Passkey verification required"
    deleted = await client.request(
        "DELETE",
        f"{LIST}/{registered['id']}",
        headers=_auth(token),
        json={"current_password": PASSWORD, "step_up_token": step_up},
    )
    assert deleted.status_code == 204
    assert len((await client.get(LIST, headers=_auth(token))).json()) == 1


async def test_passkey_only_account_deletion_requires_step_up(client):
    token, _ = await _register_reader(client, "pk-delete-account@example.com")
    authenticator = VirtualAuthenticator()
    await _register_passkey(client, token, authenticator)

    blocked = await client.request(
        "DELETE",
        "/api/reader/me/account",
        headers=_auth(token),
        json={"password": PASSWORD},
    )
    assert blocked.status_code == 401
    assert blocked.json()["error"]["message"] == "Passkey verification required"
    assert (
        await client.post("/api/reader/login", json={"email": "pk-delete-account@example.com", "password": PASSWORD})
    ).status_code == 200

    step_up = await _step_up_token(client, token, authenticator)
    deleted = await client.request(
        "DELETE",
        "/api/reader/me/account",
        headers=_auth(token),
        json={"password": PASSWORD, "step_up_token": step_up},
    )
    assert deleted.status_code == 204, deleted.text


async def test_step_up_requires_a_registered_passkey_and_single_use_challenge(client):
    token, _ = await _register_reader(client, "pk-steup@example.com")
    no_passkey = await client.post(STEP_UP_OPTIONS, headers=_auth(token))
    assert no_passkey.status_code == 400
    authenticator = VirtualAuthenticator()
    await _register_passkey(client, token, authenticator)
    options = await client.post(STEP_UP_OPTIONS, headers=_auth(token))
    assert options.status_code == 200
    body = options.json()
    credential = authenticator.assertion_credential(body["options"])
    first = await client.post(
        STEP_UP_VERIFY,
        headers=_auth(token),
        json={"challenge_id": body["challenge_id"], "credential": credential},
    )
    assert first.status_code == 200

    replay_options = (await client.post(STEP_UP_OPTIONS, headers=_auth(token))).json()
    replay_credential = authenticator.assertion_credential(replay_options["options"])
    replay = await client.post(
        STEP_UP_VERIFY,
        headers=_auth(token),
        json={"challenge_id": body["challenge_id"], "credential": replay_credential},
    )
    assert replay.status_code == 401


async def test_passkey_only_reader_requires_second_step_and_completes_with_passkey(client):
    token, reader_id = await _register_reader(client, "pk-login@example.com")
    authenticator = VirtualAuthenticator()
    registered = await _register_passkey(client, token, authenticator)
    assert reader_id

    first_step = await _password_login(client, "pk-login@example.com")
    assert first_step["two_factor_required"] is True
    assert first_step["passkey_available"] is True
    assert first_step["totp_available"] is False
    assert first_step["access_token"] is None
    assert first_step["reader"] is None
    mfa_token = first_step["mfa_token"]

    # TOTP exchange must not accept a passkey-only reader.
    rejected_totp = await client.post(LOGIN_2FA, json={"mfa_token": mfa_token, "code": "123456"})
    assert rejected_totp.status_code == 401

    options = await client.post(LOGIN_PASSKEY_OPTIONS, json={"mfa_token": mfa_token})
    assert options.status_code == 200, options.text
    body = options.json()
    assert body["options"]["allowCredentials"][0]["id"] == authenticator.credential_id_b64
    assert body["options"]["userVerification"] == "required"

    credential = authenticator.assertion_credential(body["options"])
    completed = await client.post(
        LOGIN_PASSKEY_VERIFY,
        json={"mfa_token": mfa_token, "challenge_id": body["challenge_id"], "credential": credential},
    )
    assert completed.status_code == 200, completed.text
    result = completed.json()
    assert result["access_token"]
    assert result["two_factor_required"] is False
    assert result["reader"]["email"] == "pk-login@example.com"
    me = await client.get(ME, headers=_auth(result["access_token"]))
    assert me.status_code == 200

    # The same challenge cannot be replayed.
    replay = await client.post(
        LOGIN_PASSKEY_VERIFY,
        json={"mfa_token": mfa_token, "challenge_id": body["challenge_id"], "credential": credential},
    )
    assert replay.status_code == 401

    # A bogus mfa_token cannot start the passkey second step.
    assert (await client.post(LOGIN_PASSKEY_OPTIONS, json={"mfa_token": "not-a-jwt"})).status_code == 401
    assert registered["id"]


async def test_passkey_assertion_is_bound_to_the_reader_and_challenge(client):
    token_a, _ = await _register_reader(client, "pk-a@example.com")
    token_b, _ = await _register_reader(client, "pk-b@example.com")
    authenticator_a = VirtualAuthenticator()
    authenticator_b = VirtualAuthenticator()
    await _register_passkey(client, token_a, authenticator_a, name="A key")
    await _register_passkey(client, token_b, authenticator_b, name="B key")

    mfa_a = (await _password_login(client, "pk-a@example.com"))["mfa_token"]
    options_a = (await client.post(LOGIN_PASSKEY_OPTIONS, json={"mfa_token": mfa_a})).json()

    # Reader B's credential id cannot satisfy reader A's challenge.
    mismatched = await client.post(
        LOGIN_PASSKEY_VERIFY,
        json={
            "mfa_token": mfa_a,
            "challenge_id": options_a["challenge_id"],
            "credential": authenticator_b.assertion_credential(options_a["options"]),
        },
    )
    assert mismatched.status_code == 401

    # Bad signature is indistinguishable from a bad challenge.
    fresh = (await client.post(LOGIN_PASSKEY_OPTIONS, json={"mfa_token": mfa_a})).json()
    bad_credential = authenticator_a.assertion_credential(fresh["options"])
    bad_credential["response"]["signature"] = _b64(b"broken")
    rejected = await client.post(
        LOGIN_PASSKEY_VERIFY,
        json={
            "mfa_token": mfa_a,
            "challenge_id": fresh["challenge_id"],
            "credential": bad_credential,
        },
    )
    assert rejected.status_code == 401
    assert rejected.json()["error"]["message"] == "Invalid or expired login attempt"

    # A password change bumps token_version and invalidates a pending mfa_token.
    token_b_login = await _register_reader(client, "pk-passchange@example.com")
    passkey_b = VirtualAuthenticator()
    await _register_passkey(client, token_b_login[0], passkey_b, name="Key")
    mfa_before = (await _password_login(client, "pk-passchange@example.com"))["mfa_token"]
    blocked_change = await client.post(
        PASSWORD_PATH,
        headers=_auth(token_b_login[0]),
        json={"current_password": PASSWORD, "new_password": "newpass456"},
    )
    assert blocked_change.status_code == 401
    assert blocked_change.json()["error"]["message"] == "Passkey verification required"
    # Any other token kind is not a valid step-up proof.
    wrong_audience = await client.post(
        PASSWORD_PATH,
        headers=_auth(token_b_login[0]),
        json={
            "current_password": PASSWORD,
            "new_password": "newpass456",
            "step_up_token": token_b_login[0],
        },
    )
    assert wrong_audience.status_code == 401
    step_up_b = await _step_up_token(client, token_b_login[0], passkey_b)
    changed = await client.post(
        PASSWORD_PATH,
        headers=_auth(token_b_login[0]),
        json={"current_password": PASSWORD, "new_password": "newpass456", "step_up_token": step_up_b},
    )
    assert changed.status_code == 200
    assert (await client.post(LOGIN_PASSKEY_OPTIONS, json={"mfa_token": mfa_before})).status_code == 401


async def test_totp_and_passkey_can_coexist_and_disabling_totp_keeps_passkey_gate(client):
    token, _ = await _register_reader(client, "pk-coexist@example.com")
    setup = await client.post("/api/reader/me/2fa/setup", headers=_auth(token))
    secret = setup.json()["secret"]
    enabled = await client.post(
        "/api/reader/me/2fa/enable",
        headers=_auth(token),
        json={"current_password": PASSWORD, "code": pyotp.TOTP(secret).now()},
    )
    assert enabled.status_code == 200
    recovery_codes = enabled.json()["recovery_codes"]
    authenticator = VirtualAuthenticator()
    # TOTP-enabled readers must include the second factor in passkey step-up.
    without_code = await client.post(
        REGISTER_OPTIONS,
        headers=_auth(token),
        json={"current_password": PASSWORD},
    )
    assert without_code.status_code == 401
    await _register_passkey(client, token, authenticator, code=pyotp.TOTP(secret).now())

    first_step = await _password_login(client, "pk-coexist@example.com")
    assert first_step["two_factor_required"] is True
    assert first_step["totp_available"] is True
    assert first_step["passkey_available"] is True
    # TOTP code still works.
    next_step_code = pyotp.TOTP(secret).at((int(time.time() // 30) + 1) * 30)
    totp_login = await client.post(
        LOGIN_2FA,
        json={"mfa_token": first_step["mfa_token"], "code": next_step_code},
    )
    assert totp_login.status_code == 200
    assert totp_login.json()["access_token"]
    # Passkey also works for the same challenge token.
    passkey_login = await _passkey_second_factor(client, first_step["mfa_token"], authenticator)
    assert passkey_login.status_code == 200
    assert passkey_login.json()["access_token"]

    disabled = await client.post(
        "/api/reader/me/2fa/disable",
        headers=_auth(token),
        json={"current_password": PASSWORD, "code": recovery_codes[0]},
    )
    assert disabled.status_code == 200
    after = await _password_login(client, "pk-coexist@example.com")
    assert after["two_factor_required"] is True
    assert after["totp_available"] is False
    assert after["passkey_available"] is True
    assert after["access_token"] is None
    assert (await _passkey_second_factor(client, after["mfa_token"], authenticator)).status_code == 200
    passwordless = await _passkey_passwordless_login(client, authenticator)
    assert passwordless.status_code == 200, passwordless.text
    assert passwordless.json()["access_token"]


async def test_deleting_last_passkey_restores_single_step_login_and_account_delete_cleans_up(client, db_session):
    token, reader_id = await _register_reader(client, "pk-cleanup@example.com")
    authenticator = VirtualAuthenticator()
    registered = await _register_passkey(client, token, authenticator)
    step_up = await _step_up_token(client, token, authenticator)
    deleted = await client.request(
        "DELETE",
        f"{LIST}/{registered['id']}",
        headers=_auth(token),
        json={"current_password": PASSWORD, "step_up_token": step_up},
    )
    assert deleted.status_code == 204
    after_delete = await _password_login(client, "pk-cleanup@example.com")
    assert after_delete["two_factor_required"] is False
    assert after_delete["access_token"]

    # Re-add one, delete the whole account, and verify rows are purged.
    temp_authenticator = VirtualAuthenticator()
    await _register_passkey(client, token, temp_authenticator, name="Temp key")
    step_up = await _step_up_token(client, token, temp_authenticator)
    removed = await client.request(
        "DELETE",
        "/api/reader/me/account",
        headers=_auth(token),
        json={"password": PASSWORD, "step_up_token": step_up},
    )
    assert removed.status_code == 204
    assert (
        await db_session.execute(
            select(models.ReaderPasskeyCredential).where(models.ReaderPasskeyCredential.reader_id == reader_id)
        )
    ).scalars().all() == []
    assert (
        await db_session.execute(
            select(models.ReaderPasskeyChallenge).where(models.ReaderPasskeyChallenge.reader_id == reader_id)
        )
    ).scalars().all() == []


async def test_reader_passwordless_passkey_login_without_email_or_password(client):
    token, _ = await _register_reader(client, "pk-passwordless@example.com")
    authenticator = VirtualAuthenticator()
    await _register_passkey(client, token, authenticator, name="Laptop")

    options_response = await client.post(PASSWORDLESS_OPTIONS)
    assert options_response.status_code == 200, options_response.text
    body = options_response.json()
    assert body["options"]["userVerification"] == "required"
    assert body["options"]["rpId"] == RP_ID
    assert not body["options"].get("allowCredentials")

    credential = authenticator.assertion_credential(body["options"])
    login = await client.post(
        PASSWORDLESS_VERIFY,
        json={"challenge_id": body["challenge_id"], "credential": credential},
    )
    assert login.status_code == 200, login.text
    result = login.json()
    assert result["two_factor_required"] is False
    assert result["reader"]["email"] == "pk-passwordless@example.com"
    assert result["access_token"]
    me = await client.get(ME, headers=_auth(result["access_token"]))
    assert me.status_code == 200
    listed = (await client.get(LIST, headers=_auth(result["access_token"]))).json()
    assert listed[0]["last_used_at"] is not None

    replay = await client.post(
        PASSWORDLESS_VERIFY,
        json={"challenge_id": body["challenge_id"], "credential": credential},
    )
    assert replay.status_code == 401
    assert replay.json()["error"]["message"] == "Invalid or expired passkey login"

    unknown = VirtualAuthenticator()
    unknown_options = (await client.post(PASSWORDLESS_OPTIONS)).json()
    unknown_login = await client.post(
        PASSWORDLESS_VERIFY,
        json={
            "challenge_id": unknown_options["challenge_id"],
            "credential": unknown.assertion_credential(unknown_options["options"]),
        },
    )
    assert unknown_login.status_code == 401

    fresh = (await client.post(PASSWORDLESS_OPTIONS)).json()
    bad_credential = authenticator.assertion_credential(fresh["options"])
    bad_credential["response"]["signature"] = _b64(b"broken")
    bad_signature = await client.post(
        PASSWORDLESS_VERIFY,
        json={"challenge_id": fresh["challenge_id"], "credential": bad_credential},
    )
    assert bad_signature.status_code == 401
    assert bad_signature.json()["error"]["message"] == "Invalid or expired passkey login"

    # A credential always resolves to its owning reader, never another account.
    token_b, _ = await _register_reader(client, "pk-passwordless-b@example.com")
    authenticator_b = VirtualAuthenticator()
    await _register_passkey(client, token_b, authenticator_b, name="B key")
    login_b = await _passkey_passwordless_login(client, authenticator_b)
    assert login_b.status_code == 200, login_b.text
    assert login_b.json()["reader"]["email"] == "pk-passwordless-b@example.com"


async def test_reader_passwordless_passkey_challenge_is_purpose_isolated(client):
    token, _ = await _register_reader(client, "pk-purpose@example.com")
    authenticator = VirtualAuthenticator()
    await _register_passkey(client, token, authenticator)
    mfa_token = (await _password_login(client, "pk-purpose@example.com"))["mfa_token"]

    passwordless = (await client.post(PASSWORDLESS_OPTIONS)).json()
    cross_use = await client.post(
        LOGIN_PASSKEY_VERIFY,
        json={
            "mfa_token": mfa_token,
            "challenge_id": passwordless["challenge_id"],
            "credential": authenticator.assertion_credential(passwordless["options"]),
        },
    )
    assert cross_use.status_code == 401
    # The second-factor attempt did not consume the passwordless challenge.
    login = await client.post(
        PASSWORDLESS_VERIFY,
        json={
            "challenge_id": passwordless["challenge_id"],
            "credential": authenticator.assertion_credential(passwordless["options"]),
        },
    )
    assert login.status_code == 200, login.text


async def test_reader_passwordless_passkey_login_rejects_deactivated_account(client, db_session):
    token, reader_id = await _register_reader(client, "pk-inactive@example.com")
    authenticator = VirtualAuthenticator()
    await _register_passkey(client, token, authenticator)
    reader = await db_session.get(auth.ReaderAccount, reader_id)
    assert reader is not None
    reader.is_active = False
    await db_session.commit()

    login = await _passkey_passwordless_login(client, authenticator)
    assert login.status_code == 403
    assert login.json()["error"]["message"] == "Account deactivated"
    assert "access_token" not in login.json()
