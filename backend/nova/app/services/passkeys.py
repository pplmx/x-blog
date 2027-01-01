"""WebAuthn passkeys for admins and readers.

Challenges are opaque single-use database rows (not signed JWTs) so every
ceremony is bound to one server-side challenge and cannot be replayed across
workers. Admin and reader credentials use discoverable resident keys, enabling
passwordless login; readers can additionally use a passkey as a second-factor
assertion bound to a specific reader after the password step issues an
mfa_token.
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any, cast
from urllib.parse import urlparse

from sqlalchemy import delete, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import options_to_json_dict
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app import auth, models
from app.core.config import is_development, settings
from app.core.encoding import b64url_decode, b64url_encode
from app.repositories._base import utc_now_naive

PASSKEY_CHALLENGE_TTL = timedelta(minutes=5)
PASSKEY_TIMEOUT_MS = 60_000
_MAX_NAME_LENGTH = 100
_VALID_TRANSPORTS = {transport.value for transport in AuthenticatorTransport}
_GENERIC_LOGIN_ERROR = "Invalid or expired passkey login"
_GENERIC_SECOND_FACTOR_ERROR = "Invalid or expired login attempt"


class PasskeyError(Exception):
    """A passkey ceremony failed; ``status_code`` maps to the HTTP response."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _site_origin() -> str:
    parsed = urlparse(settings.site_url)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return settings.site_url.rstrip("/")


def rp_id() -> str:
    if settings.webauthn_rp_id and settings.webauthn_rp_id.strip():
        return settings.webauthn_rp_id.strip()
    parsed = urlparse(settings.site_url)
    return (parsed.hostname or "localhost").strip()


def rp_name() -> str:
    if settings.webauthn_rp_name and settings.webauthn_rp_name.strip():
        return settings.webauthn_rp_name.strip()
    return (settings.site_title or "X-Blog").strip()


def allowed_origins() -> list[str]:
    configured = settings.webauthn_origin
    if configured and configured.strip():
        origins = [origin.strip().rstrip("/") for origin in configured.split(",") if origin.strip()]
        if origins:
            return origins
    origin = _site_origin()
    origins = [origin]
    if is_development() and urlparse(origin).hostname in {"localhost", "127.0.0.1"}:
        # `just backend` runs with the default SITE_URL localhost:3000 while
        # the dev frontend listens on :34567; both ports share rp_id localhost.
        for dev_origin in ("http://localhost:3000", "http://localhost:34567"):
            if dev_origin not in origins:
                origins.append(dev_origin)
    return origins


def _transports_from_credential(credential: dict[str, Any]) -> str | None:
    response = credential.get("response")
    if not isinstance(response, dict):
        return None
    raw = response.get("transports")
    if not isinstance(raw, list):
        return None
    transports = sorted({str(item) for item in raw if isinstance(item, str) and item in _VALID_TRANSPORTS})
    return ",".join(transports) if transports else None


def _credential_id_from_payload(credential: dict[str, Any]) -> str:
    raw_id = credential.get("rawId")
    if isinstance(raw_id, str) and raw_id:
        return raw_id
    cred_id = credential.get("id")
    if isinstance(cred_id, str) and cred_id:
        return cred_id
    raise PasskeyError(_GENERIC_LOGIN_ERROR, status_code=401)


def _descriptor(credential: Any) -> PublicKeyCredentialDescriptor | None:
    transports: list[AuthenticatorTransport] | None = None
    if credential.transports:
        parsed = [
            AuthenticatorTransport(item) for item in credential.transports.split(",") if item in _VALID_TRANSPORTS
        ]
        transports = parsed or None
    try:
        return PublicKeyCredentialDescriptor(
            id=b64url_decode(credential.credential_id),
            transports=transports,
        )
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Generic storage helpers (admin and reader tables have identical shapes)
# ---------------------------------------------------------------------------


