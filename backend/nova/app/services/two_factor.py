"""Shared TOTP enrollment and recovery-code lifecycle.

Admin ``User`` and ``ReaderAccount`` carry the same second-factor columns
(``two_factor_enabled``/``secret``/``recovery_hashes``), so the whole
setup → enable → verify → disable/regenerate state machine lives here once.
Each surface supplies its own provisioning label/issuer and wrong-password
copy, keeping HTTP-level response text unchanged while the security logic
(validation order, 409 already-enabled, single-use recovery codes) cannot
drift between admin and reader accounts.
"""

from __future__ import annotations

from typing import Protocol

import pyotp
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.core.exceptions import AppException, ErrorCode


class TwoFactorAccount(Protocol):
    id: int
    password: str
    two_factor_enabled: bool
    two_factor_secret: str | None
    two_factor_recovery_hashes: str | None


async def complete_second_factor_login(
    db: AsyncSession,
    model: type[auth.User] | type[auth.ReaderAccount],
    account: TwoFactorAccount,
    code: str,
) -> bool:
    """Verify a login TOTP/recovery code and consume a recovery code atomically."""
    valid, remaining = auth.verify_second_factor(account.two_factor_secret, account.two_factor_recovery_hashes, code)
    if not valid:
        return False
    if remaining is None:
        return True
    return await auth.consume_recovery_code(db, model, account.id, account.two_factor_recovery_hashes or "", remaining)


async def _verify_current_password(account: TwoFactorAccount, current_password: str, error: str) -> None:
    if not await auth.verify_password_async(current_password, account.password):
        raise ValueError(error)


async def setup_totp[T: TwoFactorAccount](
    db: AsyncSession,
    account: T,
    *,
    uri_name: str,
    issuer_name: str,
) -> dict[str, str]:
    """Mint a fresh pending TOTP secret + provisioning URI (409 once enabled)."""
    if account.two_factor_enabled:
        raise AppException(
            ErrorCode.OPERATION_NOT_ALLOWED,
            "Two-factor authentication is already enabled",
            status_code=409,
        )
    secret = pyotp.random_base32()
    account.two_factor_secret = secret
    await db.commit()
    otpauth_uri = pyotp.TOTP(secret).provisioning_uri(name=uri_name, issuer_name=issuer_name)
    return {"secret": secret, "otpauth_uri": otpauth_uri}


async def enable_totp[T: TwoFactorAccount](
    db: AsyncSession,
    account: T,
    *,
    current_password: str,
    code: str,
    password_error: str,
) -> tuple[T, list[str]]:
    """Prove password + live TOTP code, enable 2FA, and issue recovery codes."""
    await _verify_current_password(account, current_password, password_error)
    if account.two_factor_enabled:
        raise AppException(
            ErrorCode.OPERATION_NOT_ALLOWED,
            "Two-factor authentication is already enabled",
            status_code=409,
        )
    if not account.two_factor_secret:
        raise ValueError("Run /me/2fa/setup first")
    if not auth.verify_totp(account.two_factor_secret, code):
        raise ValueError("Invalid authentication code")
    account.two_factor_enabled = True
    recovery_codes, hashed = auth.generate_recovery_codes()
    account.two_factor_recovery_hashes = hashed
    await db.commit()
    return account, recovery_codes


async def disable_totp[T: TwoFactorAccount](
    db: AsyncSession,
    account: T,
    *,
    current_password: str,
    code: str,
    password_error: str,
) -> T:
    """Disable 2FA only with both the current password and a second factor."""
    await _verify_current_password(account, current_password, password_error)
    if not account.two_factor_enabled or not account.two_factor_secret:
        raise ValueError("Two-factor authentication is not enabled")
    valid, _ = auth.verify_second_factor(account.two_factor_secret, account.two_factor_recovery_hashes, code)
    if not valid:
        raise ValueError("Invalid authentication code")
    account.two_factor_enabled = False
    account.two_factor_secret = None
    account.two_factor_recovery_hashes = None
    await db.commit()
    return account


async def regenerate_recovery_codes_totp[T: TwoFactorAccount](
    db: AsyncSession,
    account: T,
    *,
    current_password: str,
    code: str,
    password_error: str,
) -> list[str]:
    """Replace the recovery-code batch after proving password + second factor."""
    await _verify_current_password(account, current_password, password_error)
    if not account.two_factor_enabled or not account.two_factor_secret:
        raise ValueError("Two-factor authentication is not enabled")
    valid, _ = auth.verify_second_factor(account.two_factor_secret, account.two_factor_recovery_hashes, code)
    if not valid:
        raise ValueError("Invalid authentication code")
    recovery_codes, hashed = auth.generate_recovery_codes()
    account.two_factor_recovery_hashes = hashed
    await db.commit()
    return recovery_codes
