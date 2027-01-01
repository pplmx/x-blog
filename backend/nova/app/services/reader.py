"""
Reader service: reader account, bookmarks, follows, history, notifications,
comments, series/tag/category follows -- the aggregate reader domain.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from secrets import token_urlsafe
from typing import Any, cast

from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app import auth, models, schemas
from app.core.exceptions import AppException, ErrorCode
from app.infra import emailer
from app.infra.cache import clear_feeds_cache
from app.middleware.logging import get_logger
from app.repositories._base import (
    effective_publish_ts,
    is_publicly_visible,
    public_post_clause,
    utc_now_naive,
)
from app.repositories.bookmarks import (
    add_reader_bookmark,
    add_reader_post_like,
    clear_reader_bookmarks,
    create_bookmark_folder,
    delete_bookmark_folder,
    get_bookmark_folder,
    get_bookmark_folder_by_id,
    list_public_bookmark_folders,
    list_reader_bookmark_folders,
    list_reader_bookmarks,
    list_reader_post_likes,
    list_reader_public_bookmarks,
    remove_reader_bookmark,
    remove_reader_post_like,
    rename_bookmark_folder,
    set_bookmark_folder,
    set_bookmark_folder_visibility,
    set_reader_bookmark_done,
)
from app.repositories.categories import (
    get_category,
)
from app.repositories.comments import (
    approve_comment,
    delete_reader_comment,
    get_reader_comments,
    list_reader_participated_discussions,
    list_reader_public_comments,
    update_reader_comment,
)
from app.repositories.follows import (
    add_author_follow,
    add_category_follow,
    add_reader_block,
    add_reader_follow,
    add_series_follow,
    add_tag_follow,
    count_reader_followers,
    follows_feed_posts,
    follows_reader_updates,
    get_reader_block,
    is_following_reader,
    list_reader_author_follows,
    list_reader_blocks,
    list_reader_category_follows,
    list_reader_follows,
    list_reader_series_follows,
    list_reader_tag_follows,
    remove_author_follow,
    remove_category_follow,
    remove_reader_block,
    remove_reader_follow,
    remove_series_follow,
    remove_tag_follow,
    set_author_follow_notify,
    set_category_follow_notify,
    set_series_follow_notify,
    set_tag_follow_notify,
)
from app.repositories.highlights import (
    add_reader_highlight,
    delete_reader_highlight,
    get_public_reader_highlight,
    list_reader_highlights,
    update_reader_highlight,
)
from app.repositories.notifications import (
    clear_read_reader_notifications,
    delete_reader_notification,
    get_reader_notification_prefs,
    list_reader_notifications,
    mark_all_reader_notifications_read,
    mark_reader_notification_read,
    set_reader_digest_language,
    set_reader_locale,
    set_reader_notification_kind,
    suggest_mention_readers,
    unread_notification_count,
)
from app.repositories.notifications import (
    maybe_notify_due_scheduled_posts_throttled as maybe_notify_due_scheduled_posts,
)
from app.repositories.reader import (
    delete_reader_account,
    get_reader_public_profile,
    mark_follows_feed_seen,
)
from app.repositories.reading_history import (
    clear_reader_history,
    export_reader_data,
    get_reading_history,
    import_reader_history,
    list_reader_history,
    list_reader_in_progress,
    reader_followed_series_progress,
    reader_history_insights,
    reader_history_stats,
    reader_month_review,
    reader_series_progress,
    reader_year_review,
    recommend_posts,
    record_reading_history,
)
from app.repositories.saved_searches import (
    create_reader_saved_search,
    delete_reader_saved_search,
    list_reader_saved_searches,
    set_reader_saved_search_notify,
)
from app.repositories.series import (
    get_series,
    get_series_by_slug,
)
from app.repositories.settings import (
    boolean_setting,
)
from app.repositories.subscriptions import (
    list_reader_comment_subscriptions,
)
from app.repositories.tags import (
    get_tag,
)
from app.services import avatar_storage, two_factor
from app.services import passkeys as passkey_service

logger = get_logger(__name__)

#: Time-to-live of an email-change verification link (mirrors the password-reset
#: window: long enough to reach the new inbox, short enough to expire stale
#: links). The pending change is cleared when it lapses.
EMAIL_CHANGE_TTL_MINUTES = 60


def _create_reader_token(reader: auth.ReaderAccount) -> str:
    return auth.create_reader_token({"sub": reader.id}, token_version=reader.token_version or 0)


def build_reader_login_response(
    reader: auth.ReaderAccount,
    access_token: str | None,
    *,
    two_factor_required: bool = False,
) -> dict:
    """Serialize the reader-session payload shared by login and token flows."""
    return {
        "access_token": access_token,
        "token_type": "bearer" if access_token else None,
        "reader": schemas.ReaderProfile.model_validate(reader),
        "two_factor_required": two_factor_required,
    }


async def issue_reader_session(db: AsyncSession, reader: auth.ReaderAccount) -> dict:
    """Record a successful login, mint a reader JWT, and build its response."""
    reader.last_login_at = utc_now_naive()
    await db.commit()
    return build_reader_login_response(reader, _create_reader_token(reader))


async def register_reader_account(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    display_name: str | None,
) -> auth.ReaderAccount:
    """Insert a normalized reader account; ValueError on duplicate email."""
    reader = auth.ReaderAccount(
        email=email.lower().strip(),
        password=await auth.get_password_hash_async(password),
        display_name=display_name,
        token_version=auth.new_token_version(),
    )
    db.add(reader)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("Email already registered") from exc
    await db.refresh(reader)
    return reader


# Reader avatar storage lives in a dedicated static/avatars/ namespace, NOT the
# admin media library's static/uploads/: the admin media
# listing walks static/uploads/ only, so a reader's profile picture must not
# appear in or collide with the author's uploaded post images. The directory
# itself is owned by the router (which passes it to these functions); the
# shared avatar_storage pipeline owns validation, filename whitelist, and
# best-effort cleanup.
async def update_my_profile(
    db: AsyncSession,
    current_reader: auth.ReaderAccount,
    updates: dict,
) -> auth.ReaderAccount:
    """Update the reader's own profile (display_name, bio, public-likes opt-in).

    ``updates`` is the payload's ``model_dump(exclude_unset=True)`` so the
    bio/public flags follow the exclude_unset contract: only explicitly-present
    keys are applied. Email changes are their own verified flow
    (/me/email/request + /me/email/confirm).
    """
    # `None` = no update (explicit null must NOT clear the name);
    # only a non-null explicit value is applied. bio / public flags may clear.
    if updates.get("display_name") is not None:
        current_reader.display_name = updates["display_name"]
    if "bio" in updates:
        current_reader.bio = updates["bio"]
    if "public_likes" in updates:
        current_reader.public_likes = bool(updates["public_likes"])
    if "public_bookmarks" in updates:
        current_reader.public_bookmarks = bool(updates["public_bookmarks"])
    await db.commit()
    await db.refresh(current_reader)
    clear_feeds_cache()
    return current_reader


async def upload_my_avatar(
    db: AsyncSession,
    current_reader: auth.ReaderAccount,
    content_type: str | None,
    contents: bytes,
    avatar_dir: Path,
) -> auth.ReaderAccount:
    """Set the reader's profile picture (replaces any existing one).

    Validation, storage, and cleanup use the shared avatar_storage pipeline
    (content-type whitelist, size cap, magic bytes, full Pillow decode,
    never-larger re-encode that strips EXIF) so reader and author avatar
    surfaces cannot drift apart. The new avatar is written first, then the DB
    row is updated and any previous avatar file removed, so a failed write
    never leaves a dangling avatar_url.
    """
    contents = await run_in_threadpool(avatar_storage.validate_and_optimize_avatar, content_type, contents)
    avatar_url = await run_in_threadpool(avatar_storage.write_avatar_file, avatar_dir, content_type, contents)
    previous = current_reader.avatar_url
    current_reader.avatar_url = avatar_url
    await db.commit()
    await db.refresh(current_reader)
    await run_in_threadpool(avatar_storage.delete_avatar_file, avatar_dir, previous)
    clear_feeds_cache()
    return current_reader


async def remove_my_avatar(
    db: AsyncSession,
    current_reader: auth.ReaderAccount,
    avatar_dir: Path,
) -> auth.ReaderAccount:
    """Remove the reader's profile picture (stored file + DB row)."""
    previous = current_reader.avatar_url
    if previous:
        current_reader.avatar_url = None
        await db.commit()
        await db.refresh(current_reader)
        await run_in_threadpool(avatar_storage.delete_avatar_file, avatar_dir, previous)
        clear_feeds_cache()
    return current_reader


