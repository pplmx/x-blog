"""Admin passkeys: WebAuthn registration, discovery login, and credential management.

Challenges are opaque single-use database rows (not signed JWTs) so every
ceremony is bound to one server-side challenge and cannot be replayed across
workers. Only discoverable resident credentials are registered/authenticated
(passwordless flow); password + TOTP remain the fallback login path.
"""

from __future__ import annotations

import base64
import binascii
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
from app.config import is_development, settings
from app.repositories._base import utc_now_naive

PASSKEY_CHALLENGE_TTL = timedelta(minutes=5)
PASSKEY_TIMEOUT_MS = 60_000
_MAX_NAME_LENGTH = 100
_VALID_TRANSPORTS = {transport.value for transport in AuthenticatorTransport}


class PasskeyError(Exception):
    """A passkey ceremony failed; ``status_code`` maps to the HTTP response."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    # Reject NUL/whitespace early; urlsafe_b64decode alone accepts some junk.
    if not value or any(ch.isspace() for ch in value):
        raise ValueError("Invalid base64url value")
    padded = value + "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise ValueError("Invalid base64url value") from exc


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
    raise PasskeyError("Invalid passkey login", status_code=401)


async def _prune_challenges(db: AsyncSession) -> None:
    now = utc_now_naive()
    await db.execute(
        delete(models.AdminPasskeyChallenge).where(
            (models.AdminPasskeyChallenge.expires_at <= now) | (models.AdminPasskeyChallenge.consumed_at.is_not(None))
        )
    )


async def store_challenge(
    db: AsyncSession,
    *,
    purpose: str,
    challenge: bytes,
    user_id: int | None = None,
) -> str:
    """Persist a fresh single-use challenge and return its opaque id."""
    now = utc_now_naive()
    await _prune_challenges(db)
    challenge_id = secrets.token_urlsafe(24)
    db.add(
        models.AdminPasskeyChallenge(
            id=challenge_id,
            purpose=purpose,
            user_id=user_id,
            challenge=b64url_encode(challenge),
            expires_at=now + PASSKEY_CHALLENGE_TTL,
            created_at=now,
        )
    )
    await db.commit()
    return challenge_id


async def consume_challenge(
    db: AsyncSession,
    *,
    challenge_id: str,
    purpose: str,
    user_id: int | None = None,
) -> bytes | None:
    """Atomically mark a live challenge consumed and return its challenge bytes.

    Consume before verification (and commit immediately): a failed attempt burns
    the challenge so an attacker cannot retry signatures against the same nonce.
    """
    now = utc_now_naive()
    stmt = select(models.AdminPasskeyChallenge).where(
        models.AdminPasskeyChallenge.id == challenge_id,
        models.AdminPasskeyChallenge.purpose == purpose,
        models.AdminPasskeyChallenge.consumed_at.is_(None),
        models.AdminPasskeyChallenge.expires_at > now,
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        return None
    if user_id is not None and row.user_id != user_id:
        return None
    result = cast(
        CursorResult[Any],
        await db.execute(
            update(models.AdminPasskeyChallenge)
            .where(
                models.AdminPasskeyChallenge.id == challenge_id,
                models.AdminPasskeyChallenge.consumed_at.is_(None),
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


async def list_credentials(db: AsyncSession, user_id: int) -> list[models.AdminPasskeyCredential]:
    rows = (
        await db.execute(
            select(models.AdminPasskeyCredential)
            .where(models.AdminPasskeyCredential.user_id == user_id)
            .order_by(
                models.AdminPasskeyCredential.created_at.desc(),
                models.AdminPasskeyCredential.id.desc(),
            )
        )
    ).scalars()
    return list(rows)


async def begin_registration(
    db: AsyncSession,
    user: auth.User,
) -> tuple[str, dict[str, Any]]:
    """Generate registration options for the signed-in admin."""
    existing = await list_credentials(db, user.id)
    exclude: list[PublicKeyCredentialDescriptor] = []
    for credential in existing:
        transports: list[AuthenticatorTransport] | None = None
        if credential.transports:
            parsed = [
                AuthenticatorTransport(item) for item in credential.transports.split(",") if item in _VALID_TRANSPORTS
            ]
            transports = parsed or None
        try:
            exclude.append(
                PublicKeyCredentialDescriptor(
                    id=b64url_decode(credential.credential_id),
                    transports=transports,
                )
            )
        except ValueError:
            continue
    challenge = secrets.token_bytes(32)
    display = (user.display_name or f"admin-{user.id}").strip() or f"admin-{user.id}"
    options = generate_registration_options(
        rp_id=rp_id(),
        rp_name=rp_name(),
        user_id=f"admin:{user.id}".encode(),
        user_name=display,
        user_display_name=display,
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
    challenge_id = await store_challenge(db, purpose="register", challenge=challenge, user_id=user.id)
    return challenge_id, options_to_json_dict(options)


async def finish_registration(
    db: AsyncSession,
    user: auth.User,
    *,
    challenge_id: str,
    name: str,
    credential: dict[str, Any],
) -> models.AdminPasskeyCredential:
    clean_name = name.strip()
    if not clean_name or len(clean_name) > _MAX_NAME_LENGTH:
        raise PasskeyError("Passkey name must be 1-100 characters")
    challenge = await consume_challenge(db, challenge_id=challenge_id, purpose="register", user_id=user.id)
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
        await db.execute(
            select(models.AdminPasskeyCredential.id).where(models.AdminPasskeyCredential.credential_id == credential_id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise PasskeyError("Passkey is already registered", status_code=409)
    device_type = getattr(verified.credential_device_type, "value", None) or str(verified.credential_device_type)
    row = models.AdminPasskeyCredential(
        user_id=user.id,
        name=clean_name,
        credential_id=credential_id,
        public_key=b64url_encode(verified.credential_public_key),
        sign_count=verified.sign_count,
        transports=_transports_from_credential(credential),
        device_type=device_type,
        backed_up=bool(verified.credential_backed_up),
        created_at=utc_now_naive(),
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise PasskeyError("Passkey is already registered", status_code=409) from exc
    await db.refresh(row)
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
        raise PasskeyError("Invalid or expired passkey login", status_code=401)
    credential_id = _credential_id_from_payload(credential)
    stored = (
        await db.execute(
            select(models.AdminPasskeyCredential).where(models.AdminPasskeyCredential.credential_id == credential_id)
        )
    ).scalar_one_or_none()
    if stored is None:
        raise PasskeyError("Invalid or expired passkey login", status_code=401)
    user = (await db.execute(select(auth.User).where(auth.User.id == stored.user_id))).scalar_one_or_none()
    if user is None or user.role not in auth.ADMIN_ROLES:
        raise PasskeyError("Invalid or expired passkey login", status_code=401)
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
        raise PasskeyError("Invalid or expired passkey login", status_code=401) from exc
    stored.sign_count = verified.new_sign_count
    stored.last_used_at = utc_now_naive()
    device_type = getattr(verified.credential_device_type, "value", None) or str(verified.credential_device_type)
    stored.device_type = device_type
    stored.backed_up = bool(verified.credential_backed_up)
    await db.commit()
    return user


async def delete_credential(
    db: AsyncSession,
    user_id: int,
    passkey_id: int,
) -> models.AdminPasskeyCredential | None:
    row = (
        await db.execute(
            select(models.AdminPasskeyCredential).where(
                models.AdminPasskeyCredential.id == passkey_id,
                models.AdminPasskeyCredential.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    await db.delete(row)
    await db.commit()
    return row
