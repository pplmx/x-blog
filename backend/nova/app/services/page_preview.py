"""Lifecycle authority for shareable static-page preview links.

Mirrors post preview links for draft-only static pages: signed JWTs carry a
unique ``jti`` and the corresponding ``page_preview_links`` row is the
revocation/lifecycle authority. Any failure resolves to ``None`` so the public
route answers a uniform 404 without an existence oracle.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models
from app.repositories._base import utc_now_naive

__all__ = [
    "create_preview_link",
    "list_active_preview_links",
    "resolve_preview_link",
    "revoke_all_preview_links",
    "revoke_preview_link",
    "revoke_preview_links_for_page",
]


async def create_preview_link(
    db: AsyncSession,
    page: models.Page,
    creator: auth.User,
) -> tuple[models.PagePreviewLink, str, datetime]:
    """Persist a page preview link row and return ``(link, token, expires_at_utc)``."""
    if page.published:
        raise ValueError("Only draft pages can be previewed")
    expires_at = auth.page_preview_expires_at()
    expires_at_naive = expires_at.astimezone(UTC).replace(tzinfo=None)
    jti = uuid.uuid4().hex
    token = auth.create_page_preview_token(page.id, jti=jti, expires_at=expires_at)
    link = models.PagePreviewLink(
        page_id=page.id,
        jti=jti,
        language=page.language,
        slug=page.slug,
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
    page: models.Page,
) -> list[models.PagePreviewLink]:
    """Active links for one draft page: unrevoked, unexpired, matching
    language/slug, and created by an account that still holds admin access at
    the same credential epoch."""
    if page.published:
        return []
    rows = (
        await db.execute(
            select(models.PagePreviewLink)
            .join(auth.User, auth.User.id == models.PagePreviewLink.created_by_id)
            .where(
                models.PagePreviewLink.page_id == page.id,
                models.PagePreviewLink.language == page.language,
                models.PagePreviewLink.slug == page.slug,
                models.PagePreviewLink.revoked_at.is_(None),
                models.PagePreviewLink.expires_at > utc_now_naive(),
                auth.User.role.in_(auth.ADMIN_ROLES),
                func.coalesce(auth.User.token_version, 0) == models.PagePreviewLink.creator_token_version,
            )
            .order_by(
                models.PagePreviewLink.created_at.desc(),
                models.PagePreviewLink.id.desc(),
            )
        )
    ).scalars()
    return list(rows)


async def revoke_preview_link(db: AsyncSession, page_id: int, link_id: int) -> bool:
    """Revoke one link scoped to ``page_id``; False when absent or cross-page."""
    link = (
        await db.execute(
            select(models.PagePreviewLink).where(
                models.PagePreviewLink.id == link_id,
                models.PagePreviewLink.page_id == page_id,
            )
        )
    ).scalar_one_or_none()
    if link is None:
        return False
    if link.revoked_at is None:
        link.revoked_at = utc_now_naive()
        await db.commit()
    return True


async def revoke_preview_links_for_page(db: AsyncSession, page_id: int) -> int:
    """Mark every active preview link for one page revoked without committing."""
    result = cast(
        CursorResult[Any],
        await db.execute(
            update(models.PagePreviewLink)
            .where(
                models.PagePreviewLink.page_id == page_id,
                models.PagePreviewLink.revoked_at.is_(None),
            )
            .values(revoked_at=utc_now_naive())
        ),
    )
    return int(result.rowcount or 0)


async def revoke_all_preview_links(db: AsyncSession, page_id: int) -> int:
    """Revoke every active link for one page; returns the count."""
    count = await revoke_preview_links_for_page(db, page_id)
    await db.commit()
    return count


async def resolve_preview_link(db: AsyncSession, token: str) -> models.Page | None:
    """Return the previewable draft page for a token, or None for every failure."""
    claims = auth.decode_page_preview_token(token)
    if claims is None:
        return None
    link = (
        await db.execute(select(models.PagePreviewLink).where(models.PagePreviewLink.jti == claims.jti))
    ).scalar_one_or_none()
    if link is None or link.page_id != claims.page_id:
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
        # changed / account gone). Permanently revoke this creator's links so
        # restoring the role later cannot revive them.
        await db.execute(
            update(models.PagePreviewLink)
            .where(
                models.PagePreviewLink.created_by_id == link.created_by_id,
                models.PagePreviewLink.revoked_at.is_(None),
            )
            .values(revoked_at=utc_now_naive())
        )
        await db.commit()
        return None
    page = await db.get(models.Page, link.page_id)
    if page is None or page.published:
        return None
    if page.language != link.language or page.slug != link.slug:
        return None
    return page
