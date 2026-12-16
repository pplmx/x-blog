"""Comment spam blocklist rule data access."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models


class DuplicateCommentBlockRuleError(ValueError):
    """A concurrent insert hit the (kind, value) unique constraint."""


async def list_comment_block_rules(db: AsyncSession) -> list[models.CommentBlockRule]:
    return list(
        (
            await db.execute(
                select(models.CommentBlockRule).order_by(models.CommentBlockRule.kind, models.CommentBlockRule.value)
            )
        ).scalars()
    )


async def get_comment_block_rule(db: AsyncSession, rule_id: int) -> models.CommentBlockRule | None:
    return await db.get(models.CommentBlockRule, rule_id)


async def find_comment_block_rule(db: AsyncSession, kind: str, value: str) -> models.CommentBlockRule | None:
    return (
        (
            await db.execute(
                select(models.CommentBlockRule).where(
                    models.CommentBlockRule.kind == kind,
                    models.CommentBlockRule.value == value,
                )
            )
        )
        .scalars()
        .first()
    )


async def count_comment_block_rules(db: AsyncSession) -> int:
    return (await db.execute(select(func.count()).select_from(models.CommentBlockRule))).scalar() or 0


async def create_comment_block_rule(db: AsyncSession, kind: str, value: str) -> models.CommentBlockRule:
    row = models.CommentBlockRule(kind=kind, value=value)
    db.add(row)
    try:
        await db.commit()
        await db.refresh(row)
    except IntegrityError as exc:
        await db.rollback()
        raise DuplicateCommentBlockRuleError("Block rule already exists") from exc
    return row


async def delete_comment_block_rule(db: AsyncSession, rule_id: int) -> bool:
    row = await db.get(models.CommentBlockRule, rule_id)
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    return True


async def list_comment_block_rule_pairs(db: AsyncSession) -> list[tuple[str, str]]:
    rows = (await db.execute(select(models.CommentBlockRule.kind, models.CommentBlockRule.value))).all()
    return [(kind, value) for kind, value in rows]
