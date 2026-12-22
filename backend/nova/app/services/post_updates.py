"""Public, non-sensitive update summaries derived from published revisions.

Only snapshots that were publicly visible when captured are considered:
draft revisions and scheduled-post snapshots from before ``publish_at`` are
excluded. Entries expose field names and content line deltas, never titles,
bodies, excerpts, or other revision contents.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise

from sqlalchemy.ext.asyncio import AsyncSession

from app import models, schemas
from app.repositories._base import utc_now_naive
from app.repositories.posts import get_public_post_revisions
from app.services.revision_diff import diff_counts

PUBLIC_UPDATE_LIMIT = 5


@dataclass(frozen=True)
class _Snapshot:
    title: str
    slug: str
    language: str
    content: str
    excerpt: str | None
    cover_image: str | None
    category_id: int | None
    series_id: int | None
    series_order: int
    pinned: bool


def _snapshot_from_revision(revision: models.PostRevision) -> _Snapshot:
    return _Snapshot(
        title=revision.title,
        slug=revision.slug,
        language=revision.language,
        content=revision.content,
        excerpt=revision.excerpt,
        cover_image=revision.cover_image,
        category_id=revision.category_id,
        series_id=revision.series_id,
        series_order=revision.series_order,
        pinned=bool(revision.pinned),
    )


def _snapshot_from_post(post: models.Post) -> _Snapshot:
    return _Snapshot(
        title=post.title,
        slug=post.slug,
        language=post.language,
        content=post.content,
        excerpt=post.excerpt,
        cover_image=post.cover_image,
        category_id=post.category_id,
        series_id=post.series_id,
        series_order=post.series_order,
        pinned=bool(post.pinned),
    )


def _changed_fields(old: _Snapshot, new: _Snapshot) -> list[schemas.PostUpdateField]:
    fields: list[schemas.PostUpdateField] = []
    if old.title != new.title:
        fields.append("title")
    if old.content != new.content:
        fields.append("content")
    if old.excerpt != new.excerpt:
        fields.append("excerpt")
    if old.cover_image != new.cover_image:
        fields.append("cover_image")
    if old.category_id != new.category_id:
        fields.append("category")
    if old.series_id != new.series_id or old.series_order != new.series_order:
        fields.append("series")
    if old.slug != new.slug:
        fields.append("slug")
    if old.language != new.language:
        fields.append("language")
    if old.pinned != new.pinned:
        fields.append("pinned")
    return fields


def _entry(
    old: _Snapshot,
    new: _Snapshot,
    updated_at: datetime,
) -> schemas.PostUpdateEntry | None:
    fields = _changed_fields(old, new)
    if not fields:
        return None
    added = 0
    removed = 0
    if "content" in fields:
        added, removed = diff_counts(old.content, new.content)
    return schemas.PostUpdateEntry(
        updated_at=updated_at,
        changed_fields=fields,
        content_added_lines=added,
        content_removed_lines=removed,
    )


async def list_public_updates(
    db: AsyncSession,
    post: models.Post,
    limit: int = PUBLIC_UPDATE_LIMIT,
) -> list[schemas.PostUpdateEntry]:
    """Newest-first public update summary, bounded by ``limit``."""
    if limit <= 0:
        return []
    # One extra snapshot gives the oldest transition its baseline.
    revisions = await get_public_post_revisions(db, post.id, limit + 1)
    if not revisions:
        return []

    entries: list[schemas.PostUpdateEntry] = []
    newest = revisions[0]
    live_timestamp = post.updated_at or newest.created_at or utc_now_naive()
    live_entry = _entry(_snapshot_from_revision(newest), _snapshot_from_post(post), live_timestamp)
    if live_entry is not None:
        entries.append(live_entry)

    for newer, older in pairwise(revisions):
        if len(entries) >= limit:
            break
        timestamp = newer.created_at or older.created_at or live_timestamp
        entry = _entry(
            _snapshot_from_revision(older),
            _snapshot_from_revision(newer),
            timestamp,
        )
        if entry is not None:
            entries.append(entry)
    return entries[:limit]
