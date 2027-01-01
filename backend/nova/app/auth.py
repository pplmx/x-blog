from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import warnings
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, cast

import bcrypt
import jwt
import pyotp
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jwt import InvalidTokenError
from pydantic import BaseModel
from sqlalchemy import Boolean, Integer, String, Text, false, func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column
from starlette.concurrency import run_in_threadpool

from app.core.config import is_development
from app.core.database import Base, get_db
from app.core.database import NaiveUTCDateTime as DateTime

# ≥32 bytes so PyJWT's HS256 InsecureKeyLengthWarning (RFC 7518 §3.2) stays
# silent in dev; the key itself is still a well-known, development-only value.
DEV_SECRET_KEY = "x-blog-secret-key-dev-only-32-bytes-min"
ALGORITHM = "HS256"
_MIN_JWT_SECRET_BYTES = 32
_KNOWN_PLACEHOLDER_SECRETS = frozenset(
    {
        "change-me-in-production",
        "your-super-secret-key-change-this-in-production",
    }
)


def admin_token_expire_days() -> float:
    """Admin JWT lifetime in (fractional) days, active per session creation.

    ``JWT_EXPIRE_MINUTES`` (e.g. ``"30"``) takes precedence when set — a
    whole-day integer cannot express a sub-day session like the "30 minutes"
    the operator asked for; otherwise ``JWT_EXPIRE_DAYS`` is the whole-day
    knob, default 1 day. Expiry itself lives in the JWT ``exp`` claim and is
    enforced by the backend.
    """
    minutes = os.getenv("JWT_EXPIRE_MINUTES")
    if minutes:
        return float(minutes) / (24 * 60)
    return float(os.getenv("JWT_EXPIRE_DAYS", "1"))


# Reader JWT expiry (shorter than admin: readers authenticate from many
# browsers/scripts, and cloud-sync clients should re-login periodically).
READER_TOKEN_EXPIRE_DAYS = int(os.getenv("READER_TOKEN_EXPIRE_DAYS", "30"))

# Audience disambiguation between admin and reader tokens. Both token kinds are
# signed with the same SECRET_KEY, so audience separation is the *discriminator*
# that stops a leaked reader token from ever authenticating as an admin. A
# reader JWT carries aud=x-blog-reader and the admin guard rejects it explicitly
# (see get_current_user).
READER_AUDIENCE = "x-blog-reader"
# Post-preview links are their own purpose-scoped audience: a preview token
# can never authenticate as an admin or a reader (get_current_user rejects any
# audience-bearing token), and a leaked admin/reader token cannot be used as a
# preview token.
POST_PREVIEW_AUDIENCE = "x-blog-post-preview"
POST_PREVIEW_EXPIRE_DAYS = float(os.getenv("POST_PREVIEW_EXPIRE_DAYS", "7"))
PAGE_PREVIEW_AUDIENCE = "x-blog-page-preview"
PAGE_PREVIEW_EXPIRE_DAYS = float(os.getenv("PAGE_PREVIEW_EXPIRE_DAYS", "7"))


def _load_secret_key() -> str:
    """JWT signing key: env var, or the development-only fallback, or refuse to start.

    Returns a ``str`` (never ``None``) so ``jwt.encode``/``decode`` receive a real
    key: outside development a missing, placeholder, or short JWT_SECRET_KEY is a
    hard startup error, and in development the well-known default is used with a
    warning.
    """
    raw = os.getenv("JWT_SECRET_KEY")
    key = raw.strip() if raw else ""
    if key:
        if not is_development():
            if key.lower() in _KNOWN_PLACEHOLDER_SECRETS:
                raise RuntimeError(
                    "JWT_SECRET_KEY is a publicly known placeholder. Refusing to start "
                    "outside development — set a unique random value of at least 32 bytes."
                )
            if len(key.encode("utf-8")) < _MIN_JWT_SECRET_BYTES:
                raise RuntimeError(
                    "JWT_SECRET_KEY is too short. Use at least 32 random bytes outside "
                    'development (e.g. `python -c "import secrets; print(secrets.token_hex(32))"`).'
                )
        return key
    if not is_development():
        raise RuntimeError(
            "JWT_SECRET_KEY is not set. Refusing to start outside development — "
            "a publicly known default would let anyone forge admin tokens. "
            "Set JWT_SECRET_KEY, or set APP_ENV=development to run with the dev default."
        )
    warnings.warn(
        "JWT_SECRET_KEY not set. Using the DEVELOPMENT-only default key. "
        "Never run production with APP_ENV=development.",
        stacklevel=2,
    )
    return DEV_SECRET_KEY


