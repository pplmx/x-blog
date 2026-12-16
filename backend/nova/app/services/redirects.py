"""Manual slug-redirect management plus shared redirect validation helpers.

Automatic redirects are captured by ``record_slug_redirect`` at re-slug time.
This module owns the admin-facing manual CRUD surface and the pure validation
rules shared with backup restore: slug shape, live-slug conflicts, target
existence, and one-hop acyclic chains for enabled redirects.
"""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas

REDIRECT_KINDS = frozenset({"post", "series", "page"})

_ENTITY_MODELS: dict[str, type[models.Post] | type[models.Page] | type[models.Series]] = {
    "post": models.Post,
    "page": models.Page,
    "series": models.Series,
}


class RedirectValidationError(ValueError):
    """The proposed redirect is structurally invalid (422)."""


class RedirectConflictError(ValueError):
    """The proposed redirect duplicates an existing row or live slug (409)."""


def valid_redirect_slug(kind: str, value: object) -> bool:
    """Whether ``value`` is a valid public slug for ``kind``.

    Mirrors the entity schemas: bounded length, SLUG_PATTERN, no control
    characters, and post slugs cannot be all-digit (the public post route
    resolves numeric segments as ids first).
    """
    if not isinstance(value, str) or len(value) > 200:
        return False
    if schemas.SLUG_PATTERN.fullmatch(value) is None:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return False
    return not (kind == "post" and value.isascii() and value.isdigit())


def redirect_map_problem(mapping: dict[str, str], start: str) -> str | None:
    """Return ``"cycle"`` / ``"chain"`` for a redirect graph, else None."""
    seen: set[str] = set()
    hops = 0
    current = start
    while current in mapping:
        if current in seen:
            return "cycle"
        seen.add(current)
        hops += 1
        current = mapping[current]
    return "chain" if hops > 1 else None


async def _entity_exists(db: AsyncSession, kind: str, slug: str) -> bool:
    model = _ENTITY_MODELS[kind]
    row = (await db.execute(select(model.id).where(model.slug == slug).limit(1))).scalar_one_or_none()
    return row is not None


async def _validate_redirect_config(
    db: AsyncSession,
    *,
    kind: str,
    old_slug: str,
    new_slug: str,
    enabled: bool,
    current_id: int | None = None,
) -> None:
    if kind not in REDIRECT_KINDS:
        raise RedirectValidationError(f"Unsupported redirect kind: {kind!r}")
    if not valid_redirect_slug(kind, old_slug):
        raise RedirectValidationError(f"old_slug is not a valid {kind} slug")
    if not valid_redirect_slug(kind, new_slug):
        raise RedirectValidationError(f"new_slug is not a valid {kind} slug")
    if old_slug == new_slug:
        raise RedirectValidationError("A redirect cannot point at itself")

    duplicate_stmt = select(models.SlugRedirect).where(
        models.SlugRedirect.kind == kind,
        models.SlugRedirect.old_slug == old_slug,
    )
    if current_id is not None:
        duplicate_stmt = duplicate_stmt.where(models.SlugRedirect.id != current_id)
    duplicate = (await db.execute(duplicate_stmt)).scalars().first()
    if duplicate is not None:
        origin = "manual" if duplicate.is_manual else "automatic"
        raise RedirectConflictError(f"An {origin} redirect for {kind} slug '{old_slug}' already exists")

    if await _entity_exists(db, kind, old_slug):
        raise RedirectConflictError(f"Old slug '{old_slug}' is already used by a live {kind}")

    # Build the active redirect graph before target existence so a proposed
    # edge onto another redirect reports the clear loop/chain error rather than
    # a generic "unknown target" (the target is a redirect, not a live entity).
    rows = list((await db.execute(select(models.SlugRedirect).where(models.SlugRedirect.kind == kind))).scalars())
    mapping: dict[str, str] = {}
    for row in rows:
        if current_id is not None and row.id == current_id:
            continue
        if row.enabled:
            mapping[row.old_slug] = row.new_slug
    if enabled:
        mapping[old_slug] = new_slug
    for start in mapping:
        problem = redirect_map_problem(mapping, start)
        if problem == "cycle":
            raise RedirectValidationError(f"Redirect loop detected for {kind} slug '{start}'")
        if problem == "chain":
            raise RedirectValidationError(f"Redirect chains are not allowed for {kind} slug '{start}'")

    if not await _entity_exists(db, kind, new_slug):
        raise RedirectValidationError(f"Redirect target {kind} slug '{new_slug}' does not exist")