async def _require_reader_sensitive_step_up(
    db: AsyncSession,
    reader: auth.ReaderAccount,
    *,
    code: str | None,
    step_up_token: str | None,
) -> None:
    if reader.two_factor_enabled:
        if not code or not await two_factor.complete_second_factor_login(db, auth.ReaderAccount, reader, code):
            raise AppException(ErrorCode.UNAUTHORIZED, "Invalid authentication code", status_code=401)
        return
    if await passkey_service.reader_has_credentials(db, reader.id) and not (
        step_up_token and auth.verify_reader_step_up_token(step_up_token, reader)
    ):
        raise AppException(ErrorCode.UNAUTHORIZED, "Passkey verification required", status_code=401)


async def change_my_password(
    db: AsyncSession,
    current_reader: auth.ReaderAccount,
    current_password: str,
    new_password: str,
    *,
    code: str | None = None,
    step_up_token: str | None = None,
) -> tuple[auth.ReaderAccount, str]:
    """Rotate the reader's password, revoking all other sessions.

    Verifies the current password (same timing-safe helper as login), then
    bumps ``token_version`` so every pre-change reader JWT is rejected, and
    returns a fresh token (with the updated reader) for this session. Raises
    ``AppException``(401) when the current password is wrong.
    """
    if not await auth.verify_password_async(current_password, current_reader.password):
        raise AppException(ErrorCode.UNAUTHORIZED, "Incorrect current password", status_code=401)
    await _require_reader_sensitive_step_up(db, current_reader, code=code, step_up_token=step_up_token)
    expected_version = current_reader.token_version or 0
    new_password_hash = await auth.get_password_hash_async(new_password)
    # Compare-and-swap the credential epoch: two concurrent password changes
    # (both proving the old password) must not both succeed and mint tokens
    # for the same epoch. The loser's token is not issued.
    rotated = cast(
        CursorResult[Any],
        await db.execute(
            update(auth.ReaderAccount)
            .where(
                auth.ReaderAccount.id == current_reader.id,
                func.coalesce(auth.ReaderAccount.token_version, 0) == expected_version,
            )
            .values(
                password=new_password_hash,
                token_version=expected_version + 1,
                # Password rotation invalidates an unconfirmed email-change link
                # issued against the previous password epoch.
                email_change_token=None,
                email_change_pending=None,
                email_change_requested_at=None,
            )
            .execution_options(synchronize_session=False)
        ),
    )
    if not rotated.rowcount:
        raise AppException(
            ErrorCode.UNAUTHORIZED,
            "Password was changed concurrently; please sign in again",
            status_code=401,
        )
    # Mirrors admin password rotation: a stolen session that enrolled a
    # passkey must not keep a persistent passwordless login after the change.
    await db.execute(
        delete(models.ReaderPasskeyCredential).where(models.ReaderPasskeyCredential.reader_id == current_reader.id)
    )
    await db.execute(
        delete(models.ReaderPasskeyChallenge).where(models.ReaderPasskeyChallenge.reader_id == current_reader.id)
    )
    await db.commit()
    await db.refresh(current_reader)

    return current_reader, _create_reader_token(current_reader)


