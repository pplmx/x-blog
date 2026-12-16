"""Site settings key/values and boolean helpers."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app import models

# Persisted settings keys are whitelisted: clients can't enumerate or write
# arbitrary rows. The backup restore path and the admin settings endpoint share
# this vocabulary and canonicalizer so a restored snapshot cannot introduce a
# key/value the live endpoint would reject.
KNOWN_BOOLEAN_SETTINGS: frozenset[str] = frozenset({"auto_approve_reader_comments"})
_BOOLEAN_TRUE = frozenset({"1", "true", "yes", "on"})
_BOOLEAN_FALSE = frozenset({"0", "false", "no", "off"})


def canonical_boolean_setting(key: str, raw: str) -> str:
    """Validate a known boolean setting and normalize it to ``true``/``false``."""
    if key not in KNOWN_BOOLEAN_SETTINGS:
        raise ValueError("Unknown setting")
    if not isinstance(raw, str):
        raise ValueError("value must be a boolean string")
    normalized = raw.strip().lower()
    if normalized in _BOOLEAN_TRUE:
        return "true"
    if normalized in _BOOLEAN_FALSE:
        return "false"
    raise ValueError("value must be a boolean string")


async def get_site_setting(db: AsyncSession, key: str) -> str | None:
    """Read a persisted site setting by key, or None if it has never been set."""
    row = await db.get(models.SiteSetting, key)
    return row.value if row is not None else None


async def upsert_site_setting(
    db: AsyncSession,
    key: str,
    value: str,
    *,
    commit: bool = True,
) -> models.SiteSetting:
    """Persist (insert or overwrite) a site setting, returning the row.

    ``commit=False`` lets a caller (backup restore) keep the upsert inside its
    own all-or-nothing transaction; the admin endpoint keeps the default.
    """
    row = await db.get(models.SiteSetting, key)
    if row is None:
        row = models.SiteSetting(key=key, value=value)
        db.add(row)
    else:
        row.value = value
    if commit:
        await db.commit()
        await db.refresh(row)
    return row


async def boolean_setting(db: AsyncSession, key: str, env_fallback: bool) -> bool:
    """Resolve a boolean site setting: persisted value wins, else env fallback.

    ``env_fallback`` is the operator's env default (e.g. the
    AUTO_APPROVE_READER_COMMENTS flag); a persisted row overrides it so the admin
    can flip policy at runtime."""
    raw = await get_site_setting(db, key)
    if raw is None:
        return env_fallback
    return raw.strip().lower() in {"1", "true", "yes", "on"}
