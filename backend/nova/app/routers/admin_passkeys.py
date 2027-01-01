"""Admin passkey endpoints: registration, passwordless login, management."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_AUTH, RATE_LIMIT_WRITE, limiter
from app.schemas import IdInt, NonNulStr
from app.services import admin as admin_service
from app.services import audit as audit_service
from app.services import passkeys as passkey_service
from app.services import two_factor as two_factor_service
from app.services.passkeys import PasskeyError

router = APIRouter(prefix="/api/admin/passkeys", tags=["admin-passkeys"])

CurrentAdmin = Annotated[auth.User, Depends(auth.get_current_admin)]


class PasskeyChallengeResponse(BaseModel):
    challenge_id: str
    options: dict[str, Any]


class PasskeyCredentialView(BaseModel):
    id: int
    name: str
    created_at: datetime
    last_used_at: datetime | None = None
    transports: list[str] = []

    @classmethod
    def from_credential(cls, row: models.AdminPasskeyCredential) -> PasskeyCredentialView:
        transports = [item for item in (row.transports or "").split(",") if item]
        return cls(
            id=row.id,
            name=row.name,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
            transports=transports,
        )


class AdminPasskeyRegistrationOptionsRequest(BaseModel):
    """Step-up proof required before minting a passkey enrollment challenge.

    Password is always required. If the admin has TOTP enabled, ``code`` must
    also carry a live TOTP or single-use recovery code (consumed atomically).
    Passkey-only admins must instead present a short-lived step-up token.
    """

    current_password: str = Field(min_length=1, max_length=72)
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)] | None = None
    step_up_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)] | None = None


class AdminPasskeyDeleteRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=72)
    code: Annotated[NonNulStr, Field(min_length=6, max_length=64)] | None = None
    step_up_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)] | None = None


class AdminPasskeyStepUpVerify(BaseModel):
    challenge_id: Annotated[NonNulStr, Field(min_length=1, max_length=128)]
    credential: dict[str, Any]


class AdminPasskeyStepUpResponse(BaseModel):
    step_up_token: str


class PasskeyRegistrationVerify(BaseModel):
    challenge_id: Annotated[NonNulStr, Field(min_length=1, max_length=128)]
    name: Annotated[str, Field(min_length=1, max_length=100)]
    credential: dict[str, Any]

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class PasskeyLoginVerify(BaseModel):
    challenge_id: Annotated[NonNulStr, Field(min_length=1, max_length=128)]
    credential: dict[str, Any]


class PasskeyLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class AdminPasskeyLogin2FAOptions(BaseModel):
    mfa_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)]


class AdminPasskeyLogin2FAVerify(BaseModel):
    mfa_token: Annotated[NonNulStr, Field(min_length=1, max_length=2048)]
    challenge_id: Annotated[NonNulStr, Field(min_length=1, max_length=128)]
    credential: dict[str, Any]


@router.get("", response_model=list[PasskeyCredentialView])
async def list_passkeys(
    current_user: CurrentAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    rows = await passkey_service.list_credentials(db, current_user.id)
    return [PasskeyCredentialView.from_credential(row) for row in rows]


async def _require_admin_step_up(
    db: AsyncSession,
    current_user: auth.User,
    current_password: str,
    code: str | None,
    step_up_token: str | None = None,
) -> None:
    """Require fresh credential proof for persistent passkey management.

    A stolen admin JWT alone must not be able to enroll a passkey that survives
    password rotation. Password is always required; TOTP-enabled admins must
    also present a valid second-factor/recovery code, while passkey-only admins
    must present a fresh passkey step-up token when credentials already exist.
    """
    if not await auth.verify_password_async(current_password, current_user.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect current password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if current_user.two_factor_enabled:
        if not code or not await two_factor_service.complete_second_factor_login(db, auth.User, current_user, code):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication code",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return
    if await passkey_service.admin_has_credentials(db, current_user.id) and not (
        step_up_token and auth.verify_admin_step_up_token(step_up_token, current_user)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Passkey verification required",
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.post("/register/options", response_model=PasskeyChallengeResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def register_options(
    request: Request,  # noqa: ARG001
    payload: AdminPasskeyRegistrationOptionsRequest,
    current_user: CurrentAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await _require_admin_step_up(db, current_user, payload.current_password, payload.code, payload.step_up_token)
    try:
        challenge_id, options = await passkey_service.begin_registration(db, current_user)
    except PasskeyError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {"challenge_id": challenge_id, "options": options}


@router.post("/register/verify", response_model=PasskeyCredentialView, status_code=status.HTTP_201_CREATED)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def register_verify(
    request: Request,  # noqa: ARG001
    payload: PasskeyRegistrationVerify,
    current_user: CurrentAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        row = await passkey_service.finish_registration(
            db,
            current_user,
            challenge_id=payload.challenge_id,
            name=payload.name,
            credential=payload.credential,
        )
    except PasskeyError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_ADMIN_PASSKEY_REGISTER,
        f"passkey {row.name} (#{row.id})",
        {"passkey_id": row.id, "name": row.name},
    )
    return PasskeyCredentialView.from_credential(row)


@router.delete("/{passkey_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_passkey(
    request: Request,  # noqa: ARG001
    passkey_id: IdInt,
    payload: AdminPasskeyDeleteRequest,
    current_user: CurrentAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await _require_admin_step_up(db, current_user, payload.current_password, payload.code, payload.step_up_token)
    row = await passkey_service.delete_credential(db, current_user.id, passkey_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Passkey not found")
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_ADMIN_PASSKEY_DELETE,
        f"passkey {row.name} (#{row.id})",
        {"passkey_id": row.id, "name": row.name},
    )


@router.post("/step-up/options", response_model=PasskeyChallengeResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def step_up_options(
    request: Request,  # noqa: ARG001
    current_user: CurrentAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    if not await passkey_service.admin_has_credentials(db, current_user.id):
        raise HTTPException(status_code=400, detail="No passkey registered")
    try:
        challenge_id, options = await passkey_service.admin_begin_step_up(db, current_user)
    except PasskeyError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {"challenge_id": challenge_id, "options": options}


@router.post("/step-up/verify", response_model=AdminPasskeyStepUpResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def step_up_verify(
    request: Request,  # noqa: ARG001
    payload: AdminPasskeyStepUpVerify,
    current_user: CurrentAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        await passkey_service.admin_finish_step_up(
            db,
            current_user,
            challenge_id=payload.challenge_id,
            credential=payload.credential,
        )
    except PasskeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired passkey verification",
        ) from exc
    return {"step_up_token": auth.create_admin_step_up_token(current_user.id, current_user.token_version or 0)}


@router.post("/login/2fa/options", response_model=PasskeyChallengeResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def login_2fa_options(
    request: Request,  # noqa: ARG001
    payload: AdminPasskeyLogin2FAOptions,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    user = await auth.get_admin_for_2fa(payload.mfa_token, db, require_totp=False)
    if user is None or not await passkey_service.admin_has_credentials(db, user.id):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
        )
    try:
        challenge_id, options = await passkey_service.admin_begin_second_factor(db, user)
    except PasskeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
        ) from exc
    return {"challenge_id": challenge_id, "options": options}


@router.post("/login/2fa/verify", response_model=PasskeyLoginResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def login_2fa_verify(
    request: Request,  # noqa: ARG001
    payload: AdminPasskeyLogin2FAVerify,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    user = await auth.get_admin_for_2fa(payload.mfa_token, db, require_totp=False)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
        )
    try:
        await passkey_service.admin_finish_second_factor(
            db,
            user,
            challenge_id=payload.challenge_id,
            credential=payload.credential,
        )
    except PasskeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
        ) from exc
    return admin_service.build_admin_login_response(user)


@router.post("/login/options", response_model=PasskeyChallengeResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def login_options(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        challenge_id, options = await passkey_service.begin_authentication(db)
    except PasskeyError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {"challenge_id": challenge_id, "options": options}


@router.post("/login/verify", response_model=PasskeyLoginResponse)
@limiter.limit(f"{RATE_LIMIT_AUTH}/minute")
async def login_verify(
    request: Request,  # noqa: ARG001
    payload: PasskeyLoginVerify,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        user = await passkey_service.finish_authentication(
            db,
            challenge_id=payload.challenge_id,
            credential=payload.credential,
        )
    except PasskeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired passkey login",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    return admin_service.build_admin_login_response(user)