async def setup_two_factor(
    db: AsyncSession,
    current_reader: auth.ReaderAccount,
) -> dict[str, str]:
    """Generate fresh TOTP enrollment material for the reader."""
    return await two_factor.setup_totp(
        db,
        current_reader,
        model=auth.ReaderAccount,
        uri_name=current_reader.email,
        issuer_name="X-Blog",
    )


async def enable_two_factor(
    db: AsyncSession,
    current_reader: auth.ReaderAccount,
    current_password: str,
    code: str,
) -> tuple[auth.ReaderAccount, list[str]]:
    """Prove password + live code, enable 2FA, and issue recovery codes."""
    return await two_factor.enable_totp(
        db,
        current_reader,
        model=auth.ReaderAccount,
        current_password=current_password,
        code=code,
        password_error="Incorrect current password",
    )


async def disable_two_factor(
    db: AsyncSession,
    current_reader: auth.ReaderAccount,
    current_password: str,
    code: str,
) -> auth.ReaderAccount:
    """Turn 2FA off only with the current password AND a valid code."""
    return await two_factor.disable_totp(
        db,
        current_reader,
        model=auth.ReaderAccount,
        current_password=current_password,
        code=code,
        password_error="Incorrect current password",
    )


async def regenerate_recovery_codes(
    db: AsyncSession,
    current_reader: auth.ReaderAccount,
    current_password: str,
    code: str,
) -> list[str]:
    """Replace recovery codes after proving the password and second factor."""
    return await two_factor.regenerate_recovery_codes_totp(
        db,
        current_reader,
        model=auth.ReaderAccount,
        current_password=current_password,
        code=code,
        password_error="Incorrect current password",
    )