SECRET_KEY = _load_secret_key()

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/admin/login")

# Admin role tiers (authoritative discriminator for admin authorization). A
# superuser can manage users/export/batch; an editor can only moderate content
# (posts/comments/categories/tags). `is_superuser` below is kept as a stored
# boolean (DDL preserved) and stays consistent with role.
ROLE_SUPERUSER = "superuser"
ROLE_EDITOR = "editor"
ADMIN_ROLES = (ROLE_SUPERUSER, ROLE_EDITOR)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    password: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default=ROLE_EDITOR)
    is_superuser: Mapped[bool | None] = mapped_column(Boolean, default=False)
    # Public pen name: the byline shown on published posts
    # and the author archive. Deliberately NOT the login username — admin login
    # is no-oracle (login.py timing-equalizes unknown usernames), so publishing
    # the username would hand out the first half of a credential. NULL means
    # "no public identity": such an author's posts render without a byline and
    # /authors/{id} answers 404, keeping the username fully private until the
    # operator chooses a pen name.
    display_name: Mapped[str | None] = mapped_column(String(50))
    # Short public "about this writer": plain-text bio a superuser
    # sets next to the pen name in admin/users, rendered under the writer's
    # name on their public /authors/{id} archive header. Mirrors ReaderAccount
    # bio: Text column, 500-char cap enforced at the schema
    # boundary. NULL = no bio yet.
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Public profile picture: a small image a superuser uploads
    # next to the pen name/bio in admin/users, rendered on every public
    # rendering of the writer (post bylines, /authors index card, archive
    # header). Mirrors ReaderAccount.avatar_url: a /static URL
    # string, stored file in the static/avatars namespace. NULL = no avatar.
    avatar_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Bumped on password change so previously-issued JWTs are invalidated
    # immediately (checked in get_current_user).
    token_version: Mapped[int | None] = mapped_column(Integer, default=0)
    # Admin TOTP 2FA mirrors the reader flow: the seed is stored only on the
    # account row, the enabled flag is what makes login demand a code, and
    # neither field is ever serialized to a public response.
    two_factor_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    two_factor_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # SHA-256 hashes of one-time recovery codes; JSON array text keeps the
    # migration portable across SQLite/PostgreSQL. Never exposed by the API.
    two_factor_recovery_hashes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Highest accepted TOTP time-step (UTC epoch // 30). Login consumes the
    # step via CAS so a captured mfa_token+code cannot mint another session.
    last_totp_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class ReaderAccount(Base):
    """A reader's account — the identity backing cloud-synced bookmarks.

    Deliberately separate from the admin ``User`` table: readers self-register
    publicly, so they must never share a table or row range with privileged
    admin accounts (a JWT ``sub`` collision could otherwise cross-authenticate).
    ``token_version`` mirrors ``User`` so a credential
    rotation invalidates previously-issued reader tokens immediately.
    """

    __tablename__ = "reader_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False, index=True)
    password: Mapped[str] = mapped_column(String(200), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(50))
    # Short self-written "about me": a one-paragraph bio the
    # reader writes on /account and is shown on their public profile page —
    # completes the identity surface (name + avatar + bio) next to the streak
    # and approved comments. NULL = no bio; plain text, never markup.
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Profile picture: a small image the reader uploads,
    # served from /static/avatars and rendered beside their identity on the
    # public profile page and comments. Nullable — an avatar is optional, and
    # existing readers start without one (rendered as a placeholder/initial).
    avatar_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Public liked-posts opt-in: when true, the reader's
    # public profile gains a "Liked posts" tab listing their publicly-visible
    # liked posts (reader_post_likes), browseable by anyone. Defaults OFF —
    # liking something is private taste; publishing it is an explicit choice.
    public_likes: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    # Public bookmarked-posts opt-in: when true, the
    # reader's public profile gains a "Saved posts" tab listing their
    # publicly-visible bookmarks, browseable by anyone. Like public_likes this
    # defaults OFF and publishes only an INTENTIONAL signal (a deliberate save),
    # never the passively auto-recorded reading history.
    public_bookmarks: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    # Reader UI language: selects the language of the
    # reader's durable inbox notification titles and email copy. NULL means
    # "not chosen" and reads as the site default (zh), preserving existing
    # behavior for readers who never touch the language switcher while signed
    # in. Values are the frontend locale codes ("en", "zh").
    locale: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # Email-change verification: an email change is proven
    # by the emailed one-time link, so the pending NEW address + its opaque
    # token + the request time live on the account (all cleared on confirm or
    # expiry). The token is unique so two accounts can never share a pending
    # secret (NULLs never collide on either backend).
    email_change_pending: Mapped[str | None] = mapped_column(String(254), nullable=True)
    email_change_token: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True, index=True)
    email_change_requested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Second factor: a reader with two_factor_enabled must
    # present a TOTP code (RFC 6238, any authenticator app) at login — with
    # 2FA on, POST /login returns a short-lived mfa_token instead of an access
    # token, and the code is exchanged for the real session on /login/2fa.
    # two_factor_secret holds the base32 seed both during setup AND after
    # enable (it is needed to verify codes at every login); two_factor_enabled
    # flips only after /me/2fa/enable proves possession via one code. Never
    # serialized into any profile/token response.
    two_factor_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    two_factor_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    two_factor_recovery_hashes: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_totp_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_version: Mapped[int | None] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Last time the reader marked the follows feed seen (naive UTC). The feed
    # compares post publish times and followed-reader comment times against
    # this cursor to mark items "new since last visit"; NULL means first visit.
    follows_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class TokenData(BaseModel):
    user_id: int | None = None


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except ValueError, TypeError:
        # bcrypt 5 rejects inputs longer than 72 bytes (or malformed hashes)
        # with ValueError. Treat every verification failure as a non-match so
        # login returns 401 instead of an uncaught 500.
        return False


