"""Static-page data access shared by the public and admin page surfaces."""

from __future__ import annotations

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models


async def list_published_pages(
    db: AsyncSession,
    language: str | None = None,
) -> list[models.Page]:
    stmt = select(models.Page).where(models.Page.published.is_(True))
    if language:
        stmt = stmt.where(models.Page.language == language)
    result = await db.execute(stmt.order_by(models.Page.title.asc(), models.Page.id.asc()))
    return list(result.scalars().all())


async def count_published_pages(db: AsyncSession) -> int:
    return int(
        (await db.execute(select(func.count(models.Page.id)).where(models.Page.published.is_(True)))).scalar() or 0
    )


async def get_published_page_by_slug(
    db: AsyncSession,
    slug: str,
) -> models.Page | None:
    result = await db.execute(
        select(models.Page).where(
            models.Page.slug == slug,
            models.Page.published.is_(True),
        )
    )
    return result.scalar_one_or_none()


async def list_admin_pages(
    db: AsyncSession,
    language: str | None = None,
) -> list[models.Page]:
    stmt = select(models.Page).order_by(models.Page.updated_at.desc(), models.Page.id.desc())
    if language:
        stmt = stmt.where(models.Page.language == language)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_page_by_id(db: AsyncSession, page_id: int) -> models.Page | None:
    return await db.get(models.Page, page_id)


async def get_page_by_slug(db: AsyncSession, slug: str) -> models.Page | None:
    result = await db.execute(select(models.Page).where(models.Page.slug == slug))
    return result.scalar_one_or_none()


async def delete_page_rows(db: AsyncSession, page: models.Page) -> None:
    """Delete one page and its revision/preview-link children (caller commits)."""
    await db.execute(delete(models.PageRevision).where(models.PageRevision.page_id == page.id))
    await db.execute(delete(models.PagePreviewLink).where(models.PagePreviewLink.page_id == page.id))
    await db.execute(
        delete(models.SlugRedirect).where(
            models.SlugRedirect.kind == "page",
            or_(
                models.SlugRedirect.old_slug == page.slug,
                models.SlugRedirect.new_slug == page.slug,
            ),
        )
    )
    await db.delete(page)