async def _clear_pending_email_change_token(
    db: AsyncSession,
    reader_id: int,
    token: str,
) -> None:
    """Clear pending email-change state only if ``token`` is still current.

    Request A's SMTP failure or an old confirm's expired/occupied cleanup must
    never wipe a newer pending change (request B) that replaced A's token while
    A was awaiting the mailer / between check and cleanup.
    """
    await db.execute(
        update(auth.ReaderAccount)
        .where(
            auth.ReaderAccount.id == reader_id,
            auth.ReaderAccount.email_change_token == token,
        )
        .values(
            email_change_token=None,
            email_change_pending=None,
            email_change_requested_at=None,
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()


async def request_email_change(
    db: AsyncSession,
    current_reader: auth.ReaderAccount,
    current_password: str,
    new_email: str,
    *,
    code: str | None = None,
    step_up_token: str | None = None,
) -> dict[str, str]:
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
    if not await auth.verify_password_async(current_password, current_reader.password):
        raise AppException(ErrorCode.UNAUTHORIZED, "Incorrect current password", status_code=401)
    await _require_reader_sensitive_step_up(db, current_reader, code=code, step_up_token=step_up_token)
    new_email = new_email.strip().lower()
    if new_email == current_reader.email:
        raise ValueError("New email must differ from the current email")
    occupied = (
        await db.execute(
            select(auth.ReaderAccount).where(
                func.lower(auth.ReaderAccount.email) == new_email,
                auth.ReaderAccount.id != current_reader.id,
            )
        )
    ).scalar_one_or_none()
    if occupied is not None:
        raise AppException(
            ErrorCode.DUPLICATE_NAME,
            "That email is already in use by another account",
            status_code=409,
        )
    if not emailer.is_email_configured():
        raise AppException(
            ErrorCode.SERVICE_UNAVAILABLE, "Email service is not configured on this server", status_code=503
        )

    token = token_urlsafe(32)
    expected_version = current_reader.token_version or 0
    staged = cast(
        CursorResult[Any],
        await db.execute(
            update(auth.ReaderAccount)
            .where(
                auth.ReaderAccount.id == current_reader.id,
                func.coalesce(auth.ReaderAccount.token_version, 0) == expected_version,
            )
            .values(
                email_change_token=token,
                email_change_pending=new_email,
                email_change_requested_at=utc_now_naive(),
            )
            .execution_options(synchronize_session=False)
        ),
    )
    if not staged.rowcount:
        raise AppException(
            ErrorCode.UNAUTHORIZED,
            "Account was updated concurrently; please sign in again",
            status_code=401,
        )
    # Persist BEFORE sending: an email sent in front of an
    # uncommitted token leaves the reader holding a dead link if the commit
    # then fails (transient DB error) — the confirm step would find no row by
    # that token. On a send failure the just-persisted pending row is cleared
    # again (best-effort), so the "nothing staged on failure" guarantee holds
    # as before; a stale row that slips through self-expires via the
    # EMAIL_CHANGE_TTL_MINUTES and is overwritten on the next re-request.
    await db.commit()
    await db.refresh(current_reader)

    async def _clear_pending() -> None:
        await _clear_pending_email_change_token(db, current_reader.id, token)
        await db.refresh(current_reader)

    try:
        accepted = await asyncio.to_thread(emailer.send_email_change_email, new_email, token)
        if not accepted:
            # RFC-level refusal (e.g. the address provably bounces): nothing
            # staged, exactly as before the reorder.
            await _clear_pending()
            raise AppException(
                ErrorCode.SERVICE_UNAVAILABLE,
                "Could not send the verification email, please try again later",
                status_code=503,
            )
    except AppException:
        raise
    except Exception:
        logger.exception("email-change verification send raised")
        try:
            await _clear_pending()
        except Exception:  # noqa: BLE001 — never mask the primary 503
            await db.rollback()
        raise AppException(
            ErrorCode.SERVICE_UNAVAILABLE,
            "Could not send the verification email, please try again later",
            status_code=503,
        ) from None
    return {"message": "A verification link is on its way to the new address"}


async def confirm_email_change(
    db: AsyncSession,
    token: str,
) -> tuple[auth.ReaderAccount, str | None]:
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
    reader = (
        await db.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.email_change_token == token))
    ).scalar_one_or_none()
    if reader is None or reader.email_change_pending is None:
        raise ValueError("Invalid or expired verification link")

    now = utc_now_naive()
    if reader.email_change_requested_at is None or now - reader.email_change_requested_at > timedelta(
        minutes=EMAIL_CHANGE_TTL_MINUTES
    ):
        # Expired — clear the stale pending so a re-request starts clean.
        await _clear_pending_email_change_token(db, reader.id, token)
        await db.refresh(reader)
        raise ValueError("Invalid or expired verification link")

    # Account moderation: a deactivated reader must not
    # redeem a pending change — the operator disabled the account, so swapping
    # its email (or minting a fresh auto-login token) would contradict that.
    # Mirrors password reset, which refuses inactive readers. The stale pending
    # is cleared so a re-request (impossible for them, but consistent) would
    # start clean.
    if reader.is_active is False:
        await _clear_pending_email_change_token(db, reader.id, token)
        await db.refresh(reader)
        raise ValueError("Invalid or expired verification link")

    target = reader.email_change_pending
    # Case-insensitive occupied check (matches login email normalization): a
    # mixed-case address must trip a clean 409 rather than a unique-index 500.
    occupied = (
        await db.execute(
            select(auth.ReaderAccount).where(
                func.lower(auth.ReaderAccount.email) == target,
                auth.ReaderAccount.id != reader.id,
            )
        )
    ).scalar_one_or_none()
    if occupied is not None:
        await _clear_pending_email_change_token(db, reader.id, token)
        await db.refresh(reader)
        raise AppException(
            ErrorCode.DUPLICATE_NAME,
            "That email is already in use; please request a new change",
            status_code=409,
        )

    # Confirming an email change proves mailbox control, not possession of the
    # account's second factor (TOTP or a registered passkey). Readers with a
    # second factor must sign in again instead of receiving a minted session.
    requires_second_factor = bool(reader.two_factor_enabled) or await passkey_service.reader_has_credentials(
        db, reader.id
    )

    # Atomic single-statement redeem (see docstring): both the swap and the
    # clear are conditional on the stored token still being the presented one,
    # so a concurrent double-click or a replaced pending token returns 400
    # (rowcount 0) instead of a second 200 / a lost newer pending.
    redeem_values: dict[str, object] = {
        "email": target,
        "email_change_token": None,
        "email_change_pending": None,
        "email_change_requested_at": None,
        "token_version": (reader.token_version or 0) + 1,
    }
    if not requires_second_factor:
        redeem_values["last_login_at"] = now
    redeemed = (
        await db.execute(
            update(auth.ReaderAccount)
            .where(
                auth.ReaderAccount.id == reader.id,
                auth.ReaderAccount.email_change_token == token,
                auth.ReaderAccount.email_change_pending == target,
                auth.ReaderAccount.is_active.is_(True),
                func.coalesce(auth.ReaderAccount.token_version, 0) == (reader.token_version or 0),
            )
            .values(redeem_values)
            .execution_options(synchronize_session=False)
        )
    ).rowcount  # ty: ignore[missing-attribute] — SQLAlchemy CursorResult.rowcount
    if redeemed == 0:
        raise ValueError("Invalid or expired verification link")
    try:
        await db.commit()
    except IntegrityError:
        # The target address got taken (concurrent register/change) after the
        # occupied check — surface the business 409 and clear the stale pending
        # so the reader's next request starts clean, never a 500.
        await db.rollback()
        reader = (
            await db.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.id == reader.id))
        ).scalar_one_or_none()
        if reader is not None:
            await _clear_pending_email_change_token(db, reader.id, token)
        raise AppException(
            ErrorCode.DUPLICATE_NAME,
            "That email is already in use; please request a new change",
            status_code=409,
        ) from None
    await db.refresh(reader)
    access_token = None if requires_second_factor else _create_reader_token(reader)
    return reader, access_token


