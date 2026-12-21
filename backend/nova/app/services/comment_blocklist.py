"""Comment spam blocklist service: CRUD and content matching."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.content.comment_blocklist import (
    MAX_RULE_COUNT,
    content_matches_rules,
    normalize_block_rule_value,
)
from app.core.exceptions import AppException, ErrorCode
from app.repositories.comment_block_rules import (
    DuplicateCommentBlockRuleError,
    count_comment_block_rules,
    create_comment_block_rule,
    delete_comment_block_rule,
    find_comment_block_rule,
    get_comment_block_rule,
    list_comment_block_rule_pairs,
    list_comment_block_rules,
)

__all__ = [
    "content_is_blocked",
    "create_rule",
    "delete_rule",
    "get_rule",
    "list_rules",
]


async def list_rules(db: AsyncSession) -> list[models.CommentBlockRule]:
    return await list_comment_block_rules(db)


async def get_rule(db: AsyncSession, rule_id: int) -> models.CommentBlockRule | None:
    return await get_comment_block_rule(db, rule_id)


async def create_rule(db: AsyncSession, kind: str, value: str) -> models.CommentBlockRule:
    normalized = normalize_block_rule_value(kind, value)
    if await find_comment_block_rule(db, kind, normalized) is not None:
        raise AppException(ErrorCode.DUPLICATE_NAME, "Block rule already exists", status_code=409)
    if await count_comment_block_rules(db) >= MAX_RULE_COUNT:
        raise AppException(
            ErrorCode.VALIDATION_ERROR,
            f"Block rule limit reached (max {MAX_RULE_COUNT})",
            status_code=422,
        )
    try:
        return await create_comment_block_rule(db, kind, normalized)
    except DuplicateCommentBlockRuleError as exc:
        raise AppException(ErrorCode.DUPLICATE_NAME, "Block rule already exists", status_code=409) from exc


async def delete_rule(db: AsyncSession, rule_id: int) -> bool:
    return await delete_comment_block_rule(db, rule_id)


async def content_is_blocked(db: AsyncSession, content: str) -> bool:
    if not content:
        return False
    rules = await list_comment_block_rule_pairs(db)
    if not rules:
        return False
    return content_matches_rules(rules, content)
