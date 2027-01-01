"""Domain routes for the reader_account module."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.core.database import get_db
from app.infra.limiter import RATE_LIMIT_AUTH, RATE_LIMIT_REGISTER, RATE_LIMIT_WRITE
from app.media.image_validation import MAX_SIZE
from app.routers._routing import reader_limit
from app.routers.reader_schemas import (
    ReaderAccountDelete,
    ReaderEmailChangeConfirm,
    ReaderEmailChangeRequest,
    ReaderLogin,
    ReaderLogin2FA,
    ReaderPasswordChange,
    ReaderPasswordChangeResponse,
    ReaderPasswordResetConfirm,
    ReaderPasswordResetRequest,
    ReaderProfileUpdate,
    ReaderPushSubscriptionItem,
    ReaderPushSubscriptionListResponse,
    ReaderPushSubscriptionUpdate,
    ReaderRecoveryCodesResponse,
    ReaderRegister,
    ReaderTwoFactorEnableResponse,
    TwoFactorDisable,
    TwoFactorEnable,
    TwoFactorSetupResponse,
)
from app.schemas import (
    IdInt,
    MessageResponse,
    ReaderLoginResponse,
    ReaderProfile,
)
from app.services import passkeys as passkey_service
from app.services import reader as reader_service
from app.services import two_factor as two_factor_service
from app.services.avatar_storage import delete_avatar_file

router = APIRouter(tags=["reader"])

# Reader avatar storage lives in a dedicated static/avatars/ namespace, NOT the
# admin media library's static/uploads/: the admin media
# listing walks static/uploads/ only, so a reader's profile picture must not
# appear in or collide with the author's uploaded post images. Owned here and
# passed to the reader service so tests can point it at a temp dir.
AVATAR_DIR = Path(__file__).parent.parent.parent / "static" / "avatars"


def _reject_inactive(reader: auth.ReaderAccount) -> None:
    """Block a deactivated reader from signing in.

    The trust tier auto-approves verified readers' comments, so an
    operator-deactivated account must not be able to mint a fresh session at
    all — the 403 mirrors get_current_reader's rejection of their old tokens.
    """
    if reader.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account deactivated",
        )


@router.post("/register", response_model=ReaderLoginResponse, status_code=201)
@reader_limit(f"{RATE_LIMIT_REGISTER}/minute")
async def register(
    request: Request,  # noqa: ARG001
    payload: ReaderRegister,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a reader account and return a reader-scoped JWT (auto-login).

    Registration is rate-limited by a dedicated (stricter) per-IP bucket than
    login, since open signup is the classic spam/abuse surface.
    """
    try:
        reader = await reader_service.register_reader_account(
            db,
            email=payload.email,
            password=payload.password,
            display_name=payload.display_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return await reader_service.issue_reader_session(db, reader)


@router.post("/login", response_model=ReaderLoginResponse)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def login(
    request: Request,  # noqa: ARG001
    payload: ReaderLogin,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Authenticate a reader by email+password and return a reader-scoped JWT.

    A reader with TOTP 2FA enabled is NOT given an access
    token here: the first step only proves the password, so the response carries
    a short-lived single-purpose ``mfa_token`` (and ``two_factor_required``)
    that the second step (POST /login/2fa) exchanges for the real session.
    ``last_login_at`` is deliberately not bumped on the first step for 2FA
    readers — the account is only "logged in" once the code is proven.
    """
    reader = await reader_service.authenticate_reader(db, payload.email, payload.password)
    if reader is None:
        # Same detail string as admin login so the response doesn't reveal
        # whether an email exists.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    # Operator-deactivated accounts cannot sign in again.
    _reject_inactive(reader)
    totp_available = bool(reader.two_factor_enabled)
    passkey_available = await passkey_service.reader_has_credentials(db, reader.id)
    if totp_available or passkey_available:
        return {
            "two_factor_required": True,
            "mfa_token": auth.create_reader_2fa_token(reader.id, token_version=reader.token_version or 0),
            "totp_available": totp_available,
            "passkey_available": passkey_available,
        }
    return await reader_service.issue_reader_session(db, reader)


@router.post("/login/2fa", response_model=ReaderLoginResponse)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def login_2fa(
    request: Request,  # noqa: ARG001
    payload: ReaderLogin2FA,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Second step of a 2FA login: exchange a challenge token + TOTP code for a
    real reader session.

    ``mfa_token`` is honored only if POST /login issued it moments ago and it
    still matches the reader's current ``token_version``; ``code`` must be the
    Nth 6-digit authenticator code for the stored seed. Any failure (bogus/
    expired/stale challenge, wrong code) is one indistinguishable 401 — no
    oracle for which part failed, so an attacker learns nothing about whether
    the email or the code was wrong.
    """
    reader = await auth.get_reader_for_2fa(payload.mfa_token, db)
    # One INDISTINGUISHABLE 401 for every failure mode — a bogus/expired/stale
    # challenge AND a wrong code both land here with the same body, so an
    # attacker who stole an mfa_token learns nothing about whether it is still
    # live (security-review MEDIUM; the combined short-circuit also
    # means the code is only verified once a valid challenge names a reader).
    if reader is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not await two_factor_service.complete_second_factor_login(
        db, auth.ReaderAccount, reader, payload.code, consume_totp_step=True
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired login attempt",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await reader_service.issue_reader_session(db, reader)


@router.get("/me", response_model=ReaderProfile)
def me(_current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)]):
    """Return the authenticated reader's own profile."""
    return _current_reader


@router.patch("/me", response_model=ReaderProfile)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_my_profile(
    request: Request,  # noqa: ARG001
    payload: ReaderProfileUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update the reader's own profile (display_name, bio). Email changes are
    their own verified flow (/me/email/request + /me/email/confirm)."""
    return await reader_service.update_my_profile(db, current_reader, payload.model_dump(exclude_unset=True))


@router.post("/me/avatar", response_model=ReaderProfile)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def upload_my_avatar(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
    file: Annotated[UploadFile, File()],
):
    """Set the reader's profile picture (replaces any existing one).

    Same defense-in-depth validation as the admin image upload (content-type
    whitelist, size cap, magic bytes, full Pillow decode, never-larger re-encode
    that strips EXIF) — shared via app.media.image_validation so the two upload
    surfaces can't drift apart. The new avatar is written to
    static/avatars/ first, then the DB row is updated and any previous avatar
    file removed, so a failed write never leaves a dangling avatar_url.
    """
    # Cap memory: read at most MAX_SIZE+1 bytes and reject before an oversized
    # body balloons RAM (reading the whole stream first would buffer it all).
    contents = await file.read(MAX_SIZE + 1)
    try:
        current_reader = await reader_service.upload_my_avatar(
            db, current_reader, file.content_type, contents, AVATAR_DIR
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return current_reader


@router.delete("/me/avatar", response_model=ReaderProfile)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def remove_my_avatar(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove the reader's profile picture (stored file + DB row)."""
    return await reader_service.remove_my_avatar(db, current_reader, AVATAR_DIR)


@router.post("/me/2fa/recovery-codes", response_model=ReaderRecoveryCodesResponse)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def regenerate_recovery_codes(
    request: Request,  # noqa: ARG001
    payload: TwoFactorDisable,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    try:
        return {
            "recovery_codes": await reader_service.regenerate_recovery_codes(
                db, current_reader, payload.current_password, payload.code
            )
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/me/password", response_model=ReaderPasswordChangeResponse)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def change_my_password(
    request: Request,  # noqa: ARG001
    payload: ReaderPasswordChange,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Rotate the reader's password, revoking all other sessions.

    Verifies the current password (same timing-safe helper as login), then
    bumps ``token_version`` so every pre-change reader JWT is rejected, and
    returns a fresh token for this session. Rate-limited like login.
    """
    try:
        current_reader, access_token = await reader_service.change_my_password(
            db,
            current_reader,
            payload.current_password,
            payload.new_password,
            code=payload.code,
            step_up_token=payload.step_up_token,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return reader_service.build_reader_login_response(current_reader, access_token)


@router.post("/me/2fa/setup", response_model=TwoFactorSetupResponse)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def setup_two_factor(
    request: Request,  # noqa: ARG001
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Generate fresh TOTP enrollment material.

    Returns a new base32 secret + an otpauth:// provisioning URI (for an
    authenticator QR or manual entry). Nothing is ENABLED yet — the reader must
    prove possession via /me/2fa/enable. A repeat call before enabling simply
    generates a fresh secret (the previous enrollment is discarded); once
    enabled the secret is never re-exposed and this endpoint 409s.
    """
    try:
        return await reader_service.setup_two_factor(db, current_reader)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/me/2fa/enable", response_model=ReaderTwoFactorEnableResponse)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def enable_two_factor(
    request: Request,  # noqa: ARG001
    payload: TwoFactorEnable,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Prove the account AND the authenticator, then turn 2FA on.

    The current password is verified first (a session alone must not be able to
    enroll a factor the owner can't remove — security review MEDIUM),
    then the single code must match the stored seed. Either failure is a flat
    400 with no hint of which half was wrong. Once enabled, POST /login starts
    returning an mfa_token instead of an access token. Existing sessions stay
    valid — enabling a second factor does not log the reader out.
    """
    try:
        reader, recovery_codes = await reader_service.enable_two_factor(
            db, current_reader, payload.current_password, payload.code
        )
        return {"reader": reader, "recovery_codes": recovery_codes}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/me/2fa/disable", response_model=ReaderProfile)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def disable_two_factor(
    request: Request,  # noqa: ARG001
    payload: TwoFactorDisable,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Turn 2FA back off — only with the current password AND a valid code.

    Both are required so neither a stolen session alone nor a stolen password
    alone can silently drop the second factor. On success the seed is cleared,
    so enrollment must restart from /me/2fa/setup.
    """
    try:
        return await reader_service.disable_two_factor(db, current_reader, payload.current_password, payload.code)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/me/email/request", response_model=MessageResponse, status_code=202)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def request_email_change(
    request: Request,  # noqa: ARG001
    payload: ReaderEmailChangeRequest,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Start an email change: prove the account, then email a link to the NEW
    address.

    This is the authenticated half: the requester must prove
    control of the account via the current password (401 otherwise) and the NEW
    address is proven by the emailed verification link. Not an existence oracle
    — the endpoint is behind ``get_current_reader``, so it is never anonymously
    reachable. A new address already used by another account is 409 (mirroring
    register). SMTP unconfigured / send failed is a 503 (a change without the
    verification mail cannot complete), and nothing is persisted then. A repeat
    request replaces the previous pending change (single active flow).
    """
    try:
        return await reader_service.request_email_change(
            db,
            current_reader,
            payload.current_password,
            payload.new_email,
            code=payload.code,
            step_up_token=payload.step_up_token,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/me/email/confirm", response_model=ReaderLoginResponse)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def confirm_email_change(
    request: Request,  # noqa: ARG001
    payload: ReaderEmailChangeConfirm,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Redeem the emailed verification token: swap the reader's login email.

    No auth — the emailed link IS the credential. One-time: the pending state
    is cleared on success, so a second click finds nothing and answers 400,
    indistinguishable from an invalid/expired link (mirroring password-reset
    confirm). On success the email is swapped, ``token_version`` is bumped
    (revoking every pre-change session, mirroring password change) and a
    fresh auto-login session is returned. If the target address was taken by
    another account while the link sat pending, the stale change is cleared and
    confirm answers 409 (the reader re-requests the change).

    The redeem itself is an atomic conditional UPDATE (WHERE the stored token
    is still the one presented), so concurrent confirms of the same link and a
    confirm racing a re-request cannot both win: the loser's UPDATE matches no
    row and answers 400 like any spent link. A target registered in the few
    microseconds after the occupied check trips the unique email index, which
    is caught and surfaced as the business 409 (register uses the same
    IntegrityError -> conflict pattern) instead of a 500.
    """
    try:
        reader, access_token = await reader_service.confirm_email_change(db, payload.token)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return reader_service.build_reader_login_response(
        reader,
        access_token,
        two_factor_required=access_token is None,
    )


@router.post("/password-reset/request", response_model=MessageResponse, status_code=202)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def request_password_reset(
    request: Request,  # noqa: ARG001
    payload: ReaderPasswordResetRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Email a password-reset link, without revealing whether the address exists.

    Always returns the same 202 whether or not ``email`` maps to an account, so
    the endpoint is not an account-existence oracle (the generic-response
    outcome wanted for register). The only non-202s are
    infrastructure 503s (SMTP unconfigured / send failed), which carry no
    account information either. A reset email is only sent to active accounts;
    a deactivated reader gets the same generic 202 with no mail, so a reset link
    can never be used to probe moderation state. Rate-limited like login.
    """
    try:
        return await reader_service.request_password_reset(db, payload.email)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/password-reset/confirm", response_model=ReaderPasswordChangeResponse)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def confirm_password_reset(
    request: Request,  # noqa: ARG001
    payload: ReaderPasswordResetConfirm,
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Redeem a reset token: set a new password and revoke every session.

    A non-2FA reader is auto-logged-in; a 2FA-enabled reader gets no access
    token and must complete the normal password + TOTP login step. The reset
    itself bumps ``token_version``, invalidating every old reader JWT and the
    used reset token.
    """
    try:
        reader, access_token = await reader_service.confirm_password_reset(db, payload.token, payload.new_password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return reader_service.build_reader_login_response(
        reader,
        access_token,
        two_factor_required=access_token is None,
    )


@router.delete("/me/account", status_code=204)
@reader_limit(f"{RATE_LIMIT_AUTH}/minute")
async def delete_my_account(
    request: Request,  # noqa: ARG001
    payload: ReaderAccountDelete,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Permanently delete the reader's own account.

    Requires the current password (timing-safe, same helper as login/change).
    On success the account is removed, their cloud bookmarks/subscriptions are
    deleted, and their past comments are anonymized (identity detached, comment
    kept public). A wrong password is a 401; the response is 204 and the caller
    is now logged out (the account no longer resolves).
    """
    if not await auth.verify_password_async(payload.password, current_reader.password):
        raise HTTPException(status_code=401, detail="Incorrect current password")
    if current_reader.two_factor_enabled:
        if not payload.code or not await two_factor_service.complete_second_factor_login(
            db,
            auth.ReaderAccount,
            current_reader,
            payload.code,
        ):
            raise HTTPException(status_code=401, detail="Invalid authentication code")
    elif await passkey_service.reader_has_credentials(db, current_reader.id) and not (
        payload.step_up_token and auth.verify_reader_step_up_token(payload.step_up_token, current_reader)
    ):
        raise HTTPException(status_code=401, detail="Passkey verification required")
    # Grab the avatar URL before the row dies (the repository commits the
    # DELETE, after which a lazy refresh of the account object would throw).
    avatar_url = current_reader.avatar_url
    try:
        deleted = await reader_service.delete_reader_account(db, current_reader.id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not deleted:
        raise HTTPException(status_code=404, detail="Account not found")
    # The account row is gone; its avatar file (a reader-private upload) goes
    # too — the service only reaps DB rows (was added after the last
    # deletion deep-dive, so the file would otherwise linger after delete).
    await run_in_threadpool(delete_avatar_file, AVATAR_DIR, avatar_url)
    return None


@router.get("/me/push-subscriptions", response_model=ReaderPushSubscriptionListResponse)
async def list_my_push_subscriptions(
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """The reader's push subscriptions bound to their account (device view).

    Lets a reader see which browsers/devices currently receive their
    notifications and revoke any they no longer control. Only rows bound to
    this reader (binds subscriptions at /api/push/subscribe)."""
    subs = await reader_service.list_reader_push_subscriptions(db, current_reader.id)
    return ReaderPushSubscriptionListResponse(
        items=[
            ReaderPushSubscriptionItem(
                id=s.id,
                endpoint=s.endpoint,
                created_at=s.created_at,
                want_new_posts=s.want_new_posts,
                new_post_category_id=s.new_post_category_id,
            )
            for s in subs
        ],
        total=len(subs),
    )


@router.patch("/me/push-subscriptions/{subscription_id}", response_model=ReaderPushSubscriptionItem)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def update_my_push_subscription_prefs(
    request: Request,  # noqa: ARG001
    subscription_id: IdInt,
    payload: ReaderPushSubscriptionUpdate,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update the new-post notification prefs on one of the reader's devices.

    Lets a reader follow a category (or all new posts) from their account
    settings, per browser/device. Scoped to the caller: another reader's or an
    unknown id is a 404 so subscription ids are not enumerable. An unknown
    category id is a 422 (the fan-out matches on it, so it must exist).

    """
    sub = await reader_service.get_reader_push_subscription(db, current_reader.id, subscription_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Push subscription not found")
    if (
        payload.new_post_category_id is not None
        and (await reader_service.get_category(db, payload.new_post_category_id)) is None
    ):
        raise HTTPException(status_code=422, detail="Unknown new_post_category_id")
    fields_set = payload.model_fields_set
    sub = await reader_service.update_reader_push_subscription_prefs(
        db,
        sub,
        want_new_posts=payload.want_new_posts if "want_new_posts" in fields_set else None,
        new_post_category_id=payload.new_post_category_id,
        category_provided="new_post_category_id" in fields_set,
    )
    return ReaderPushSubscriptionItem(
        id=sub.id,
        endpoint=sub.endpoint,
        created_at=sub.created_at,
        want_new_posts=sub.want_new_posts,
        new_post_category_id=sub.new_post_category_id,
    )


@router.delete("/me/push-subscriptions/{subscription_id}", status_code=204)
@reader_limit(f"{RATE_LIMIT_WRITE}/minute")
async def revoke_my_push_subscription(
    request: Request,  # noqa: ARG001
    subscription_id: IdInt,
    current_reader: Annotated[auth.ReaderAccount, Depends(auth.get_current_reader)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Revoke one of the reader's push subscriptions (204).

    Scoped to the caller: another reader's or an unknown id is a 404 so
    subscription ids are not enumerable. The browser keeps its local
    subscription; it simply stops receiving this account's notifications."""
    if not await reader_service.revoke_reader_push_subscription(db, current_reader.id, subscription_id):
        raise HTTPException(status_code=404, detail="Subscription not found")
    return None