async def request_password_reset(db: AsyncSession, email: str) -> dict[str, str]:
    """Email a password-reset link, without revealing whether the address exists.

    Always returns the same 202 whether or not ``email`` maps to an account, so
    the endpoint is not an account-existence oracle (the generic-response
    outcome wanted for register). The only non-202 is the pre-lookup SMTP
    configuration 503, which is identical for every address. Per-account send
    failures are logged and swallowed so they cannot reveal whether the address
    exists. A reset email is only sent to active accounts; a deactivated reader
    gets the same generic 202 with no mail, so a reset link can never be used
    to probe moderation state. Rate-limited like login.
    """
    normalized_email = email.lower().strip()
    if not emailer.is_email_configured():
        raise AppException(
            ErrorCode.SERVICE_UNAVAILABLE, "Email service is not configured on this server", status_code=503
        )
    reader = (
        await db.execute(
            select(auth.ReaderAccount).where(
                auth.ReaderAccount.email == normalized_email,
                auth.ReaderAccount.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    # Unknown email is not an error: the same generic 202 is what matters. Only
    # compose/send mail when an active account exists. A send failure is
    # swallowed (logged) rather than surfaced as 503: letting only known
    # addresses fail would turn the response status into an account-existence
    # oracle. The pre-lookup SMTP configuration check above stays account-agnostic.
    if reader is not None:
        token = auth.create_password_reset_token(reader.id, token_version=reader.token_version or 0)
        try:
            accepted = await asyncio.to_thread(emailer.send_password_reset_email, reader.email, token)
        except Exception:
            logger.exception("password-reset email send raised")
        else:
            if not accepted:
                logger.warning("password-reset email was refused by SMTP")
    # Generic success — the same body for known and unknown addresses.
    return {"message": "If that email is registered, a reset link is on its way"}


async def confirm_password_reset(
    db: AsyncSession,
    token: str,
    new_password: str,
) -> tuple[auth.ReaderAccount, str | None]:
    """Redeem a reset token, revoke every session, and optionally log in.

    ``get_reader_for_password_reset`` rejects expired/tampered/wrong-audience
    tokens and tokens older than the reader's current password epoch. On
    success the password is set and ``token_version`` is bumped (one bump — the
    password epoch the new token is issued under), which invalidates every
    previously issued reader JWT *and* this reset token (its ``ver`` no longer
    matches). A non-2FA reader is auto-logged-in; a 2FA-enabled reader must
    complete the normal password + TOTP login step first.
    """
    reader = await auth.get_reader_for_password_reset(token, db)
    if reader is None:
        raise ValueError("Invalid or expired reset link")
    expected_version = reader.token_version or 0
    if not await auth.consume_password_reset(
        db,
        reader.id,
        expected_version,
        await auth.get_password_hash_async(new_password),
    ):
        # Another confirmation won the epoch race; this link is spent.
        await db.rollback()
        raise ValueError("Invalid or expired reset link")
    # A half-finished passkey ceremony must not outlive a password reset; the
    # registered credentials themselves stay (a passkey-only reader needs the
    # passkey as their second factor on the next login).
    await db.execute(delete(models.ReaderPasskeyChallenge).where(models.ReaderPasskeyChallenge.reader_id == reader.id))
    await db.commit()
    await db.refresh(reader)

    # A reset proves mailbox control, not possession of the second factor.
    # TOTP-enabled AND passkey-only readers must sign in with the new password
    # plus their second factor (a reset link must never bypass either gate).
    requires_second_factor = bool(reader.two_factor_enabled) or await passkey_service.reader_has_credentials(
        db, reader.id
    )
    access_token = None
    if not requires_second_factor:
        reader.last_login_at = utc_now_naive()
        await db.commit()
        access_token = _create_reader_token(reader)
    return reader, access_token


# A valid bcrypt hash of a random throwaway password, at the same cost as a
# real account hash. When the email is unknown we still run bcrypt against this
# so the login endpoint's response *timing* does not reveal whether an email
# exists (unknown email must not short-circuit faster than a wrong password).
_FAKE_BCRYPT_HASH = "$2b$12$hEL33sWkOsk49wiOo83nfOEmVWSm6YfifCdDGX.xji8qoRc7/IWrO"


async def get_post_by_id(db: AsyncSession, post_id: int) -> models.Post | None:
    """Fetch a post by id without visibility filtering."""
    return await db.get(models.Post, post_id)


async def get_public_post(db: AsyncSession, post_id: int) -> models.Post | None:
    """Fetch a public post or None (draft/scheduled/unknown are uniformly hidden)."""
    post = await db.get(models.Post, post_id)
    if post is None or not is_publicly_visible(post):
        return None
    return post


async def get_reader_notification(db: AsyncSession, notification_id: int) -> models.ReaderNotification | None:
    """Fetch one reader notification row by id."""
    return await db.get(models.ReaderNotification, notification_id)


async def get_followable_author(db: AsyncSession, author_id: int) -> auth.User | None:
    """A pen-named admin who can be followed, else None."""
    author = await db.get(auth.User, author_id)
    if author is None or not author.display_name:
        return None
    return author


async def authenticate_reader(db: AsyncSession, email: str, password: str) -> auth.ReaderAccount | None:
    """Return the reader account for valid credentials, else None.

    Runs bcrypt against a dummy hash for unknown emails so timing does not
    leak account existence (login is a reusable abuse surface even though
    registration is an existence oracle with a stricter rate limit).
    """
    reader = (
        await db.execute(select(auth.ReaderAccount).where(func.lower(auth.ReaderAccount.email) == email.lower()))
    ).scalar_one_or_none()
    if not reader:
        await auth.verify_password_async(password, _FAKE_BCRYPT_HASH)
        return None
    if not await auth.verify_password_async(password, reader.password):
        return None
    return reader


async def list_reader_push_subscriptions(db: AsyncSession, reader_id: int) -> list[models.PushSubscription]:
    """The reader's account-bound push subscriptions, newest first."""
    return list(
        (
            await db.execute(
                select(models.PushSubscription)
                .where(models.PushSubscription.reader_id == reader_id)
                .order_by(models.PushSubscription.created_at.desc())
            )
        )
        .scalars()
        .all()
    )


async def get_reader_push_subscription(
    db: AsyncSession, reader_id: int, subscription_id: int
) -> models.PushSubscription | None:
    """One push subscription scoped to the owning reader, or None."""
    return (
        await db.execute(
            select(models.PushSubscription).where(
                models.PushSubscription.id == subscription_id,
                models.PushSubscription.reader_id == reader_id,
            )
        )
    ).scalar_one_or_none()


async def update_reader_push_subscription_prefs(
    db: AsyncSession,
    subscription: models.PushSubscription,
    *,
    want_new_posts: bool | None = None,
    new_post_category_id: int | None = None,
    category_provided: bool = False,
) -> models.PushSubscription:
    """Persist new-post notification preferences for one reader device.

    Only supplied fields are updated so a partial PATCH cannot reset unrelated
    preferences to their schema defaults.
    """
    if want_new_posts is not None:
        subscription.want_new_posts = want_new_posts
    if category_provided:
        subscription.new_post_category_id = new_post_category_id
    await db.commit()
    await db.refresh(subscription)
    return subscription


async def revoke_reader_push_subscription(db: AsyncSession, reader_id: int, subscription_id: int) -> bool:
    """Delete one reader-owned push subscription; False when absent/foreign."""
    subscription = await get_reader_push_subscription(db, reader_id, subscription_id)
    if subscription is None:
        return False
    await db.delete(subscription)
    await db.commit()
    return True


async def get_followable_reader(db: AsyncSession, reader_id: int) -> auth.ReaderAccount | None:
    """An active reader that can be followed (not-deleted, exists), else None."""
    return (await db.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.id == reader_id))).scalar_one_or_none()


async def get_reader_accounts_by_ids(db: AsyncSession, reader_ids: set[int] | list[int]) -> list[auth.ReaderAccount]:
    """Batch-load reader accounts for an id set in one query (no N+1)."""
    ids = list(reader_ids)
    if not ids:
        return []
    return list((await db.execute(select(auth.ReaderAccount).where(auth.ReaderAccount.id.in_(ids)))).scalars().all())


async def get_reader_comments_with_posts(
    db: AsyncSession,
    reader_id: int,
    *,
    status: str = "all",
    page: int = 1,
    limit: int = 20,
    q: str | None = None,
) -> tuple[list[models.Comment], int, dict[int, models.Post]]:
    """Reader comment page plus its referenced posts loaded in one batch."""
    comments, total = await get_reader_comments(db, reader_id, status=status, page=page, limit=limit, q=q)
    post_ids = {comment.post_id for comment in comments}
    posts_by_id: dict[int, models.Post] = {}
    if post_ids:
        rows = (
            (
                await db.execute(
                    select(models.Post).where(
                        models.Post.id.in_(post_ids),
                        public_post_clause(utc_now_naive()),
                    )
                )
            )
            .scalars()
            .all()
        )
        posts_by_id = {post.id: post for post in rows}
    return comments, total, posts_by_id


__all__ = [
    "add_author_follow",
    "add_category_follow",
    "add_reader_block",
    "add_reader_bookmark",
    "add_reader_follow",
    "add_reader_highlight",
    "add_reader_post_like",
    "add_series_follow",
    "add_tag_follow",
    "approve_comment",
    "authenticate_reader",
    "boolean_setting",
    "build_reader_login_response",
    "change_my_password",
    "clear_read_reader_notifications",
    "clear_reader_bookmarks",
    "clear_reader_history",
    "confirm_email_change",
    "confirm_password_reset",
    "count_reader_followers",
    "create_bookmark_folder",
    "create_reader_saved_search",
    "delete_bookmark_folder",
    "delete_reader_account",
    "delete_reader_comment",
    "delete_reader_highlight",
    "delete_reader_notification",
    "delete_reader_saved_search",
    "disable_two_factor",
    "effective_publish_ts",
    "enable_two_factor",
    "export_reader_data",
    "follows_feed_posts",
    "follows_reader_updates",
    "get_bookmark_folder",
    "get_bookmark_folder_by_id",
    "get_category",
    "get_followable_author",
    "get_followable_reader",
    "get_post_by_id",
    "get_public_post",
    "get_public_reader_highlight",
    "get_reader_accounts_by_ids",
    "get_reader_block",
    "get_reader_comments",
    "get_reader_comments_with_posts",
    "get_reader_notification",
    "get_reader_notification_prefs",
    "get_reader_public_profile",
    "get_reader_push_subscription",
    "get_reading_history",
    "get_series",
    "get_series_by_slug",
    "get_tag",
    "import_reader_history",
    "is_following_reader",
    "is_publicly_visible",
    "issue_reader_session",
    "list_public_bookmark_folders",
    "list_reader_author_follows",
    "list_reader_blocks",
    "list_reader_bookmark_folders",
    "list_reader_bookmarks",
    "list_reader_category_follows",
    "list_reader_comment_subscriptions",
    "list_reader_follows",
    "list_reader_highlights",
    "list_reader_history",
    "list_reader_in_progress",
    "list_reader_notifications",
    "list_reader_participated_discussions",
    "list_reader_post_likes",
    "list_reader_public_bookmarks",
    "list_reader_public_comments",
    "list_reader_push_subscriptions",
    "list_reader_saved_searches",
    "list_reader_series_follows",
    "list_reader_tag_follows",
    "mark_all_reader_notifications_read",
    "mark_follows_feed_seen",
    "mark_reader_notification_read",
    "maybe_notify_due_scheduled_posts",
    "reader_followed_series_progress",
    "reader_history_insights",
    "reader_history_stats",
    "reader_month_review",
    "reader_series_progress",
    "reader_year_review",
    "recommend_posts",
    "record_reading_history",
    "regenerate_recovery_codes",
    "register_reader_account",
    "remove_author_follow",
    "remove_category_follow",
    "remove_my_avatar",
    "remove_reader_block",
    "remove_reader_bookmark",
    "remove_reader_follow",
    "remove_reader_post_like",
    "remove_series_follow",
    "remove_tag_follow",
    "rename_bookmark_folder",
    "request_email_change",
    "request_password_reset",
    "revoke_reader_push_subscription",
    "set_author_follow_notify",
    "set_bookmark_folder",
    "set_bookmark_folder_visibility",
    "set_category_follow_notify",
    "set_reader_bookmark_done",
    "set_reader_digest_language",
    "set_reader_locale",
    "set_reader_notification_kind",
    "set_reader_saved_search_notify",
    "set_series_follow_notify",
    "set_tag_follow_notify",
    "setup_two_factor",
    "suggest_mention_readers",
    "unread_notification_count",
    "update_my_profile",
    "update_reader_comment",
    "update_reader_highlight",
    "update_reader_push_subscription_prefs",
    "upload_my_avatar",
    "utc_now_naive",
]