async def list_redirects(
    db: AsyncSession,
    *,
    kind: str | None = None,
    q: str | None = None,
    target: str | None = None,
    enabled: bool | None = None,
    is_manual: bool | None = None,
    page: int = 1,
    limit: int = 20,
) -> tuple[list[models.SlugRedirect], int]:
    stmt = select(models.SlugRedirect)
    if kind:
        stmt = stmt.where(models.SlugRedirect.kind == kind)
    if target:
        stmt = stmt.where(models.SlugRedirect.new_slug == target)
    if enabled is not None:
        stmt = stmt.where(models.SlugRedirect.enabled.is_(enabled))
    if is_manual is not None:
        stmt = stmt.where(models.SlugRedirect.is_manual.is_(is_manual))
    if q and q.strip():
        escaped = q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        stmt = stmt.where(
            or_(
                func.lower(models.SlugRedirect.old_slug).like(pattern, escape="\\"),
                func.lower(models.SlugRedirect.new_slug).like(pattern, escape="\\"),
            )
        )
    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar() or 0)
    rows = list(
        (
            await db.execute(stmt.order_by(models.SlugRedirect.id.desc()).offset((page - 1) * limit).limit(limit))
        ).scalars()
    )
    return rows, total


async def get_redirect(db: AsyncSession, redirect_id: int) -> models.SlugRedirect | None:
    return await db.get(models.SlugRedirect, redirect_id)


async def create_redirect(
    db: AsyncSession,
    *,
    kind: str,
    old_slug: str,
    new_slug: str,
    enabled: bool = True,
) -> models.SlugRedirect:
    await _validate_redirect_config(
        db,
        kind=kind,
        old_slug=old_slug,
        new_slug=new_slug,
        enabled=enabled,
    )
    row = models.SlugRedirect(
        kind=kind,
        old_slug=old_slug,
        new_slug=new_slug,
        is_manual=True,
        enabled=enabled,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise RedirectConflictError(f"A redirect for {kind} slug '{old_slug}' already exists") from exc
    await db.refresh(row)
    return row


async def update_redirect(
    db: AsyncSession,
    row: models.SlugRedirect,
    *,
    kind: str | None = None,
    old_slug: str | None = None,
    new_slug: str | None = None,
    enabled: bool | None = None,
) -> models.SlugRedirect:
    final_kind = kind if kind is not None else row.kind
    final_old = old_slug if old_slug is not None else row.old_slug
    final_new = new_slug if new_slug is not None else row.new_slug
    final_enabled = enabled if enabled is not None else bool(row.enabled)
    await _validate_redirect_config(
        db,
        kind=final_kind,
        old_slug=final_old,
        new_slug=final_new,
        enabled=final_enabled,
        current_id=row.id,
    )
    row.kind = final_kind
    row.old_slug = final_old
    row.new_slug = final_new
    row.enabled = final_enabled
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise RedirectConflictError(f"A redirect for {final_kind} slug '{final_old}' already exists") from exc
    await db.refresh(row)
    return row


async def toggle_redirect(db: AsyncSession, row: models.SlugRedirect) -> models.SlugRedirect:
    """Flip a redirect's enabled state, validating before re-enabling it."""
    if row.enabled:
        row.enabled = False
        await db.commit()
        await db.refresh(row)
        return row
    return await update_redirect(db, row, enabled=True)


async def delete_redirect(db: AsyncSession, row: models.SlugRedirect) -> None:
    await db.delete(row)
    await db.commit()