# Production keeps bcrypt's default cost (12). Tests lower it (see
# tests/conftest.py) because the suite hashes the same fixture passwords
# thousands of times; a lower test-only cost does not change the hash/verify
# contract those tests assert. Clamp to bcrypt's valid range so a bad env value
# fails loudly at import rather than at the first login.
_BCRYPT_COST = max(4, min(31, int(os.environ.get("PASSWORD_HASH_COST", "12"))))


def get_password_hash(password: str) -> str:
    encoded = password.encode("utf-8")
    if len(encoded) > 72:
        raise ValueError("password must be at most 72 UTF-8 bytes")
    return bcrypt.hashpw(encoded, bcrypt.gensalt(rounds=_BCRYPT_COST)).decode()


async def verify_password_async(plain_password: str, hashed_password: str) -> bool:
    """Run the CPU-heavy bcrypt check off the asyncio event loop."""
    return await run_in_threadpool(verify_password, plain_password, hashed_password)


async def get_password_hash_async(password: str) -> str:
    """Run the CPU-heavy bcrypt hash off the asyncio event loop."""
    return await run_in_threadpool(get_password_hash, password)


def new_token_version() -> int:
    """Random initial credential epoch for newly created accounts.

    SQLite can recycle a hard-deleted row's primary key for the next account.
    A pre-existing JWT whose subject is that id and whose ``ver`` is a
    predictable 0 would otherwise authenticate as the new, different account.
    Starting every new account at a random epoch keeps revoked/deleted-session
    tokens from matching a recycled row id without requiring a schema change.
    """
    return secrets.randbelow(1_000_000_000) + 1


def create_access_token(data: dict, token_version: int = 0) -> str:
    """Create a signed JWT. ``token_version`` is embedded as the ``ver`` claim so
    password-change revocation can reject previously issued tokens (see
    get_current_user)."""
    to_encode = data.copy()
    if "sub" in to_encode:
        to_encode["sub"] = str(to_encode["sub"])
    to_encode["ver"] = token_version
    expire = datetime.now(UTC) + timedelta(days=admin_token_expire_days())
    to_encode["exp"] = expire
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def create_reader_token(data: dict, token_version: int = 0) -> str:
    """Create a reader-scoped JWT (aud=x-blog-reader).

    Same signing key as admin tokens, but the ``aud`` claim marks the token as
    reader-scoped: the admin guard (get_current_user) rejects tokens carrying
    this audience, so a reader credential can never be replayed against admin
    endpoints even if ``sub`` happens to equal a users.id.
    Readers log in from many sessions/clients, so their tokens live longer than
    admin tokens by default.
    """
    to_encode = data.copy()
    if "sub" in to_encode:
        to_encode["sub"] = str(to_encode["sub"])
    to_encode["ver"] = token_version
    to_encode["aud"] = READER_AUDIENCE
    expire = datetime.now(UTC) + timedelta(days=READER_TOKEN_EXPIRE_DAYS)
    to_encode["exp"] = expire
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


