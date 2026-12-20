"""Persistent admin audit log for security-sensitive mutations.

Every event stores a naive-UTC timestamp, actor id/role snapshot, a stable
action key, a human/natural-key target summary, and small redacted JSON
metadata. Failed mutations never reach ``record_audit_event`` (all callers
record only after the write commits), so failures are never recorded as
successes. Metadata is defensively scrubbed of credential-shaped keys/values
before storage.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models
from app.dates import inclusive_end_of_day, parse_bound
from app.repositories._base import utc_now_naive

# Stable action keys. The frontend localizes these keys (unknown keys fall back
# to displaying the raw key) and the audit API filters on them.
ACTION_BACKUP_RESTORE = "backup.restore"
ACTION_MEDIA_ARCHIVE_RESTORE = "media_archive.restore"
ACTION_MEDIA_DELETE = "media.delete"
ACTION_MEDIA_BATCH_DELETE = "media.batch_delete"
ACTION_MEDIA_CLEANUP = "media.cleanup"
ACTION_POST_DELETE = "post.delete"
ACTION_POST_BULK_STATUS = "post.bulk_status"
ACTION_POST_BULK_TAXONOMY = "post.bulk_taxonomy"
ACTION_CATEGORY_MERGE = "category.merge"
ACTION_TAG_MERGE = "tag.merge"
ACTION_POST_TEMPLATE_CREATE = "post_template.create"
ACTION_POST_TEMPLATE_UPDATE = "post_template.update"
ACTION_POST_TEMPLATE_DELETE = "post_template.delete"
ACTION_PAGE_DELETE = "page.delete"
ACTION_PREVIEW_LINK_MINT = "preview_link.mint"
ACTION_PREVIEW_LINK_REVOKE = "preview_link.revoke"
ACTION_PREVIEW_LINK_REVOKE_ALL = "preview_link.revoke_all"
ACTION_ADMIN_USER_CREATE = "admin_user.create"
ACTION_ADMIN_USER_UPDATE = "admin_user.update"
ACTION_ADMIN_USER_DELETE = "admin_user.delete"
ACTION_ADMIN_USER_ROLE_CHANGE = "admin_user.role_change"
ACTION_SITE_SETTING_UPDATE = "site_setting.update"
ACTION_SLUG_REDIRECT_CREATE = "slug_redirect.create"
ACTION_SLUG_REDIRECT_UPDATE = "slug_redirect.update"
ACTION_SLUG_REDIRECT_TOGGLE = "slug_redirect.toggle"
ACTION_SLUG_REDIRECT_DELETE = "slug_redirect.delete"
ACTION_ADMIN_PASSKEY_REGISTER = "admin_passkey.register"
ACTION_ADMIN_PASSKEY_DELETE = "admin_passkey.delete"
ACTION_WEBMENTION_APPROVE = "webmention.approve"
ACTION_WEBMENTION_REJECT = "webmention.reject"
ACTION_WEBMENTION_SEND = "webmention.send"
ACTION_WEBMENTION_DELETE = "webmention.delete"
ACTION_AI_TRANSLATION_GENERATE = "ai_translation.generate"
ACTION_AI_SUMMARY_GENERATE = "ai_summary.generate"
ACTION_AI_REVIEW_GENERATE = "ai_review.generate"
ACTION_PUBLICATION_MANIFEST_ISSUE = "publication_manifest.issue"
ACTION_PUBLICATION_MANIFEST_LEDGER_BACKFILL = "publication_manifest.ledger_backfill"

ALL_ACTIONS: tuple[str, ...] = (
    ACTION_BACKUP_RESTORE,
    ACTION_MEDIA_ARCHIVE_RESTORE,
    ACTION_MEDIA_DELETE,
    ACTION_MEDIA_BATCH_DELETE,
    ACTION_MEDIA_CLEANUP,
    ACTION_POST_DELETE,
    ACTION_POST_BULK_STATUS,
    ACTION_POST_BULK_TAXONOMY,
    ACTION_CATEGORY_MERGE,
    ACTION_TAG_MERGE,
    ACTION_POST_TEMPLATE_CREATE,
    ACTION_POST_TEMPLATE_UPDATE,
    ACTION_POST_TEMPLATE_DELETE,
    ACTION_PAGE_DELETE,
    ACTION_PREVIEW_LINK_MINT,
    ACTION_PREVIEW_LINK_REVOKE,
    ACTION_PREVIEW_LINK_REVOKE_ALL,
    ACTION_ADMIN_USER_CREATE,
    ACTION_ADMIN_USER_UPDATE,
    ACTION_ADMIN_USER_DELETE,
    ACTION_ADMIN_USER_ROLE_CHANGE,
    ACTION_SITE_SETTING_UPDATE,
    ACTION_SLUG_REDIRECT_CREATE,
    ACTION_SLUG_REDIRECT_UPDATE,
    ACTION_SLUG_REDIRECT_TOGGLE,
    ACTION_SLUG_REDIRECT_DELETE,
    ACTION_ADMIN_PASSKEY_REGISTER,
    ACTION_ADMIN_PASSKEY_DELETE,
    ACTION_WEBMENTION_APPROVE,
    ACTION_WEBMENTION_REJECT,
    ACTION_WEBMENTION_SEND,
    ACTION_WEBMENTION_DELETE,
    ACTION_AI_TRANSLATION_GENERATE,
    ACTION_AI_SUMMARY_GENERATE,
    ACTION_AI_REVIEW_GENERATE,
    ACTION_PUBLICATION_MANIFEST_ISSUE,
    ACTION_PUBLICATION_MANIFEST_LEDGER_BACKFILL,
)

MAX_TARGET_SUMMARY = 1000
MAX_METADATA_JSON = 4000
MAX_METADATA_STRING = 300
MAX_METADATA_LIST = 20
MAX_METADATA_KEYS = 30
MAX_METADATA_DEPTH = 3

# Key fragments that must never be persisted in an audit row. Matching is
# case-insensitive and substring-based so ``new_password`` / ``token_hash`` /
# ``accessToken`` are all caught.
_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "credential",
    "recovery",
    "private_key",
    "api_key",
    "apikey",
)

_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+\S+")


def _redact_text(value: str, *, max_length: int = MAX_METADATA_STRING) -> str:
    """Scrub credential-shaped substrings and bound the stored text length."""
    cleaned = _BEARER_RE.sub("Bearer [REDACTED]", value)
    cleaned = _JWT_RE.sub("[REDACTED]", cleaned)
    if len(cleaned) > max_length:
        return cleaned[: max_length - 1] + "…"
    return cleaned


def _sanitize_value(value: object, depth: int) -> object:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if depth >= MAX_METADATA_DEPTH:
        return _redact_text(str(value))
    if isinstance(value, dict):
        out: dict[str, object] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_METADATA_KEYS:
                break
            key_str = _redact_text(str(key), max_length=80)
            lowered = key_str.lower()
            if any(part in lowered for part in _SENSITIVE_KEY_PARTS):
                out[key_str] = "[REDACTED]"
            else:
                out[key_str] = _sanitize_value(item, depth + 1)
        return out
    if isinstance(value, list | tuple | set):
        items = list(value)
        sanitized = [_sanitize_value(item, depth + 1) for item in items[:MAX_METADATA_LIST]]
        if len(items) > MAX_METADATA_LIST:
            sanitized.append(f"+{len(items) - MAX_METADATA_LIST} more")
        return sanitized
    return _redact_text(str(value))


def sanitize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Return a bounded, credential-redacted copy suitable for persistence."""
    if not metadata:
        return {}
    sanitized = _sanitize_value(metadata, 0)
    result = sanitized if isinstance(sanitized, dict) else {"value": sanitized}
    if len(json.dumps(result, ensure_ascii=False, default=str)) > MAX_METADATA_JSON:
        return {"truncated": True, "keys": sorted(result)[:MAX_METADATA_KEYS]}
    return result