async def _store_challenge(
    db: AsyncSession,
    *,
    challenge_model: Any,
    owner_field: str,
    owner_id: int | None,
    purpose: str,
    challenge: bytes,
) -> str:
    now = utc_now_naive()
    await db.execute(
        delete(challenge_model).where((challenge_model.expires_at <= now) | (challenge_model.consumed_at.is_not(None)))
    )
    challenge_id = secrets.token_urlsafe(24)
    db.add(
        challenge_model(
            id=challenge_id,
            purpose=purpose,
            challenge=b64url_encode(challenge),
            expires_at=now + PASSKEY_CHALLENGE_TTL,
            created_at=now,
            **{owner_field: owner_id},
        )
    )
    await db.commit()
    return challenge_id


async def _consume_challenge(
    db: AsyncSession,
    *,
    challenge_model: Any,
    owner_field: str,
    challenge_id: str,
    purpose: str,
    owner_id: int | None = None,
) -> bytes | None:
    now = utc_now_naive()
    stmt = select(challenge_model).where(
        challenge_model.id == challenge_id,
        challenge_model.purpose == purpose,
        challenge_model.consumed_at.is_(None),
        challenge_model.expires_at > now,
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        return None
    if owner_id is not None and getattr(row, owner_field) != owner_id:
        return None
    result = cast(
        CursorResult[Any],
        await db.execute(
            update(challenge_model)
            .where(
                challenge_model.id == challenge_id,
                challenge_model.consumed_at.is_(None),
            )
            .values(consumed_at=now)
            .execution_options(synchronize_session=False)
        ),
    )
    if result.rowcount != 1:
        return None
    await db.commit()
    try:
        return b64url_decode(row.challenge)
    except ValueError:
        return None


async def _list_credentials(
    db: AsyncSession,
    *,
    credential_model: Any,
    owner_field: str,
    owner_id: int,
) -> list[Any]:
    owner_col = getattr(credential_model, owner_field)
    rows = (
        await db.execute(
            select(credential_model)
            .where(owner_col == owner_id)
            .order_by(credential_model.created_at.desc(), credential_model.id.desc())
        )
    ).scalars()
    return list(rows)


async def _begin_registration(
    db: AsyncSession,
    *,
    credential_model: Any,
    challenge_model: Any,
    owner_field: str,
    owner_id: int,
    webauthn_user_id: bytes,
    display_name: str,
) -> tuple[str, dict[str, Any]]:
    existing = await _list_credentials(
        db, credential_model=credential_model, owner_field=owner_field, owner_id=owner_id
    )
    exclude = [descriptor for credential in existing if (descriptor := _descriptor(credential)) is not None]
    challenge = secrets.token_bytes(32)
    options = generate_registration_options(
        rp_id=rp_id(),
        rp_name=rp_name(),
        user_id=webauthn_user_id,
        user_name=display_name,
        user_display_name=display_name,
        challenge=challenge,
        timeout=PASSKEY_TIMEOUT_MS,
        attestation=AttestationConveyancePreference.NONE,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            require_resident_key=True,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=exclude,
    )
    challenge_id = await _store_challenge(
        db,
        challenge_model=challenge_model,
        owner_field=owner_field,
        owner_id=owner_id,
        purpose="register",
        challenge=challenge,
    )
    return challenge_id, options_to_json_dict(options)


async def _finish_registration(
    db: AsyncSession,
    *,
    credential_model: Any,
    challenge_model: Any,
    owner_field: str,
    owner_id: int,
    challenge_id: str,
    name: str,
    credential: dict[str, Any],
) -> Any:
    clean_name = name.strip()
    if not clean_name or len(clean_name) > _MAX_NAME_LENGTH:
        raise PasskeyError("Passkey name must be 1-100 characters")
    challenge = await _consume_challenge(
        db,
        challenge_model=challenge_model,
        owner_field=owner_field,
        challenge_id=challenge_id,
        purpose="register",
        owner_id=owner_id,
    )
    if challenge is None:
        raise PasskeyError("Invalid or expired passkey challenge")
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id(),
            expected_origin=allowed_origins(),
            require_user_presence=True,
            require_user_verification=True,
        )
    except Exception as exc:
        raise PasskeyError("Passkey registration verification failed") from exc

    credential_id = b64url_encode(verified.credential_id)
    existing = (
        await db.execute(select(credential_model.id).where(credential_model.credential_id == credential_id))
    ).scalar_one_or_none()
    if existing is not None:
        raise PasskeyError("Passkey is already registered", status_code=409)
    device_type = getattr(verified.credential_device_type, "value", None) or str(verified.credential_device_type)
    row = credential_model(
        name=clean_name,
        credential_id=credential_id,
        public_key=b64url_encode(verified.credential_public_key),
        sign_count=verified.sign_count,
        transports=_transports_from_credential(credential),
        device_type=device_type,
        backed_up=bool(verified.credential_backed_up),
        created_at=utc_now_naive(),
        **{owner_field: owner_id},
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise PasskeyError("Passkey is already registered", status_code=409) from exc
    await db.refresh(row)
    return row


async def _verify_assertion(
    db: AsyncSession,
    *,
    credential: dict[str, Any],
    challenge: bytes,
    stored: Any,
    error_message: str,
) -> None:
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id(),
            expected_origin=allowed_origins(),
            credential_public_key=b64url_decode(stored.public_key),
            credential_current_sign_count=stored.sign_count or 0,
            require_user_verification=True,
        )
    except Exception as exc:
        raise PasskeyError(error_message, status_code=401) from exc
    stored.sign_count = verified.new_sign_count
    stored.last_used_at = utc_now_naive()
    device_type = getattr(verified.credential_device_type, "value", None) or str(verified.credential_device_type)
    stored.device_type = device_type
    stored.backed_up = bool(verified.credential_backed_up)
    await db.commit()