# Password-reset token audience: a third, separate audience from admin/reader
# so a reset token can never be replayed as either credential kind (the same
# audience-separation invariant that keeps reader tokens off admin endpoints).
# A reset token is short-lived and single-purpose: it only unlocks
# /api/reader/password-reset/confirm.
READER_PASSWORD_RESET_AUDIENCE = "x-blog-password-reset"
# Lifetime of a password-reset token. Shorter than reader/login tokens: a reset
# link is usually opened within minutes, and a long-lived token widens the
# replay window if the mail is ever forwarded/leaked.
PASSWORD_RESET_EXPIRE_MINUTES = int(os.getenv("PASSWORD_RESET_EXPIRE_MINUTES", "30"))


def create_password_reset_token(reader_id: int, token_version: int = 0) -> str:
    """Create a single-purpose password-reset JWT.

    Stamped with its own audience (x-blog-password-reset), the reader ``sub``
    and the reader's current ``token_version``. The ``ver`` claim ties the token
    to the password epoch: any password change (initiated or self-service) bumps
    ``token_version``, which invalidates not just live reader JWTs but also this
    reset token — a used reset link cannot be replayed.
    """
    to_encode: dict = {"sub": str(reader_id), "ver": token_version, "aud": READER_PASSWORD_RESET_AUDIENCE}
    expire = datetime.now(UTC) + timedelta(minutes=PASSWORD_RESET_EXPIRE_MINUTES)
    to_encode["exp"] = expire
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


async def consume_password_reset(
    db: AsyncSession,
    reader_id: int,
    expected_version: int,
    new_password_hash: str,
) -> bool:
    """Redeem a reset link at most once via compare-and-swap.

    The reset token carries the password epoch it was issued under. Two
    confirmations can both read that epoch before either writes; an
    unconditional UPDATE would let both succeed (the last password wins) even
    though the link is meant to be single-use. This conditional UPDATE only
    matches while the stored epoch is still the expected one, so exactly one
    concurrent redeemer can win and bump it.
    """
    result = await db.execute(
        update(ReaderAccount)
        .where(
            ReaderAccount.id == reader_id,
            func.coalesce(ReaderAccount.token_version, 0) == expected_version,
        )
        .values(
            password=new_password_hash,
            token_version=expected_version + 1,
            # A pending email-change link was issued against the old password
            # epoch; a reset must invalidate it together with every session so
            # an old emailed link cannot swap the account address afterwards.
            email_change_token=None,
            email_change_pending=None,
            email_change_requested_at=None,
        )
        .execution_options(synchronize_session=False)
    )
    return bool(result.rowcount)  # ty: ignore[missing-attribute] — SQLAlchemy CursorResult.rowcount


async def get_reader_for_password_reset(token: str, db: AsyncSession) -> ReaderAccount | None:
    """Resolve the reader a valid reset token names, else None.

    Mirrors ``get_current_reader``'s checks: audience must match the reset
    audience (a reader or admin JWT can never unlock a reset), ``ver`` must
    equal the reader's current ``token_version`` (a token issued before a
    password change — including a previous successful reset — is dead), and the
    account must still be active. A deactivated reader is deliberately not
    recoverable through this flow: the operator disabled the account, so
    granting a password reset would let them back in.
    """
    payload = _decode_payload(token, audience=READER_PASSWORD_RESET_AUDIENCE)
    if payload is None or payload.get("aud") != READER_PASSWORD_RESET_AUDIENCE:
        return None
    reader_id = payload.get("sub")
    if reader_id is None:
        return None
    token_version = payload.get("ver")
    reader = (await db.execute(select(ReaderAccount).where(ReaderAccount.id == reader_id))).scalar_one_or_none()
    if reader is None or token_version != (reader.token_version or 0) or reader.is_active is False:
        return None
    return reader


# Reader step-up token audience: short-lived proof that a passkey assertion
# was just completed. It unlocks sensitive passkey-only account actions
# (passkey management, password rotation) that a stolen session+password alone
# must not be able to perform. Separate from every other token audience.
READER_STEP_UP_AUDIENCE = "x-blog-reader-step-up"
READER_STEP_UP_EXPIRE_MINUTES = int(os.getenv("READER_STEP_UP_EXPIRE_MINUTES", "5"))


