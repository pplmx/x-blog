"""Domain routes for the admin_account module."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.auth import get_current_admin, get_current_superuser
from app.core.database import get_db
from app.core.exceptions import value_error_status
from app.infra.limiter import (
    RATE_LIMIT_AUTH,
    RATE_LIMIT_WRITE,
)
from app.media.image_validation import MAX_SIZE
from app.routers._routing import admin_limit
from app.routers.admin_schemas import (
    AdminLogin2FA,
    AdminRecoveryCodesResponse,
    AdminTwoFactorDisable,
    AdminTwoFactorEnable,
    AdminTwoFactorEnableResponse,
    AdminTwoFactorSetupResponse,
    LoginResponse,
    UserCreate,
    UserResponse,
    UserUpdate,
)
from app.schemas import (
    AuthorBrief,
    IdInt,
)
from app.services import admin as admin_service
from app.services import audit as audit_service
from app.services import passkeys as passkey_service
from app.services import two_factor as two_factor_service

router = APIRouter(tags=["admin"])

# A valid bcrypt hash of a random throwaway password, at the same cost as a
# real user hash. When the username is unknown we still run bcrypt against this
# so the login endpoint's response *timing* does not reveal whether an admin
# username exists (unknown username must not short-circuit faster than a wrong
# password — same pattern as reader login in reader.py; security review).
_FAKE_ADMIN_BCRYPT_HASH = "$2b$12$XBZatT7WafoOwxH.viAlLOQs4HgUsxeuiq0UtLJe18syUEhvCq2Na"


@router.post("/login", response_model=LoginResponse)
@admin_limit(f"{RATE_LIMIT_AUTH}/minute")
async def login(
    request: Request,  # noqa: ARG001
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    # Reject NUL before it reaches the SQL bind: psycopg cannot bind a string
    # containing \x00 and raises (uncaught) -> 500 on a public login endpoint
    # The JSON bodies get this via NonNulStr; OAuth2PasswordRequestForm
    # is not a Pydantic model, so guard the form fields by hand. Rejecting the
    # *pair* keeps the "unknown vs wrong password" timing equalized once we're
    # past this cheap shape check (a NUL username can never be a real user).
    if "\x00" in form_data.username or "\x00" in form_data.password:
        raise HTTPException(status_code=422, detail="Invalid login")
    user = await admin_service.find_user_by_username(db, form_data.username)
    if not user:
        # Time the miss like a real verification so a known username is not
        # distinguishable from an unknown one by response latency.
        await auth.verify_password_async(form_data.password, _FAKE_ADMIN_BCRYPT_HASH)
        user = None
    if not user or not await auth.verify_password_async(form_data.password, user.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    passkey_available = await passkey_service.admin_has_credentials(db, user.id)
    if user.two_factor_enabled or passkey_available:
        return {
            "two_factor_required": True,
            "mfa_token": auth.create_admin_2fa_token(user.id, token_version=user.token_version or 0),
            "totp_available": bool(user.two_factor_enabled),
            "passkey_available": passkey_available,
        }
    return admin_service.build_admin_login_response(user)


@router.post("/login/2fa", response_model=LoginResponse)
@admin_limit(f"{RATE_LIMIT_AUTH}/minute")
async def login_2fa(
    request: Request,  # noqa: ARG001
    payload: AdminLogin2FA,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Exchange a short-lived 2FA challenge and a TOTP code for an admin token."""
    user = await auth.get_admin_for_2fa(payload.mfa_token, db)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not await two_factor_service.complete_second_factor_login(
        db, auth.User, user, payload.code, consume_totp_step=True
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return admin_service.build_admin_login_response(user)


@router.get("/me", response_model=UserResponse)
def get_current_user_profile(_current_user: Annotated[auth.User, Depends(get_current_admin)]):
    """Return the current admin's profile (id, username, role).

    Lets the frontend adapt the admin UI: editors (non-superuser role) must not
    see superuser-only sections (users/export).
    """
    return _current_user


@router.post("/me/2fa/setup", response_model=AdminTwoFactorSetupResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def setup_two_factor(
    request: Request,  # noqa: ARG001
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.setup_two_factor(db, current_user)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/me/2fa/enable", response_model=AdminTwoFactorEnableResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def enable_two_factor(
    request: Request,  # noqa: ARG001
    payload: AdminTwoFactorEnable,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        user, recovery_codes = await admin_service.enable_two_factor(
            db, current_user, payload.current_password, payload.code
        )
        return {"user": user, "recovery_codes": recovery_codes}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/me/2fa/disable", response_model=UserResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def disable_two_factor(
    request: Request,  # noqa: ARG001
    payload: AdminTwoFactorDisable,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return await admin_service.disable_two_factor(db, current_user, payload.current_password, payload.code)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/me/2fa/recovery-codes", response_model=AdminRecoveryCodesResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def regenerate_recovery_codes(
    request: Request,  # noqa: ARG001
    payload: AdminTwoFactorEnable,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_admin)],
):
    try:
        return {
            "recovery_codes": await admin_service.regenerate_recovery_codes(
                db, current_user, payload.current_password, payload.code
            )
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/users", response_model=UserResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def create_user(
    request: Request,  # noqa: ARG001
    user_data: UserCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    try:
        user = await admin_service.create_user(
            db,
            user_data.username,
            user_data.password,
            user_data.display_name,
            user_data.bio,
        )
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_ADMIN_USER_CREATE,
        f"admin user {user.username} (#{user.id})",
        {"user_id": user.id, "username": user.username, "role": user.role},
    )
    return user