def _actor_fields(actor: auth.User | None) -> tuple[int | None, str]:
    if actor is None:
        return None, "system"
    role = actor.role or ("superuser" if actor.is_superuser else "editor")
    return actor.id, role


async def record_audit_event(
    db: AsyncSession,
    actor: auth.User | None,
    action: str,
    target_summary: str,
    metadata: dict[str, Any] | None = None,
    *,
    commit: bool = True,
    created_at: datetime | None = None,
) -> models.AuditLog:
    """Persist one successful security-sensitive mutation event."""
    actor_id, actor_role = _actor_fields(actor)
    summary = _redact_text(str(target_summary), max_length=MAX_TARGET_SUMMARY)
    clean_metadata = sanitize_metadata(metadata)
    row = models.AuditLog(
        created_at=created_at or utc_now_naive(),
        actor_id=actor_id,
        actor_role=actor_role,
        action=action[:80],
        target_summary=summary,
        metadata_json=json.dumps(clean_metadata, sort_keys=True, ensure_ascii=False, default=str),
    )
    db.add(row)
    if commit:
        await db.commit()
        await db.refresh(row)
    return row


def audit_log_to_dict(row: models.AuditLog) -> dict[str, object]:
    """Serialize one ORM row into the API response shape."""
    try:
        parsed = json.loads(row.metadata_json or "{}")
    except TypeError, ValueError:
        parsed = {}
    metadata = parsed if isinstance(parsed, dict) else {}
    return {
        "id": row.id,
        "created_at": row.created_at,
        "actor_id": row.actor_id,
        "actor_role": row.actor_role,
        "action": row.action,
        "target_summary": row.target_summary,
        "metadata": metadata,
    }


