"""Lifecycle authority for shareable post preview links.

Tokens are signed JWTs carrying a unique ``jti``; this module keeps the
corresponding ``post_preview_links`` rows so admins can list and revoke links,
and so link validity follows post state plus the creator's credential epoch
(``token_version``) and current admin role. Every invalid case resolves to the
same ``None``/404 at the public route (no post-existence oracle).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import func, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models
from app.repositories._base import post_status, utc_now_naive
from app.services import posts as posts_service

__all__ = [
    "create_preview_link",
    "list_active_preview_links",
    "resolve_preview_link",
    "revoke_all_preview_links",
    "revoke_preview_link",
]


async def create_preview_link(
    db: AsyncSession,
    post: models.Post,
    creator: auth.User,
) -> tuple[models.PostPreviewLink, str, datetime]:
    """Persist a preview link row and return ``(link, token, expires_at_utc)``.

    ``expires_at_utc`` is timezone-aware for the API response; the row stores
    the naive-UTC wall clock used by every schema timestamp column.
    """
    preview_status = post_status(post)
    if preview_status == "published":
        raise ValueError("Only drafts and scheduled posts can be previewed")
    expires_at = auth.post_preview_expires_at()
    expires_at_naive = expires_at.astimezone(UTC).replace(tzinfo=None)
    jti = uuid.uuid4().hex
    token = auth.create_post_preview_token(
        post.id,
        preview_status,
        jti=jti,
        expires_at=expires_at,
    )
    link = models.PostPreviewLink(
        post_id=post.id,
        jti=jti,
        status=preview_status,
        language=post.language,
        slug=post.slug,
        created_by_id=creator.id,
        creator_token_version=creator.token_version or 0,
        created_at=utc_now_naive(),
        expires_at=expires_at_naive,
    )
    db.add(link)
    await db.commit()
    await db.refresh(link)
    return link, token, expires_at


async def list_active_preview_links(
    db: AsyncSession,
    post: models.Post,
) -> list[models.PostPreviewLink]:
    """Active links for one post: unrevoked, unexpired, status-matching,
    and created by an account that still holds admin access at the same
    credential epoch."""
    current_status = post_status(post)
    if current_status not in {"draft", "scheduled"}:
        return []
    rows = (
        await db.execute(
            select(models.PostPreviewLink)
            .join(auth.User, auth.User.id == models.PostPreviewLink.created_by_id)
            .where(
                models.PostPreviewLink.post_id == post.id,
                models.PostPreviewLink.status == current_status,
                or_(
                    models.PostPreviewLink.language.is_(None),
                    models.PostPreviewLink.language == post.language,
                ),
                or_(
                    models.PostPreviewLink.slug.is_(None),
                    models.PostPreviewLink.slug == post.slug,
                ),
                models.PostPreviewLink.revoked_at.is_(None),
                models.PostPreviewLink.expires_at > utc_now_naive(),
                auth.User.role.in_(auth.ADMIN_ROLES),
                func.coalesce(auth.User.token_version, 0) == models.PostPreviewLink.creator_token_version,
            )
            .order_by(
                models.PostPreviewLink.created_at.desc(),
                models.PostPreviewLink.id.desc(),
            )
        )
    ).scalars()
    return list(rows)


async def revoke_preview_link(db: AsyncSession, post_id: int, link_id: int) -> bool:
    """Revoke one link scoped to ``post_id``; False when absent or cross-post.

    Idempotent for an already-revoked link of the same post.
    """
    link = (
        await db.execute(
            select(models.PostPreviewLink).where(
                models.PostPreviewLink.id == link_id,
                models.PostPreviewLink.post_id == post_id,
            )
        )
    ).scalar_one_or_none()
    if link is None:
        return False
    if link.revoked_at is None:
        link.revoked_at = utc_now_naive()
        await db.commit()
    return True


async def revoke_all_preview_links(db: AsyncSession, post_id: int) -> int:
    """Revoke every currently unrevoked link for one post; returns the count."""
    result = cast(
        CursorResult[Any],
        await db.execute(
            update(models.PostPreviewLink)
            .where(
                models.PostPreviewLink.post_id == post_id,
                models.PostPreviewLink.revoked_at.is_(None),
            )
            .values(revoked_at=utc_now_naive())
        ),
    )
    await db.commit()
    return int(result.rowcount or 0)


async def resolve_preview_link(db: AsyncSession, token: str) -> models.Post | None:
    """Return the previewable post for a token, or None for every failure mode."""
    claims = auth.decode_post_preview_token(token)
    if claims is None:
        return None
    link = (
        await db.execute(select(models.PostPreviewLink).where(models.PostPreviewLink.jti == claims.jti))
    ).scalar_one_or_none()
    if link is None:
        return None
    if link.post_id != claims.post_id or link.status != claims.status:
        return None
    if link.revoked_at is not None or link.expires_at <= utc_now_naive():
        return None
    creator = await db.get(auth.User, link.created_by_id)
    if (
        creator is None
        or creator.role not in auth.ADMIN_ROLES
        or (creator.token_version or 0) != link.creator_token_version
    ):
        # The issuing admin lost access (role removed / credential epoch
        # changed / account gone). Revoke this creator's outstanding links
        # permanently so restoring the role later cannot revive them.
        await db.execute(
            update(models.PostPreviewLink)
            .where(
                models.PostPreviewLink.created_by_id == link.created_by_id,
                models.PostPreviewLink.revoked_at.is_(None),
            )
            .values(revoked_at=utc_now_naive())
        )
        await db.commit()
        return None
    post = await posts_service.get_post(db, link.post_id)
    if post is None or post_status(post) != link.status:
        return None
    if link.language is not None and post.language != link.language:
        return None
    if link.slug is not None and post.slug != link.slug:
        return None
    return post
