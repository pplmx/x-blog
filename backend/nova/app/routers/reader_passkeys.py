"""Reader passkey management, passwordless login and second-factor endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_AUTH, limiter
from app.schemas import IdInt, NonNulStr, ReaderLoginResponse
from app.services import passkeys as passkey_service
from app.services import reader as reader_service
from app.services import two_factor as two_factor_service
from app.services.passkeys import PasskeyError

router = APIRouter(prefix="/api/reader", tags=["reader-passkeys"])

CurrentReader = Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)]


class ReaderPasskeyCredentialView(BaseModel):
    id: int
    name: str
    created_at: datetime
    last_used_at: datetime | None = None
    transports: list[str] = []

    @classmethod
    def from_credential(cls, row: models.ReaderPasskeyCredential) -> ReaderPasskeyCredentialView:
        transports = [item for item in (row.transports or "").split(",") if item]
        return cls(
            id=row.id,
            name=row.name,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
            transports=transports,
        )


class ReaderPasskeyChallengeResponse(BaseModel):
    challenge_id: str
    options: dict[str, Any]


class ReaderPasskeyRegistrationOptionsRequest(BaseModel):
    """Step-up proof required before minting a passkey enrollment challenge.

    Password is always required. If the reader has TOTP enabled, ``code`` must
    also carry a live TOTP or single-use recovery code (consumed atomically),
    mirroring the admin passkey step-up contract.
    """

    current_password: str = Field(min_length=1, max_length=72)
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)] | None = None
    step_up_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)] | None = None


class ReaderPasskeyRegistrationVerify(BaseModel):
    challenge_id: Annotated[NonNulStr, Field(min_length=1, max_length=128)]
    name: Annotated[str, Field(min_length=1, max_length=100)]
    credential: dict[str, Any]

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ReaderPasskeyDeleteRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=72)
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)] | None = None
    step_up_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)] | None = None


class ReaderPasskeyStepUpVerify(BaseModel):
    challenge_id: Annotated[NonNulStr, Field(min_length=1, max_length=128)]
    credential: dict[str, Any]


class ReaderPasskeyStepUpResponse(BaseModel):
    step_up_token: str


class ReaderPasskeyLoginVerify(BaseModel):
    challenge_id: Annotated[NonNulStr, Field(min_length=1, max_length=128)]
    credential: dict[str, Any]


class ReaderPasskeyLogin2FAOptions(BaseModel):
    mfa_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)]


class ReaderPasskeyLogin2FAVerify(BaseModel):
    mfa_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)]
    challenge_id: Annotated[NonNulStr, Field(min_length=1, max_length=128)]
    credential: dict[str, Any]


async def _require_current_password(reader: auth.ReaderAccount, password: str) -> None:
    if not await auth.verify_password_async(password, reader.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect current password",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def _require_reader_step_up(
    db: AsyncSession,
    reader: auth.ReaderAccount,
    password: str,
    code: str | None,
    step_up_token: str | None = None,
) -> None:
    """Require fresh credential proof for persistent reader passkey management.

    Password is always required; TOTP-enabled readers must also present a valid
    second-factor/recovery code so a stolen session cannot enroll a passkey
    without the second factor (mirrors the admin passkey step-up). Readers
    without TOTP but with registered passkeys must present a short-lived
    step-up token minted by a fresh passkey assertion, otherwise a stolen
    session+password could add or delete a passkey unilaterally.
    """
    await _require_current_password(reader, password)
    if reader.two_factor_enabled:
        if not code or not await two_factor_service.complete_second_factor_login(
            db,
            auth.ReaderAccount,
            reader,
            code,
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication code",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return
    if await passkey_service.reader_has_credentials(db, reader.id) and not (
        step_up_token and auth.verify_reader_step_up_token(step_up_token, reader)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Passkey verification required",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _invalid_second_factor() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired login attempt",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _invalid_passkey_login() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired passkey login",
        headers={"WWW-Authenticate": "Bearer"},
    )


@router.get("/me/passkeys", response_model=list[ReaderPasskeyCredentialView])
async def list_reader_passkeys(
    current_reader: CurrentReader,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    rows = await passkey_service.reader_list_credentials(db, current_reader.id)
    return [ReaderPasskeyCredentialView.from_credential(row) for row in rows]


@router.post("/me/passkeys/register/options", response_model=ReaderPasskeyChallengeResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def reader_register_options(
    request: Request,  # noqa: ARG001
    payload: ReaderPasskeyRegistrationOptionsRequest,
    current_reader: CurrentReader,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Begin passkey enrollment after proving the account password (and TOTP)."""
    await _require_reader_step_up(db, current_reader, payload.current_password, payload.code, payload.step_up_token)
    try:
        challenge_id, options = await passkey_service.reader_begin_registration(db, current_reader)
    except PasskeyError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {"challenge_id": challenge_id, "options": options}


