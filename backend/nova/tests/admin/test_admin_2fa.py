"""Admin TOTP 2FA: enrollment, challenge login, and revocation boundaries."""

import pyotp

from app import auth
from tests.support import auth_header as _auth

LOGIN = "/api/admin/login"
LOGIN_2FA = "/api/admin/login/2fa"
ME = "/api/admin/me"
SETUP = "/api/admin/me/2fa/setup"
ENABLE = "/api/admin/me/2fa/enable"
DISABLE = "/api/admin/me/2fa/disable"


async def _login(client) -> dict:
    response = await client.post(LOGIN, data={"username": "testadmin", "password": "testpass123"})
    assert response.status_code == 200, response.text
    return response.json()


async def _enable(client, auth_headers, secret: str) -> None:
    response = await client.post(
        ENABLE,
        headers=auth_headers,
        json={"current_password": "testpass123", "code": pyotp.TOTP(secret).now()},
    )
    response.raise_for_status()


async def test_setup_returns_fresh_secret_without_enabling(client, auth_headers):
    response = await client.post(SETUP, headers=auth_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["secret"]
    assert body["otpauth_uri"].startswith("otpauth://totp/")
    me = await client.get(ME, headers=auth_headers)
    assert me.json()["two_factor_enabled"] is False


async def test_enable_requires_password_and_valid_code(client, auth_headers):
    setup = (await client.post(SETUP, headers=auth_headers)).json()
    bad = await client.post(
        ENABLE,
        headers=auth_headers,
        json={"current_password": "wrong", "code": pyotp.TOTP(setup["secret"]).now()},
    )
    assert bad.status_code == 400
    good = await client.post(
        ENABLE,
        headers=auth_headers,
        json={"current_password": "testpass123", "code": pyotp.TOTP(setup["secret"]).now()},
    )
    assert good.status_code == 200, good.text
    assert good.json()["user"]["two_factor_enabled"] is True
    assert len(good.json()["recovery_codes"]) == 10


async def test_enabled_login_returns_challenge_not_access_token(client, auth_headers):
    setup = (await client.post(SETUP, headers=auth_headers)).json()
    await _enable(client, auth_headers, setup["secret"])

    body = await _login(client)
    assert body["two_factor_required"] is True
    assert body["access_token"] is None
    assert body["mfa_token"]

    challenge_me = await client.get(ME, headers=_auth(body["mfa_token"]))
    assert challenge_me.status_code == 401

    wrong = await client.post(LOGIN_2FA, json={"mfa_token": body["mfa_token"], "code": "000000"})
    assert wrong.status_code == 401
    good = await client.post(
        LOGIN_2FA,
        json={"mfa_token": body["mfa_token"], "code": pyotp.TOTP(setup["secret"]).now()},
    )
    assert good.status_code == 200, good.text
    assert good.json()["access_token"]
    assert (await client.get(ME, headers=_auth(good.json()["access_token"]))).status_code == 200


async def test_recovery_code_logs_in_once_and_regenerates(client, auth_headers):
    setup = (await client.post(SETUP, headers=auth_headers)).json()
    enable = await client.post(
        ENABLE,
        headers=auth_headers,
        json={"current_password": "testpass123", "code": pyotp.TOTP(setup["secret"]).now()},
    )
    assert enable.status_code == 200, enable.text
    recovery_code = enable.json()["recovery_codes"][0]

    challenge = (await _login(client))["mfa_token"]
    first = await client.post(
        LOGIN_2FA,
        json={"mfa_token": challenge, "code": recovery_code},
    )
    assert first.status_code == 200, first.text
    assert first.json()["access_token"]

    challenge = (await _login(client))["mfa_token"]
    replay = await client.post(
        LOGIN_2FA,
        json={"mfa_token": challenge, "code": recovery_code},
    )
    assert replay.status_code == 401

    regenerated = await client.post(
        "/api/admin/me/2fa/recovery-codes",
        headers=auth_headers,
        json={"current_password": "testpass123", "code": pyotp.TOTP(setup["secret"]).now()},
    )
    assert regenerated.status_code == 200, regenerated.text
    assert len(regenerated.json()["recovery_codes"]) == 10
    challenge = (await _login(client))["mfa_token"]
    new_code = await client.post(
        LOGIN_2FA,
        json={"mfa_token": challenge, "code": regenerated.json()["recovery_codes"][0]},
    )
    assert new_code.status_code == 200, new_code.text


async def test_regenerate_and_disable_accept_recovery_codes(client, auth_headers):
    setup = (await client.post(SETUP, headers=auth_headers)).json()
    enable = await client.post(
        ENABLE,
        headers=auth_headers,
        json={"current_password": "testpass123", "code": pyotp.TOTP(setup["secret"]).now()},
    )
    assert enable.status_code == 200, enable.text
    code = enable.json()["recovery_codes"][0]
    regenerated = await client.post(
        "/api/admin/me/2fa/recovery-codes",
        headers=auth_headers,
        json={"current_password": "testpass123", "code": code},
    )
    assert regenerated.status_code == 200, regenerated.text
    new_codes = regenerated.json()["recovery_codes"]
    assert len(new_codes) == 10
    disabled = await client.post(
        DISABLE,
        headers=auth_headers,
        json={"current_password": "testpass123", "code": new_codes[0]},
    )
    assert disabled.status_code == 200, disabled.text
    assert (await client.get(ME, headers=auth_headers)).json()["two_factor_enabled"] is False


async def test_disable_requires_both_password_and_code(client, auth_headers):
    setup = (await client.post(SETUP, headers=auth_headers)).json()
    await _enable(client, auth_headers, setup["secret"])

    bad = await client.post(
        DISABLE,
        headers=auth_headers,
        json={"current_password": "testpass123", "code": "000000"},
    )
    assert bad.status_code == 400
    good = await client.post(
        DISABLE,
        headers=auth_headers,
        json={"current_password": "testpass123", "code": pyotp.TOTP(setup["secret"]).now()},
    )
    assert good.status_code == 200, good.text
    assert good.json()["two_factor_enabled"] is False
    assert (await client.get(ME, headers=auth_headers)).json()["two_factor_enabled"] is False


async def test_admin_challenge_token_is_not_an_admin_credential(client, auth_headers):
    setup = (await client.post(SETUP, headers=auth_headers)).json()
    await _enable(client, auth_headers, setup["secret"])
    challenge = (await _login(client))["mfa_token"]
    assert (await client.get("/api/admin/posts", headers=_auth(challenge))).status_code == 401
    payload = auth._decode_payload(challenge, audience=auth.ADMIN_2FA_AUDIENCE)
    assert payload is not None and payload["aud"] == auth.ADMIN_2FA_AUDIENCE