def create_reader_step_up_token(reader_id: int, token_version: int = 0) -> str:
    to_encode: dict = {
        "sub": str(reader_id),
        "ver": token_version,
        "aud": READER_STEP_UP_AUDIENCE,
    }
    to_encode["exp"] = datetime.now(UTC) + timedelta(minutes=READER_STEP_UP_EXPIRE_MINUTES)
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def verify_reader_step_up_token(token: str, reader: ReaderAccount) -> bool:
    payload = _decode_payload(token, audience=READER_STEP_UP_AUDIENCE)
    if payload is None or payload.get("aud") != READER_STEP_UP_AUDIENCE:
        return False
    return (
        payload.get("sub") == reader.id
        and payload.get("ver") == (reader.token_version or 0)
        and reader.is_active is not False
    )


# Admin step-up token audience for passkey-only admin credential management.
ADMIN_STEP_UP_AUDIENCE = "x-blog-admin-step-up"
ADMIN_STEP_UP_EXPIRE_MINUTES = int(os.getenv("ADMIN_STEP_UP_EXPIRE_MINUTES", "5"))


def create_admin_step_up_token(user_id: int, token_version: int = 0) -> str:
    to_encode: dict = {
        "sub": str(user_id),
        "ver": token_version,
        "aud": ADMIN_STEP_UP_AUDIENCE,
    }
    to_encode["exp"] = datetime.now(UTC) + timedelta(minutes=ADMIN_STEP_UP_EXPIRE_MINUTES)
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def verify_admin_step_up_token(token: str, user: User) -> bool:
    payload = _decode_payload(token, audience=ADMIN_STEP_UP_AUDIENCE)
    if payload is None or payload.get("aud") != ADMIN_STEP_UP_AUDIENCE:
        return False
    return (
        payload.get("sub") == user.id and payload.get("ver") == (user.token_version or 0) and user.role in ADMIN_ROLES
    )


# 2FA challenge-token audiences: separate from admin/reader/password-reset so
# a challenge token can never act as any other credential. They only unlock
# the matching /login/2fa step and expire after TWO_FACTOR_EXPIRE_MINUTES.
READER_2FA_AUDIENCE = "x-blog-reader-2fa"
ADMIN_2FA_AUDIENCE = "x-blog-admin-2fa"
# Lifetime of a reader 2FA challenge token. Short: it is carried implicitly by
# the browser through the second login step, and a long-lived token would widen
# the replay window if it leaked before the code is entered.
TWO_FACTOR_EXPIRE_MINUTES = int(os.getenv("TWO_FACTOR_EXPIRE_MINUTES", "5"))


def create_reader_2fa_token(reader_id: int, token_version: int = 0) -> str:
    """Create a short-lived, single-purpose 2FA challenge token.

    Issued only by POST /login when the reader has 2FA enabled, in place of an
    access token. It carries its own audience (x-blog-reader-2fa), the reader
    ``sub`` and the reader's current ``token_version``, so a reader/admin/
    password-reset token can never open the second step, and any password change
    (a ``ver`` bump) kills outstanding challenges immediately.
    """
    to_encode: dict = {"sub": str(reader_id), "ver": token_version, "aud": READER_2FA_AUDIENCE}
    to_encode["exp"] = datetime.now(UTC) + timedelta(minutes=TWO_FACTOR_EXPIRE_MINUTES)
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def create_admin_2fa_token(user_id: int, token_version: int = 0) -> str:
    """Create a short-lived admin 2FA challenge token.

    The audience keeps it out of every access-token guard; the ``ver`` claim
    ties it to the password epoch so a password change kills outstanding
    challenges.
    """
    to_encode: dict = {"sub": str(user_id), "ver": token_version, "aud": ADMIN_2FA_AUDIENCE}
    to_encode["exp"] = datetime.now(UTC) + timedelta(minutes=TWO_FACTOR_EXPIRE_MINUTES)
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


async def get_admin_for_2fa(token: str, db: AsyncSession, *, require_totp: bool = True) -> User | None:
    """Resolve the admin a valid 2FA challenge token names, else None.

    Mirrors ``get_reader_for_2fa``: the token must carry the admin-2FA
    audience, the current token version, and the account must still have 2FA
    enabled. A challenge issued before the flag was turned off therefore fails
    closed.
    """
    payload = _decode_payload(token, audience=ADMIN_2FA_AUDIENCE)
    if payload is None or payload.get("aud") != ADMIN_2FA_AUDIENCE:
        return None
    user_id = payload.get("sub")
    if user_id is None:
        return None
    token_version = payload.get("ver")
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if (
        user is None
        or user.role not in ADMIN_ROLES
        or (require_totp and user.two_factor_enabled is False)
        or token_version != (user.token_version or 0)
    ):
        return None
    return user