async def _delete_credential(
    db: AsyncSession,
    *,
    credential_model: Any,
    owner_field: str,
    owner_id: int,
    passkey_id: int,
) -> Any | None:
    owner_col = getattr(credential_model, owner_field)
    row = (
        await db.execute(select(credential_model).where(credential_model.id == passkey_id, owner_col == owner_id))
    ).scalar_one_or_none()
    if row is None:
        return None
    await db.delete(row)
    await db.commit()
    return row


# ---------------------------------------------------------------------------
# Admin passkeys (passwordless discovery login)
# ---------------------------------------------------------------------------


async def store_challenge(
    db: AsyncSession,
    *,
    purpose: str,
    challenge: bytes,
    user_id: int | None = None,
) -> str:
    """Persist a fresh single-use admin challenge and return its opaque id."""
    return await _store_challenge(
        db,
        challenge_model=models.AdminPasskeyChallenge,
        owner_field="user_id",
        owner_id=user_id,
        purpose=purpose,
        challenge=challenge,
    )


async def consume_challenge(
    db: AsyncSession,
    *,
    challenge_id: str,
    purpose: str,
    user_id: int | None = None,
) -> bytes | None:
    """Atomically mark a live admin challenge consumed and return its bytes."""
    return await _consume_challenge(
        db,
        challenge_model=models.AdminPasskeyChallenge,
        owner_field="user_id",
        challenge_id=challenge_id,
        purpose=purpose,
        owner_id=user_id,
    )


async def list_credentials(db: AsyncSession, user_id: int) -> list[models.AdminPasskeyCredential]:
    rows = await _list_credentials(
        db,
        credential_model=models.AdminPasskeyCredential,
        owner_field="user_id",
        owner_id=user_id,
    )
    return rows


async def begin_registration(
    db: AsyncSession,
    user: auth.User,
) -> tuple[str, dict[str, Any]]:
    """Generate registration options for the signed-in admin."""
    display = (user.display_name or f"admin-{user.id}").strip() or f"admin-{user.id}"
    return await _begin_registration(
        db,
        credential_model=models.AdminPasskeyCredential,
        challenge_model=models.AdminPasskeyChallenge,
        owner_field="user_id",
        owner_id=user.id,
        webauthn_user_id=f"admin:{user.id}".encode(),
        display_name=display,
    )