@router.patch("/users/{user_id}", response_model=UserResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_user(
    request: Request,  # noqa: ARG001
    user_id: IdInt,
    user_data: UserUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    """Edit an admin user's public pen name, bio, and role (superuser).

    Without this the byline/bio feature would only work for users created after
    the fact — the seeded admin (or any pre-existing editor) could never gain
    a public identity. An explicit ``display_name: null`` clears the byline,
    an explicit ``bio: null`` clears the bio. Changing ``role`` keeps
    ``is_superuser`` consistent and is audited separately.
    """
    updates = user_data.model_dump(exclude_unset=True)
    target = await admin_service.get_user_by_id(db, user_id)
    previous_role = target.role if target is not None else None
    try:
        user = await admin_service.update_user(db, user_id, updates)
    except ValueError as e:
        raise HTTPException(status_code=value_error_status(e), detail=str(e)) from e
    role_changed = updates.get("role") is not None and previous_role != user.role
    action = audit_service.ACTION_ADMIN_USER_ROLE_CHANGE if role_changed else audit_service.ACTION_ADMIN_USER_UPDATE
    metadata: dict[str, object] = {
        "user_id": user.id,
        "username": user.username,
        "fields": sorted(updates.keys()),
    }
    if role_changed:
        metadata["previous_role"] = previous_role
        metadata["role"] = user.role
    await audit_service.record_audit_event(
        db,
        current_user,
        action,
        f"admin user {user.username} (#{user.id})",
        metadata,
    )
    return user


@router.post("/users/{user_id}/avatar", response_model=UserResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def upload_user_avatar(
    request: Request,  # noqa: ARG001
    user_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_superuser)],
    file: Annotated[UploadFile, File()],
):
    """Set an admin user's public profile picture (superuser).

    The face half of the writer identity surface (pen name + bio + avatar):
    whoever sets the pen name and bio (superuser-only PATCH /users/{id}) also
    sets the face. Same defense-in-depth validation as the reader avatar
    (content-type whitelist, size cap, magic bytes, full Pillow decode,
    never-larger re-encode that strips EXIF) via the shared
    app.media.image_validation (live in admin_service.upload_user_avatar). The login
    username is never exposed by any of this — avatar_url is a public /static
    URL only.
    """
    # Cap memory: read at most MAX_SIZE+1 bytes (an oversized body balloons
    # RAM if fully buffered). The size-limit rejection itself lives in
    # admin_service.upload_user_avatar (shared defense-in-depth), so the two
    # avatar surfaces stay aligned.
    contents = await file.read(MAX_SIZE + 1)
    try:
        user = await admin_service.upload_user_avatar(db, user_id, contents, file.content_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_ADMIN_USER_UPDATE,
        f"admin user {user.username} (#{user.id})",
        {"user_id": user.id, "username": user.username, "fields": ["avatar"]},
    )
    return user


@router.delete("/users/{user_id}/avatar", response_model=UserResponse)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def remove_user_avatar(
    request: Request,  # noqa: ARG001
    user_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    """Remove an admin user's public profile picture (stored file + DB row)."""
    try:
        user = await admin_service.remove_user_avatar(db, user_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_ADMIN_USER_UPDATE,
        f"admin user {user.username} (#{user.id})",
        {"user_id": user.id, "username": user.username, "fields": ["avatar"]},
    )
    return user


@router.get("/users", response_model=list[UserResponse])
async def list_users(
    db: Annotated[AsyncSession, Depends(get_db)], _current_user: Annotated[auth.User, Depends(get_current_superuser)]
):
    return await admin_service.list_users(db)


@router.get("/authors", response_model=list[AuthorBrief])
async def list_pennamed_authors(
    db: Annotated[AsyncSession, Depends(get_db)], _current_user: Annotated[auth.User, Depends(get_current_admin)]
):
    """The post editor's author picker.

    Every admin with a public pen name, so any editor can attribute a post
    they wrote to another public writer — deliberately NOT superuser-only like
    /users: an editor must be able to assign authors, and exposing pen names
    leaks nothing (they already appear on every byline). Admins without a pen
    name are excluded — they have no public identity to attribute to — and the
    login username never appears (admin login is no-oracle; /users stays
    superuser-only for the credential-adjacent surface).
    """
    return await admin_service.list_pennamed_authors(db)


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
@admin_limit(f"{RATE_LIMIT_WRITE}/minute")
async def delete_user(
    request: Request,  # noqa: ARG001
    user_id: IdInt,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[auth.User, Depends(get_current_superuser)],
):
    target = await admin_service.get_user_by_id(db, user_id)
    target_username = target.username if target is not None else None
    target_role = target.role if target is not None else None
    try:
        await admin_service.delete_user(db, current_user.id, user_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    await audit_service.record_audit_event(
        db,
        current_user,
        audit_service.ACTION_ADMIN_USER_DELETE,
        f"admin user {target_username or '#'} (#{user_id})",
        {"user_id": user_id, "username": target_username, "role": target_role},
    )