async def get_reader_for_2fa(
    token: str,
    db: AsyncSession,
    *,
    require_totp: bool = True,
) -> ReaderAccount | None:
    """Resolve the reader a valid 2FA challenge token names, else None.

    Mirrors ``get_reader_for_password_reset``: the audience must be the 2FA
    audience, ``ver`` must equal the reader's current ``token_version``, and the
    account must be active — the same invariants that keep every other token
    kind from crossing into a different purpose. ``require_totp`` guards the
    TOTP exchange; the passkey second-factor endpoints pass ``False`` because a
    reader may enroll passkeys without enabling TOTP.
    """
    payload = _decode_payload(token, audience=READER_2FA_AUDIENCE)
    if payload is None or payload.get("aud") != READER_2FA_AUDIENCE:
        return None
    reader_id = payload.get("sub")
    if reader_id is None:
        return None
    token_version = payload.get("ver")
    reader = (await db.execute(select(ReaderAccount).where(ReaderAccount.id == reader_id))).scalar_one_or_none()
    # `two_factor_enabled` is re-checked as defense-in-depth for the TOTP path:
    # a challenge issued while the reader had TOTP on must not resolve for a
    # reader who has since turned it off. (security review)
    if reader is None or token_version != (reader.token_version or 0) or reader.is_active is False:
        return None
    if require_totp and reader.two_factor_enabled is False:
        return None
    return reader


