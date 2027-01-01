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

from typing import Any, Protocol, cast

import pyotp
from sqlalchemy import func, or_, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app import auth
from app.core.exceptions import AppException, ErrorCode


class TwoFactorAccount(Protocol):
    id: int
    password: str
    two_factor_enabled: bool
    two_factor_secret: str | None
    two_factor_recovery_hashes: str | None
    last_totp_step: int | None


async def complete_second_factor_login(
    db: AsyncSession,
    model: type[auth.User] | type[auth.ReaderAccount],
    account: TwoFactorAccount,
    code: str,
    *,
    consume_totp_step: bool = True,
) -> bool:
    """Verify a TOTP/recovery code, consuming the TOTP step unless explicitly disabled."""
    if consume_totp_step and account.two_factor_secret:
        step = auth.verify_totp_step(account.two_factor_secret, code)
        if step is not None:
            accepted = cast(
                CursorResult[Any],
                await db.execute(
                    update(model)
                    .where(
                        model.id == account.id,
                        or_(model.last_totp_step.is_(None), model.last_totp_step < step),
                    )
                    .values(last_totp_step=step)
                    .execution_options(synchronize_session=False)
                ),
            )
            if accepted.rowcount != 1:
                return False
            await db.commit()
            set_committed_value(account, "last_totp_step", step)
            return True
    valid, remaining = auth.verify_second_factor(account.two_factor_secret, account.two_factor_recovery_hashes, code)
    if not valid:
        return False
    if remaining is None:
        return True
    consumed = await auth.consume_recovery_code(
        db, model, account.id, account.two_factor_recovery_hashes or "", remaining
    )
    if consumed:
        # The CAS committed with synchronize_session=False; keep a shared
        # session's identity-map row in sync so the next step in the same
        # request/test doesn't verify against the already-consumed batch.
        set_committed_value(account, "two_factor_recovery_hashes", remaining)
    return consumed


async def _verify_current_password(account: TwoFactorAccount, current_password: str, error: str) -> None:
    if not await auth.verify_password_async(current_password, account.password):
        raise ValueError(error)


async def setup_totp[T: TwoFactorAccount](
    db: AsyncSession,
    account: T,
    *,
    model: type[auth.User] | type[auth.ReaderAccount],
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
    staged = cast(
        CursorResult[Any],
        await db.execute(
            update(model)
            .where(
                model.id == account.id,
                func.coalesce(model.two_factor_enabled, False).is_(False),
            )
            .values(two_factor_secret=secret, last_totp_step=None)
            .execution_options(synchronize_session=False)
        ),
    )
    if not staged.rowcount:
        raise AppException(
            ErrorCode.OPERATION_NOT_ALLOWED,
            "Two-factor authentication is already enabled",
            status_code=409,
        )
    await db.commit()
    await db.refresh(account)
    otpauth_uri = pyotp.TOTP(secret).provisioning_uri(name=uri_name, issuer_name=issuer_name)
    return {"secret": secret, "otpauth_uri": otpauth_uri}


async def enable_totp[T: TwoFactorAccount](
    db: AsyncSession,
    account: T,
    *,
    model: type[auth.User] | type[auth.ReaderAccount],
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
    expected_secret = account.two_factor_secret
    if not expected_secret:
        raise ValueError("Run /me/2fa/setup first")
    if not auth.verify_totp(expected_secret, code):
        raise ValueError("Invalid authentication code")
    recovery_codes, hashed = auth.generate_recovery_codes()
    enabled = cast(
        CursorResult[Any],
        await db.execute(
            update(model)
            .where(
                model.id == account.id,
                func.coalesce(model.two_factor_enabled, False).is_(False),
                model.two_factor_secret == expected_secret,
            )
            .values(
                two_factor_enabled=True,
                two_factor_recovery_hashes=hashed,
                last_totp_step=None,
            )
            .execution_options(synchronize_session=False)
        ),
    )
    if not enabled.rowcount:
        raise ValueError("Two-factor authentication state changed; please retry")
    await db.commit()
    await db.refresh(account)
    return account, recovery_codes


async def disable_totp[T: TwoFactorAccount](
    db: AsyncSession,
    account: T,
    *,
    model: type[auth.User] | type[auth.ReaderAccount],
    current_password: str,
    code: str,
    password_error: str,
) -> T:
    """Disable 2FA only with both the current password and a second factor."""
    await _verify_current_password(account, current_password, password_error)
    if not account.two_factor_enabled or not account.two_factor_secret:
        raise ValueError("Two-factor authentication is not enabled")
    if not await complete_second_factor_login(db, model, account, code):
        raise ValueError("Invalid authentication code")
    account.two_factor_enabled = False
    account.two_factor_secret = None
    account.two_factor_recovery_hashes = None
    account.last_totp_step = None
    await db.commit()
    return account


async def regenerate_recovery_codes_totp[T: TwoFactorAccount](
    db: AsyncSession,
    account: T,
    *,
    model: type[auth.User] | type[auth.ReaderAccount],
    current_password: str,
    code: str,
    password_error: str,
) -> list[str]:
    """Replace the recovery-code batch after proving password + second factor."""
    await _verify_current_password(account, current_password, password_error)
    if not account.two_factor_enabled or not account.two_factor_secret:
        raise ValueError("Two-factor authentication is not enabled")
    expected_secret = account.two_factor_secret
    expected_hashes = account.two_factor_recovery_hashes or ""
    if auth.verify_totp_step(expected_secret, code) is not None:
        if not await complete_second_factor_login(db, model, account, code, consume_totp_step=True):
            raise ValueError("Invalid authentication code")
    else:
        valid, _remaining = auth.verify_second_factor(expected_secret, account.two_factor_recovery_hashes, code)
        if not valid:
            raise ValueError("Invalid authentication code")
    recovery_codes, hashed = auth.generate_recovery_codes()
    replaced = cast(
        CursorResult[Any],
        await db.execute(
            update(model)
            .where(
                model.id == account.id,
                func.coalesce(model.two_factor_enabled, False).is_(True),
                model.two_factor_secret == expected_secret,
                func.coalesce(model.two_factor_recovery_hashes, "") == expected_hashes,
            )
            .values(two_factor_recovery_hashes=hashed)
            .execution_options(synchronize_session=False)
        ),
    )
    if not replaced.rowcount:
        raise ValueError("Two-factor authentication state changed; please retry")
    await db.commit()
    await db.refresh(account)
    return recovery_codes
