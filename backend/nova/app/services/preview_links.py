"""Shared lifecycle helpers for post and static-page preview links.

Both preview-link tables carry the same creator/credential bookkeeping
(``created_by_id``, ``creator_token_version``, ``revoked_at``, ``expires_at``);
these helpers centralize the revocation and creator-access rules so posts and
pages cannot drift on security behavior.
"""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.repositories._base import utc_now_naive


async def list_active_links(
    db: AsyncSession,
    link_model: Any,
    owner_attr: str,
    owner_id: int,
    extra_conditions: list[Any] | None = None,
) -> list[Any]:
    """Active links for one owner: unrevoked, unexpired, creator still an admin
    at the same credential epoch, newest first."""
    owner_col = getattr(link_model, owner_attr)
    stmt = (
        select(link_model)
        .join(auth.User, auth.User.id == link_model.created_by_id)
        .where(
            owner_col == owner_id,
            link_model.revoked_at.is_(None),
            link_model.expires_at > utc_now_naive(),
            auth.User.role.in_(auth.ADMIN_ROLES),
            func.coalesce(auth.User.token_version, 0) == link_model.creator_token_version,
            *(extra_conditions or []),
        )
        .order_by(link_model.created_at.desc(), link_model.id.desc())
    )
    return list((await db.execute(stmt)).scalars().all())


async def creator_access_valid(db: AsyncSession, link_model: Any, link: Any) -> bool:
    """Return True while the issuing admin still holds access at the same
    credential epoch. On denial, permanently revoke every outstanding link that
    creator issued (so restoring the role later cannot revive them)."""
    creator = await db.get(auth.User, link.created_by_id)
    if (
        creator is not None
        and creator.role in auth.ADMIN_ROLES
        and (creator.token_version or 0) == link.creator_token_version
    ):
        return True
    await db.execute(
        update(link_model)
        .where(
            link_model.created_by_id == link.created_by_id,
            link_model.revoked_at.is_(None),
        )
        .values(revoked_at=utc_now_naive())
    )
    await db.commit()
    return False


async def revoke_link(
    db: AsyncSession,
    link_model: Any,
    owner_attr: str,
    owner_id: int,
    link_id: int,
) -> bool:
    """Revoke one link scoped to its owner; False when absent or cross-owner."""
    owner_col = getattr(link_model, owner_attr)
    link = (
        await db.execute(select(link_model).where(link_model.id == link_id, owner_col == owner_id))
    ).scalar_one_or_none()
    if link is None:
        return False
    if link.revoked_at is None:
        link.revoked_at = utc_now_naive()
        await db.commit()
    return True


async def revoke_links(
    db: AsyncSession,
    link_model: Any,
    owner_attr: str,
    owner_id: int,
    *,
    commit: bool,
) -> int:
    """Revoke every active link for one owner; returns the revoked count."""
    owner_col = getattr(link_model, owner_attr)
    result = cast(
        CursorResult[Any],
        await db.execute(
            update(link_model)
            .where(owner_col == owner_id, link_model.revoked_at.is_(None))
            .values(revoked_at=utc_now_naive())
        ),
    )
    if commit:
        await db.commit()
    return int(result.rowcount or 0)