async def finish_registration(
    db: AsyncSession,
    user: auth.User,
    *,
    challenge_id: str,
    name: str,
    credential: dict[str, Any],
) -> models.AdminPasskeyCredential:
    row = await _finish_registration(
        db,
        credential_model=models.AdminPasskeyCredential,
        challenge_model=models.AdminPasskeyChallenge,
        owner_field="user_id",
        owner_id=user.id,
        challenge_id=challenge_id,
        name=name,
        credential=credential,
    )
    return row


async def begin_authentication(db: AsyncSession) -> tuple[str, dict[str, Any]]:
    """Generate discoverable-credential login options (no username needed)."""
    challenge = secrets.token_bytes(32)
    options = generate_authentication_options(
        rp_id=rp_id(),
        challenge=challenge,
        timeout=PASSKEY_TIMEOUT_MS,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    challenge_id = await store_challenge(db, purpose="authenticate", challenge=challenge)
    return challenge_id, options_to_json_dict(options)


async def finish_authentication(
    db: AsyncSession,
    *,
    challenge_id: str,
    credential: dict[str, Any],
) -> auth.User:
    """Verify a passkey assertion and return the active admin it belongs to."""
    challenge = await consume_challenge(db, challenge_id=challenge_id, purpose="authenticate")
    if challenge is None:
        raise PasskeyError(_GENERIC_LOGIN_ERROR, status_code=401)
    credential_id = _credential_id_from_payload(credential)
    stored = (
        await db.execute(
            select(models.AdminPasskeyCredential).where(models.AdminPasskeyCredential.credential_id == credential_id)
        )
    ).scalar_one_or_none()
    if stored is None:
        raise PasskeyError(_GENERIC_LOGIN_ERROR, status_code=401)
    user = (await db.execute(select(auth.User).where(auth.User.id == stored.user_id))).scalar_one_or_none()
    if user is None or user.role not in auth.ADMIN_ROLES:
        raise PasskeyError(_GENERIC_LOGIN_ERROR, status_code=401)
    await _verify_assertion(
        db,
        credential=credential,
        challenge=challenge,
        stored=stored,
        error_message=_GENERIC_LOGIN_ERROR,
    )
    return user


async def admin_has_credentials(db: AsyncSession, user_id: int) -> bool:
    return (
        await db.execute(
            select(models.AdminPasskeyCredential.id).where(models.AdminPasskeyCredential.user_id == user_id).limit(1)
        )
    ).scalar_one_or_none() is not None


async def _admin_begin_challenge(db: AsyncSession, user: auth.User, *, purpose: str) -> tuple[str, dict[str, Any]]:
    existing = await list_credentials(db, user.id)
    allow = [descriptor for credential in existing if (descriptor := _descriptor(credential)) is not None]
    challenge = secrets.token_bytes(32)
    options = generate_authentication_options(
        rp_id=rp_id(),
        challenge=challenge,
        timeout=PASSKEY_TIMEOUT_MS,
        allow_credentials=allow,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    challenge_id = await store_challenge(db, purpose=purpose, challenge=challenge, user_id=user.id)
    return challenge_id, options_to_json_dict(options)


async def _admin_finish_challenge(
    db: AsyncSession,
    user: auth.User,
    *,
    challenge_id: str,
    credential: dict[str, Any],
    purpose: str,
) -> None:
    challenge = await consume_challenge(db, challenge_id=challenge_id, purpose=purpose, user_id=user.id)
    if challenge is None:
        raise PasskeyError(_GENERIC_SECOND_FACTOR_ERROR, status_code=401)
    try:
        credential_id = _credential_id_from_payload(credential)
    except PasskeyError as exc:
        raise PasskeyError(_GENERIC_SECOND_FACTOR_ERROR, status_code=401) from exc
    stored = (
        await db.execute(
            select(models.AdminPasskeyCredential).where(
                models.AdminPasskeyCredential.credential_id == credential_id,
                models.AdminPasskeyCredential.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if stored is None:
        raise PasskeyError(_GENERIC_SECOND_FACTOR_ERROR, status_code=401)
    await _verify_assertion(
        db,
        credential=credential,
        challenge=challenge,
        stored=stored,
        error_message=_GENERIC_SECOND_FACTOR_ERROR,
    )


async def admin_begin_step_up(db: AsyncSession, user: auth.User) -> tuple[str, dict[str, Any]]:
    """Issue a passkey assertion challenge bound to this admin's credentials."""
    return await _admin_begin_challenge(db, user, purpose="step_up")


async def admin_finish_step_up(
    db: AsyncSession,
    user: auth.User,
    *,
    challenge_id: str,
    credential: dict[str, Any],
) -> None:
    await _admin_finish_challenge(db, user, challenge_id=challenge_id, credential=credential, purpose="step_up")


async def admin_begin_second_factor(db: AsyncSession, user: auth.User) -> tuple[str, dict[str, Any]]:
    return await _admin_begin_challenge(db, user, purpose="login_2fa")


async def admin_finish_second_factor(
    db: AsyncSession,
    user: auth.User,
    *,
    challenge_id: str,
    credential: dict[str, Any],
) -> None:
    await _admin_finish_challenge(db, user, challenge_id=challenge_id, credential=credential, purpose="login_2fa")


async def delete_credential(
    db: AsyncSession,
    user_id: int,
    passkey_id: int,
) -> models.AdminPasskeyCredential | None:
    row = await _delete_credential(
        db,
        credential_model=models.AdminPasskeyCredential,
        owner_field="user_id",
        owner_id=user_id,
        passkey_id=passkey_id,
    )
    return row


# ---------------------------------------------------------------------------
# Reader passkeys (discoverable passwordless login + optional second factor)
# ---------------------------------------------------------------------------


async def reader_has_credentials(db: AsyncSession, reader_id: int) -> bool:
    return (
        await db.execute(
            select(models.ReaderPasskeyCredential.id)
            .where(models.ReaderPasskeyCredential.reader_id == reader_id)
            .limit(1)
        )
    ).scalar_one_or_none() is not None


async def reader_list_credentials(
    db: AsyncSession,
    reader_id: int,
) -> list[models.ReaderPasskeyCredential]:
    rows = await _list_credentials(
        db,
        credential_model=models.ReaderPasskeyCredential,
        owner_field="reader_id",
        owner_id=reader_id,
    )
    return rows


async def reader_begin_registration(
    db: AsyncSession,
    reader: auth.ReaderAccount,
) -> tuple[str, dict[str, Any]]:
    display = (reader.display_name or f"reader-{reader.id}").strip() or f"reader-{reader.id}"
    return await _begin_registration(
        db,
        credential_model=models.ReaderPasskeyCredential,
        challenge_model=models.ReaderPasskeyChallenge,
        owner_field="reader_id",
        owner_id=reader.id,
        webauthn_user_id=f"reader:{reader.id}".encode(),
        display_name=display,
    )


async def reader_finish_registration(
    db: AsyncSession,
    reader: auth.ReaderAccount,
    *,
    challenge_id: str,
    name: str,
    credential: dict[str, Any],
) -> models.ReaderPasskeyCredential:
    row = await _finish_registration(
        db,
        credential_model=models.ReaderPasskeyCredential,
        challenge_model=models.ReaderPasskeyChallenge,
        owner_field="reader_id",
        owner_id=reader.id,
        challenge_id=challenge_id,
        name=name,
        credential=credential,
    )
    return row


async def reader_begin_authentication(db: AsyncSession) -> tuple[str, dict[str, Any]]:
    """Generate discoverable-credential login options (no email needed)."""
    challenge = secrets.token_bytes(32)
    options = generate_authentication_options(
        rp_id=rp_id(),
        challenge=challenge,
        timeout=PASSKEY_TIMEOUT_MS,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    challenge_id = await _store_challenge(
        db,
        challenge_model=models.ReaderPasskeyChallenge,
        owner_field="reader_id",
        owner_id=None,
        purpose="authenticate",
        challenge=challenge,
    )
    return challenge_id, options_to_json_dict(options)


async def reader_finish_authentication(
    db: AsyncSession,
    *,
    challenge_id: str,
    credential: dict[str, Any],
) -> auth.ReaderAccount:
    """Verify a reader passkey assertion and return the owning active reader.

    The credential ID resolves the owner only after a single-use purpose-bound
    challenge is consumed; all unknown/replayed/invalid attempts share one
    generic error so the endpoint is not an account oracle. A valid assertion
    for a deactivated account still fails closed (403) without minting a token.
    """
    challenge = await _consume_challenge(
        db,
        challenge_model=models.ReaderPasskeyChallenge,
        owner_field="reader_id",
        challenge_id=challenge_id,
        purpose="authenticate",
    )
    if challenge is None:
        raise PasskeyError(_GENERIC_LOGIN_ERROR, status_code=401)
    try:
        credential_id = _credential_id_from_payload(credential)
    except PasskeyError as exc:
        raise PasskeyError(_GENERIC_LOGIN_ERROR, status_code=401) from exc
    stored = (
        await db.execute(
            select(models.ReaderPasskeyCredential).where(models.ReaderPasskeyCredential.credential_id == credential_id)
        )
    ).scalar_one_or_none()
    if stored is None:
        raise PasskeyError(_GENERIC_LOGIN_ERROR, status_code=401)
    await _verify_assertion(
        db,
        credential=credential,
        challenge=challenge,
        stored=stored,
        error_message=_GENERIC_LOGIN_ERROR,
    )
    reader = (
        await db.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.id == stored.reader_id))
    ).scalar_one_or_none()
    if reader is None:
        raise PasskeyError(_GENERIC_LOGIN_ERROR, status_code=401)
    if reader.is_active is False:
        raise PasskeyError("Account deactivated", status_code=403)
    return reader


async def reader_begin_second_factor(
    db: AsyncSession,
    reader: auth.ReaderAccount,
) -> tuple[str, dict[str, Any]]:
    """Generate an assertion challenge restricted to this reader's credentials."""
    existing = await reader_list_credentials(db, reader.id)
    allow = [descriptor for credential in existing if (descriptor := _descriptor(credential)) is not None]
    challenge = secrets.token_bytes(32)
    options = generate_authentication_options(
        rp_id=rp_id(),
        challenge=challenge,
        timeout=PASSKEY_TIMEOUT_MS,
        allow_credentials=allow,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    challenge_id = await _store_challenge(
        db,
        challenge_model=models.ReaderPasskeyChallenge,
        owner_field="reader_id",
        owner_id=reader.id,
        purpose="login_2fa",
        challenge=challenge,
    )
    return challenge_id, options_to_json_dict(options)


async def reader_finish_second_factor(
    db: AsyncSession,
    reader: auth.ReaderAccount,
    *,
    challenge_id: str,
    credential: dict[str, Any],
) -> None:
    challenge = await _consume_challenge(
        db,
        challenge_model=models.ReaderPasskeyChallenge,
        owner_field="reader_id",
        challenge_id=challenge_id,
        purpose="login_2fa",
        owner_id=reader.id,
    )
    if challenge is None:
        raise PasskeyError(_GENERIC_SECOND_FACTOR_ERROR, status_code=401)
    try:
        credential_id = _credential_id_from_payload(credential)
    except PasskeyError as exc:
        raise PasskeyError(_GENERIC_SECOND_FACTOR_ERROR, status_code=401) from exc
    stored = (
        await db.execute(
            select(models.ReaderPasskeyCredential).where(
                models.ReaderPasskeyCredential.credential_id == credential_id,
                models.ReaderPasskeyCredential.reader_id == reader.id,
            )
        )
    ).scalar_one_or_none()
    if stored is None:
        raise PasskeyError(_GENERIC_SECOND_FACTOR_ERROR, status_code=401)
    await _verify_assertion(
        db,
        credential=credential,
        challenge=challenge,
        stored=stored,
        error_message=_GENERIC_SECOND_FACTOR_ERROR,
    )


async def reader_delete_credential(
    db: AsyncSession,
    reader_id: int,
    passkey_id: int,
) -> models.ReaderPasskeyCredential | None:
    row = await _delete_credential(
        db,
        credential_model=models.ReaderPasskeyCredential,
        owner_field="reader_id",
        owner_id=reader_id,
        passkey_id=passkey_id,
    )
    return row