def verify_totp_step(secret: str, code: str) -> int | None:
    """Return the matched TOTP time-step, or None; ±1-step clock skew."""
    normalized = code.strip()
    if not normalized.isdigit():
        return None
    try:
        totp = pyotp.TOTP(secret)
        current_step = int(datetime.now(UTC).timestamp() // 30)
        for step in (current_step - 1, current_step, current_step + 1):
            if hmac.compare_digest(normalized, totp.at(step * 30)):
                return step
    except Exception:  # noqa: BLE001 — any TOTP failure is a failed login
        return None
    return None


def verify_totp(secret: str, code: str) -> bool:
    """Verify a 6-digit TOTP code against a stored seed with ±1-step clock skew."""
    return verify_totp_step(secret, code) is not None


RECOVERY_CODE_COUNT = 10


def _normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def _recovery_display(code: str) -> str:
    return "-".join(code[i : i + 4] for i in range(0, len(code), 4))


def generate_recovery_codes() -> tuple[list[str], str]:
    """Return ``(display_codes, hashed_json)`` for a fresh recovery batch.

    Codes are 80-bit random values; the database stores only SHA-256 hashes.
    The plaintext list is returned exactly once to the caller.
    """
    display: list[str] = []
    hashes: list[str] = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = secrets.token_hex(10).upper()
        display.append(_recovery_display(raw))
        hashes.append(hashlib.sha256(raw.encode()).hexdigest())
    return display, json.dumps(hashes)


def verify_second_factor(
    secret: str | None,
    recovery_hashes: str | None,
    code: str,
) -> tuple[bool, str | None]:
    """Accept a TOTP code or consume one recovery code.

    Returns ``(valid, remaining_hashes)``. A TOTP success leaves the stored
    recovery hashes untouched; a recovery success returns the JSON with that
    one hash removed so the caller can persist the consumption atomically.
    """
    if secret and verify_totp(secret, code):
        return True, None
    normalized = _normalize_recovery_code(code)
    if not normalized or not recovery_hashes:
        return False, None
    try:
        hashes = json.loads(recovery_hashes)
    except TypeError, ValueError:
        return False, None
    if not isinstance(hashes, list):
        return False, None
    candidate = hashlib.sha256(normalized.encode()).hexdigest()
    for index, stored in enumerate(hashes):
        if isinstance(stored, str) and hmac.compare_digest(stored, candidate):
            remaining = hashes[:index] + hashes[index + 1 :]
            return True, json.dumps(remaining)
    return False, None


async def consume_recovery_code(
    db: AsyncSession,
    model: type[User] | type[ReaderAccount],
    entity_id: int,
    expected_hashes: str,
    remaining_hashes: str,
) -> bool:
    """Atomically consume one recovery code, at most once.

    ``verify_second_factor`` reads the batch and computes the remainder in
    Python; two concurrent logins presenting the SAME code would both pass that
    check and both commit, breaking the one-time contract. This compare-and-swap
    writes the remainder only while the stored batch is still the exact value
    the caller verified. The second writer matches zero rows and is rejected.
    """
    result = cast(
        CursorResult[Any],
        await db.execute(
            update(model)
            .where(model.id == entity_id, model.two_factor_recovery_hashes == expected_hashes)
            .values(two_factor_recovery_hashes=remaining_hashes)
            .execution_options(synchronize_session=False)
        ),
    )
    if result.rowcount != 1:
        # No row changed, so there is nothing to undo. Do not roll back the
        # caller's transaction: a rejected replay must not discard unrelated
        # work (and the request layer will close the session anyway).
        return False
    await db.commit()
    return True


def post_preview_expires_at() -> datetime:
    """Expiry stamped on a newly minted preview token."""
    return datetime.now(UTC) + timedelta(days=POST_PREVIEW_EXPIRE_DAYS)


def page_preview_expires_at() -> datetime:
    """Expiry stamped on a newly minted static-page preview token."""
    return datetime.now(UTC) + timedelta(days=PAGE_PREVIEW_EXPIRE_DAYS)


@dataclass(frozen=True)
class PostPreviewClaims:
    """Verified claims of a preview token (still needs DB revocation checks)."""

    post_id: int
    status: str
    jti: str


def create_post_preview_token(
    post_id: int,
    status: str,
    *,
    jti: str,
    expires_at: datetime | None = None,
) -> str:
    """Mint a short-lived, read-only token for one draft/scheduled post.

    ``jti`` identifies the server-side ``post_preview_links`` row so admins
    can list/revoke links and so creator credential/role changes invalidate
    them. The status claim still invalidates the link on publish/reschedule/
    draft transitions; the row carries the same status for listing.
    """
    to_encode = {
        "sub": str(post_id),
        "status": status,
        "jti": jti,
        "aud": POST_PREVIEW_AUDIENCE,
        "exp": expires_at or post_preview_expires_at(),
    }
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


@dataclass(frozen=True)
class PagePreviewClaims:
    """Verified claims of a static-page preview token."""

    page_id: int
    jti: str


def create_page_preview_token(
    page_id: int,
    *,
    jti: str,
    expires_at: datetime | None = None,
) -> str:
    """Mint a short-lived, read-only token for one draft static page."""
    to_encode = {
        "sub": str(page_id),
        "jti": jti,
        "aud": PAGE_PREVIEW_AUDIENCE,
        "exp": expires_at or page_preview_expires_at(),
    }
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def decode_page_preview_token(token: str) -> PagePreviewClaims | None:
    """Return verified static-page preview claims, else ``None``."""
    payload = _decode_payload(token, audience=PAGE_PREVIEW_AUDIENCE)
    if payload is None:
        return None
    page_id = payload.get("sub")
    jti = payload.get("jti")
    if not isinstance(page_id, int) or not isinstance(jti, str) or not jti:
        return None
    return PagePreviewClaims(page_id=page_id, jti=jti)


def decode_post_preview_token(token: str) -> PostPreviewClaims | None:
    """Return verified preview claims, else ``None``.

    Audience verification rejects admin/reader tokens; expiry, signature, and
    malformed claims all collapse to the same failure so the route can answer
    a uniform 404. The caller must still check the link row (revocation,
    expiry, creator access) and current post state.
    """
    payload = _decode_payload(token, audience=POST_PREVIEW_AUDIENCE)
    if payload is None:
        return None
    post_id = payload.get("sub")
    preview_status = payload.get("status")
    jti = payload.get("jti")
    if (
        not isinstance(post_id, int)
        or preview_status not in {"draft", "scheduled"}
        or not isinstance(jti, str)
        or not jti
    ):
        return None
    return PostPreviewClaims(post_id=post_id, status=preview_status, jti=jti)


def decode_admin_token_id(token: str) -> int | None:
    """Verified admin session subject, or None for invalid/foreign-audience tokens.

    Used by per-admin rate-limit keying (no DB lookup): audience-bearing tokens
    (reader/password-reset/2FA/preview) are rejected, matching
    ``get_current_user``'s separation rules.
    """
    payload = _decode_payload(token)
    if payload is None or payload.get("aud") is not None:
        return None
    sub = payload.get("sub")
    return sub if isinstance(sub, int) else None


def _decode_payload(token: str, audience: str | None = None) -> dict | None:
    """Decode+verify a JWT, returning its claims or None on any failure.

    ``audience`` is passed through to ``jwt.decode``: PyJWT only validates the
    ``aud`` claim when the token carries one (admin tokens carry no ``aud``
    by design), but a token *with* an ``aud`` must match the expected audience
    or it is rejected. This is what makes audience separation
    hold in practice — a mismatched-audience token never reaches the guards'
    claim checks. Audience-verification failures surface as
    ``InvalidAudienceError``, a subclass of ``InvalidTokenError``, so they fall
    into the same None-returning path as expiry/bad-signature.

    The ``sub`` claim is coerced to ``int`` *here* (inside the error handling)
    rather than in the guards, so a malformed non-numeric ``sub`` is a clean 401
    instead of a 500-class ValueError escaping from ``int(...)``. (security
    review)
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], audience=audience)
        sub = payload.get("sub")
        payload["sub"] = int(sub) if sub else None
        return payload
    except InvalidTokenError, TypeError, ValueError:
        # InvalidTokenError: bad signature/expired/audience; TypeError/ValueError:
        # malformed (non-numeric) `sub`. All are auth failures → None.
        return None


async def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)], db: Annotated[AsyncSession, Depends(get_db)]
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    payload = _decode_payload(token)
    if payload is None:
        raise credentials_exception
    # Any audience-bearing token is purpose-scoped and must never authenticate
    # as an admin; only admin tokens (no aud claim) pass.
    if payload.get("aud") is not None:
        raise credentials_exception
    user_id = payload.get("sub")
    if user_id is None:
        raise credentials_exception

    # The `ver` claim must match the user's current token_version (bumped on
    # password change so older tokens are rejected immediately).
    token_version = payload.get("ver")
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or token_version != (user.token_version or 0):
        raise credentials_exception
    return user


async def get_current_admin(current_user: Annotated[User, Depends(get_current_user)]) -> User:
    """Any authenticated admin-tier account (superuser or editor).

    Guards content-moderation endpoints (posts/comments/categories/tags/upload).
    Privileged endpoints (users/export/batch) use get_current_superuser.
    """
    if current_user.role not in ADMIN_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions",
        )
    return current_user


async def get_current_superuser(current_user: Annotated[User, Depends(get_current_admin)]) -> User:
    """Superuser-only guard for privileged admin endpoints (users/export/batch)."""
    if current_user.role != ROLE_SUPERUSER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions",
        )
    return current_user


# Reader auth: a distinct bearer-credential scheme so OpenAPI/docs and the
# Swagger "Authorize" button keep reader and admin scopes apart. The tokenUrl
# points at the reader login route (documentation only — bearer tokens are used).
reader_oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/reader/login")
# auto_error=False variant for endpoints where a reader token is optional
# (e.g. public comment creation): a missing header yields None instead of a 401.
optional_reader_oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/api/reader/login",
    auto_error=False,
)


async def get_current_reader(
    token: Annotated[str, Depends(reader_oauth2_scheme)], db: Annotated[AsyncSession, Depends(get_db)]
) -> ReaderAccount:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    # Decode with the reader audience: admin tokens carry no aud and fail
    # PyJWT's audience check, so admin credentials can never authenticate here.
    payload = _decode_payload(token, audience=READER_AUDIENCE)
    if payload is None:
        raise credentials_exception
    # This guard only ever accepts reader-scoped tokens.
    # Admin tokens carry no aud=x-blog-reader, so they can't authenticate here.
    if payload.get("aud") != READER_AUDIENCE:
        raise credentials_exception
    reader_id = payload.get("sub")
    if reader_id is None:
        raise credentials_exception

    token_version = payload.get("ver")
    reader = (await db.execute(select(ReaderAccount).where(ReaderAccount.id == reader_id))).scalar_one_or_none()
    if reader is None or token_version != (reader.token_version or 0):
        raise credentials_exception
    # Account moderation: a deactivated reader is
    # rejected even with a valid token. 403 (not 401) so a client can tell the
    # credential was valid but the account was disabled. Every live JWT is
    # additionally killed at deactivation time via token_version bump.
    if reader.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account deactivated",
        )
    return reader


async def get_optional_reader(
    token: Annotated[str | None, Depends(optional_reader_oauth2_scheme)], db: Annotated[AsyncSession, Depends(get_db)]
) -> ReaderAccount | None:
    """Resolve the reader JWT if present and valid, else None.

    For endpoints that work for anonymous users too (e.g. public comment
    creation): a missing/invalid reader token just yields no reader identity
    rather than a 401. The token is strictly reader-scoped (aud=x-blog-reader,
    enforced by get_current_reader), so an admin token never resolves here
    either.
    """
    if not token:
        return None
    try:
        # Reuse get_current_reader's decode + audience + version checks (passing
        # the token/db positionally bypasses the Depends defaults).
        return await get_current_reader(token, db)
    except HTTPException:
        return None