@router.post(
    "/me/passkeys/register/verify",
    response_model=ReaderPasskeyCredentialView,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def reader_register_verify(
    request: Request,  # noqa: ARG001
    payload: ReaderPasskeyRegistrationVerify,
    current_reader: CurrentReader,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        row = await passkey_service.reader_finish_registration(
            db,
            current_reader,
            challenge_id=payload.challenge_id,
            name=payload.name,
            credential=payload.credential,
        )
    except PasskeyError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return ReaderPasskeyCredentialView.from_credential(row)


@router.delete("/me/passkeys/{passkey_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def reader_delete_passkey(
    request: Request,  # noqa: ARG001
    passkey_id: IdInt,
    payload: ReaderPasskeyDeleteRequest,
    current_reader: CurrentReader,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await _require_reader_step_up(db, current_reader, payload.current_password, payload.code, payload.step_up_token)
    row = await passkey_service.reader_delete_credential(db, current_reader.id, passkey_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Passkey not found")


@router.post("/me/passkeys/step-up/options", response_model=ReaderPasskeyChallengeResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def reader_passkey_step_up_options(
    request: Request,  # noqa: ARG001
    current_reader: CurrentReader,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Issue a passkey assertion challenge for sensitive reader actions."""
    if not await passkey_service.reader_has_credentials(db, current_reader.id):
        raise HTTPException(status_code=400, detail="No passkey registered")
    try:
        challenge_id, options = await passkey_service.reader_begin_second_factor(db, current_reader)
    except PasskeyError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {"challenge_id": challenge_id, "options": options}


@router.post("/me/passkeys/step-up/verify", response_model=ReaderPasskeyStepUpResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def reader_passkey_step_up_verify(
    request: Request,  # noqa: ARG001
    payload: ReaderPasskeyStepUpVerify,
    current_reader: CurrentReader,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        await passkey_service.reader_finish_second_factor(
            db,
            current_reader,
            challenge_id=payload.challenge_id,
            credential=payload.credential,
        )
    except PasskeyError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired passkey verification") from exc
    return {"step_up_token": auth.create_reader_step_up_token(current_reader.id, current_reader.token_version or 0)}


@router.post("/login/passkey/options", response_model=ReaderPasskeyChallengeResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def reader_login_passkey_passwordless_options(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Issue a discoverable-credential assertion challenge (no email needed)."""
    try:
        challenge_id, options = await passkey_service.reader_begin_authentication(db)
    except PasskeyError as exc:
        raise _invalid_passkey_login() from exc
    return {"challenge_id": challenge_id, "options": options}


@router.post("/login/passkey/verify", response_model=ReaderLoginResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def reader_login_passkey_passwordless_verify(
    request: Request,  # noqa: ARG001
    payload: ReaderPasskeyLoginVerify,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Exchange a passwordless passkey assertion for a reader session.

    A passkey assertion requires user verification (PIN/biometric) plus
    possession of the private key, so it satisfies the second-factor gate even
    when the account also has TOTP or a passkey registered.
    """
    try:
        reader = await passkey_service.reader_finish_authentication(
            db,
            challenge_id=payload.challenge_id,
            credential=payload.credential,
        )
    except PasskeyError as exc:
        if exc.status_code == status.HTTP_403_FORBIDDEN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=exc.message,
            ) from exc
        raise _invalid_passkey_login() from exc
    return await reader_service.issue_reader_session(db, reader)


@router.post("/login/2fa/passkey/options", response_model=ReaderPasskeyChallengeResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def reader_login_passkey_options(
    request: Request,  # noqa: ARG001
    payload: ReaderPasskeyLogin2FAOptions,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Issue an assertion challenge for the reader named by a valid mfa_token."""
    reader = await auth.get_reader_for_2fa(payload.mfa_token, db, require_totp=False)
    if reader is None or not await passkey_service.reader_has_credentials(db, reader.id):
        raise _invalid_second_factor()
    try:
        challenge_id, options = await passkey_service.reader_begin_second_factor(db, reader)
    except PasskeyError as exc:
        raise _invalid_second_factor() from exc
    return {"challenge_id": challenge_id, "options": options}


@router.post("/login/2fa/passkey/verify", response_model=ReaderLoginResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def reader_login_passkey_verify(
    request: Request,  # noqa: ARG001
    payload: ReaderPasskeyLogin2FAVerify,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Exchange a valid mfa_token + passkey assertion for a reader session."""
    reader = await auth.get_reader_for_2fa(payload.mfa_token, db, require_totp=False)
    if reader is None:
        raise _invalid_second_factor()
    try:
        await passkey_service.reader_finish_second_factor(
            db,
            reader,
            challenge_id=payload.challenge_id,
            credential=payload.credential,
        )
    except PasskeyError as exc:
        raise _invalid_second_factor() from exc
    return await reader_service.issue_reader_session(db, reader)
