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
from app.services import audit as audit_service
from app.services import passkeys as passkey_service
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


@router.get("", response_model=list[PasskeyCredentialView])
async def list_passkeys(
    current_user: CurrentAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    rows = await passkey_service.list_credentials(db, current_user.id)
    return [PasskeyCredentialView.from_credential(row) for row in rows]


@router.post("/register/options", response_model=PasskeyChallengeResponse)
@limiter.limit(f"{RATE_LIMIT_WRITE}/minute")
async def register_options(
    request: Request,  # noqa: ARG001
    current_user: CurrentAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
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
    current_user: CurrentAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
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
    access_token = auth.create_access_token(data={"sub": user.id}, token_version=user.token_version or 0)
    return {"access_token": access_token, "token_type": "bearer"}