AUDIT_EXPORT_SCHEMA = "xblog.audit-log-export.v1"
AUDIT_EXPORT_MAX_ITEMS = 5000


def _filtered_audit_stmt(
    *,
    action: str | None = None,
    target: str | None = None,
    actor_id: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
):
    stmt = select(models.AuditLog)
    if action:
        stmt = stmt.where(models.AuditLog.action == action)
    if target:
        stmt = stmt.where(models.AuditLog.target_summary.icontains(target, autoescape=True))
    if actor_id is not None:
        stmt = stmt.where(models.AuditLog.actor_id == actor_id)
    start = parse_bound(date_from)
    end = parse_bound(inclusive_end_of_day(date_to)) if date_to else None
    if start is not None:
        stmt = stmt.where(models.AuditLog.created_at >= start)
    if end is not None:
        stmt = stmt.where(models.AuditLog.created_at <= end)
    return stmt


async def list_audit_logs(
    db: AsyncSession,
    *,
    action: str | None = None,
    target: str | None = None,
    actor_id: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> dict[str, object]:
    """Return newest-first audit events with exact total pagination."""
    stmt = _filtered_audit_stmt(
        action=action,
        target=target,
        actor_id=actor_id,
        date_from=date_from,
        date_to=date_to,
    )
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0)
    rows = (
        (
            await db.execute(
                stmt.order_by(models.AuditLog.created_at.desc(), models.AuditLog.id.desc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "items": [audit_log_to_dict(row) for row in rows],
        "pagination": {
            "total": total,
            "page": page,
            "limit": limit,
            "total_pages": (total + limit - 1) // limit if total > 0 else 0,
        },
    }


async def export_audit_logs(
    db: AsyncSession,
    *,
    action: str | None = None,
    target: str | None = None,
    actor_id: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, object]:
    """Return a filtered newest-first audit export capped at AUDIT_EXPORT_MAX_ITEMS."""
    stmt = _filtered_audit_stmt(
        action=action,
        target=target,
        actor_id=actor_id,
        date_from=date_from,
        date_to=date_to,
    )
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0)
    rows = (
        (
            await db.execute(
                stmt.order_by(models.AuditLog.created_at.desc(), models.AuditLog.id.desc()).limit(
                    AUDIT_EXPORT_MAX_ITEMS
                )
            )
        )
        .scalars()
        .all()
    )
    items = [audit_log_to_dict(row) for row in rows]
    return {
        "schema_version": AUDIT_EXPORT_SCHEMA,
        "exported_at": utc_now_naive(),
        "filters": {
            "action": action,
            "actor_id": actor_id,
            "target": target,
            "date_from": date_from,
            "date_to": date_to,
        },
        "total": total,
        "returned": len(items),
        "truncated": total > len(items),
        "items": items,
    }
