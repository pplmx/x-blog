"""Post translation-group lifecycle and visibility helpers.

A translation group is an opaque key stored on member posts. The unique index
``uq_posts_translation_group_language`` enforces at most one post per content
language in a group (raw SQL included), while the helpers here layer the
field-level validation, canonical group cleanup, and visibility rules used by
every write path (admin editor, public post writes, Markdown import, backup
restore, revision restore, and delete) plus the public article detail. The
model-independent mechanics live in ``translation_groups`` and are shared with
static pages.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.core.config import SUPPORTED_CONTENT_LANGUAGES, ContentLanguage
from app.repositories._base import is_publicly_visible, post_status
from app.services import post_lifecycle
from app.services import translation_groups as groups
from app.services.translation_groups import (
    TRANSLATION_GROUP_KEY_RE,
    TranslationError,
    is_valid_translation_group_key,
    new_translation_group_key,
    validate_translation_group_key,
)

# How far apart the two sides' ``updated_at`` timestamps may drift before the
# translation-health report flags the pair as stale (inclusive threshold:
# exactly 24 hours is already drift). Keep this in sync with docs/translations.md
# and the ``drift_threshold_hours`` value returned by the report.
TRANSLATION_DRIFT_HOURS = 24
TRANSLATION_DRIFT_THRESHOLD = timedelta(hours=TRANSLATION_DRIFT_HOURS)

__all__ = [
    "TRANSLATION_DRIFT_HOURS",
    "TRANSLATION_DRIFT_THRESHOLD",
    "TRANSLATION_GROUP_KEY_RE",
    "TranslationError",
    "admin_translations",
    "cleanup_group_after_delete",
    "clear_singleton_groups",
    "ensure_group_assignments_valid",
    "ensure_language_available",
    "ensure_language_change_available",
    "has_group_peer",
    "is_valid_translation_group_key",
    "link_existing_translation",
    "link_translation_by_reference",
    "missing_public_translation_languages",
    "new_translation_group_key",
    "prepare_translation_for_new_post",
    "public_translation_peer",
    "public_translations",
    "resolve_group_for_new_member",
    "translation_health",
    "unique_translation_slug",
    "unlink_post_translation",
    "unlink_translation",
    "validate_translation_group_key",
]


async def resolve_group_for_new_member(
    db: AsyncSession,
    group_key: str,
    language: str,
    exclude_ids: set[int] | None = None,
) -> bool:
    """Validate a post joining ``group_key`` and report whether peers exist.

    The single canonical duplicate-language check: every path that assigns a
    language to a grouped post (link, new translation, language change, import,
    and restore) resolves through this rule.
    """
    languages = await groups.group_member_languages(db, models.Post, group_key, exclude_ids)
    if language in languages:
        raise TranslationError(f"Translation group already contains a post in language '{language}'")
    return bool(languages)


async def ensure_language_available(
    db: AsyncSession,
    group_key: str,
    language: str,
    exclude_ids: set[int] | None = None,
) -> None:
    """Reject a second post in the same language within one translation group."""
    await groups.ensure_language_available(db, models.Post, "post", group_key, language, exclude_ids)


async def ensure_language_change_available(
    db: AsyncSession,
    post: models.Post,
    new_language: str | None,
) -> None:
    """Validate a post's target language against its group before mutating."""
    await groups.ensure_language_change_available(db, models.Post, "post", post, new_language)


def ensure_group_assignments_valid(
    assignments: Iterable[tuple[str, str | None]],
) -> None:
    """Reject duplicate languages within any group in a batch assignment."""
    groups.ensure_group_assignments_valid(assignments, noun="post")


async def prepare_translation_for_new_post(
    db: AsyncSession,
    source: models.Post,
    language: str,
) -> str:
    """Validate a new translation draft and return its group key.

    If the source is not paired yet, mint a key and attach it to the source so
    the new post joins the same group in the caller's transaction.
    """
    return await groups.prepare_translation_for_new_member(db, models.Post, "post", source, language)


async def link_existing_translation(
    db: AsyncSession,
    source: models.Post,
    target: models.Post,
) -> str:
    """Pair two existing posts as translations and commit the change."""
    return await groups.link_existing_translation(
        db,
        models.Post,
        "post",
        "posts",
        source,
        target,
        after_commit=post_lifecycle.invalidate_post_caches,
    )


async def link_translation_by_reference(
    db: AsyncSession,
    source_id: int,
    *,
    target_post_id: int | None = None,
    target_slug: str | None = None,
) -> tuple[models.Post, str]:
    """Resolve both posts and pair them atomically; missing posts are 422."""
    return await groups.link_translation_by_reference(
        db,
        models.Post,
        "post",
        "posts",
        source_id,
        target_id=target_post_id,
        target_slug=target_slug,
        after_commit=post_lifecycle.invalidate_post_caches,
    )


async def clear_singleton_groups(
    db: AsyncSession,
    group_keys: Iterable[str] | None = None,
) -> None:
    """Clear group keys left on a single-member group (caller commits).

    With ``group_keys=None`` every keyed group is normalized; backup restore
    uses that after rewriting snapshot assignments so a member moved out of a
    pair never leaves its former peer with an orphaned key.
    """
    await groups.clear_singleton_groups(db, models.Post, group_keys)


async def unlink_translation(db: AsyncSession, post: models.Post) -> None:
    """Remove one post from its translation group.

    A group is meaningful only while at least two posts share its key, so when
    at most one member remains its key is cleared as well (no orphan groups).
    """
    group_key = post.translation_group_key
    if not group_key:
        return
    post.translation_group_key = None
    await clear_singleton_groups(db, {group_key})
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise TranslationError("Could not unlink translation") from exc
    except Exception:
        await db.rollback()
        raise
    await db.refresh(post)
    post_lifecycle.invalidate_post_caches()


async def unlink_post_translation(db: AsyncSession, post_id: int) -> None:
    """Unpair a post by id; a missing post is a 422 conflict."""
    post = await db.get(models.Post, post_id)
    if post is None:
        raise TranslationError("Post not found")
    await unlink_translation(db, post)


async def cleanup_group_after_delete(
    db: AsyncSession,
    group_key: str | None,
    deleted_post_id: int,
) -> None:
    """Clear a group key from the last remaining member (caller commits)."""
    await groups.cleanup_group_after_delete(db, models.Post, group_key, deleted_post_id)


async def has_group_peer(db: AsyncSession, post: models.Post) -> bool:
    """True when another post shares this post's translation group."""
    return await groups.has_group_peer(db, models.Post, post)


async def public_translation_peer(db: AsyncSession, post: models.Post) -> models.Post | None:
    """Return one publicly-visible translation peer for side-by-side reading."""
    if not post.translation_group_key:
        return None
    rows = (
        (
            await db.execute(
                select(models.Post)
                .where(
                    models.Post.translation_group_key == post.translation_group_key,
                    models.Post.id != post.id,
                )
                .order_by(models.Post.language, models.Post.id)
            )
        )
        .scalars()
        .all()
    )
    return next((row for row in rows if is_publicly_visible(row)), None)


async def public_translations(db: AsyncSession, post: models.Post) -> list[dict[str, object]]:
    """Published language variants of ``post`` (never draft/scheduled/preview)."""
    if not post.translation_group_key:
        return []
    rows = (
        (
            await db.execute(
                select(models.Post)
                .where(
                    models.Post.translation_group_key == post.translation_group_key,
                    models.Post.id != post.id,
                )
                .order_by(models.Post.language, models.Post.id)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "language": row.language,
            "slug": row.slug,
            "title": row.title,
            "ai_assisted": bool(row.ai_assisted),
        }
        for row in rows
        if is_publicly_visible(row)
    ]


def missing_public_translation_languages(
    post: models.Post, published_translations: list[dict[str, object]]
) -> list[ContentLanguage]:
    """Supported languages missing from a grouped post's published set.

    Standalone posts (no translation group) return [] so the archive/listing
    chrome is not nagged on every untranslated article; a grouped post whose
    peer is still a draft/scheduled post exposes the missing language so the
    public page can explain the clear fallback to the available version.
    """
    if not post.translation_group_key:
        return []
    present = {post.language} | {str(item["language"]) for item in published_translations}
    return [language for language in SUPPORTED_CONTENT_LANGUAGES if language not in present]


async def admin_translations(
    db: AsyncSession,
    post: models.Post,
    *,
    include_self: bool = False,
) -> list[dict[str, object]]:
    """All group members (including drafts/scheduled) for the admin editor."""
    if not post.translation_group_key:
        return []
    rows = (
        (
            await db.execute(
                select(models.Post)
                .where(models.Post.translation_group_key == post.translation_group_key)
                .order_by(models.Post.language, models.Post.id)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": row.id,
            "title": row.title,
            "slug": row.slug,
            "language": row.language,
            "status": post_status(row),
            "ai_assisted": bool(row.ai_assisted),
        }
        for row in rows
        if include_self or row.id != post.id
    ]


async def unique_translation_slug(db: AsyncSession, base_slug: str, language: str) -> str:
    """Derive an unused ``<slug>-<lang>[-N]`` slug within the 200-char limit."""
    return await groups.unique_translation_slug(db, models.Post, base_slug, language, fallback="post")


def _naive_utc(value: datetime) -> datetime:
    """Normalize a (possibly aware) timestamp to the naive-UTC storage contract."""
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _health_post(post: models.Post) -> dict[str, object]:
    return {
        "id": post.id,
        "title": post.title,
        "slug": post.slug,
        "language": post.language,
        "status": post_status(post),
        "published": bool(post.published or False),
        "publish_at": _iso(post.publish_at),
        "created_at": _iso(post.created_at),
        "updated_at": _iso(post.updated_at),
        "editor_path": f"/admin/posts/{post.id}",
    }


async def translation_health(db: AsyncSession) -> dict[str, object]:
    """Review the bilingual health of every post translation group.

    A translation group is the set of posts sharing a non-NULL
    ``translation_group_key``. An unpaired post (NULL key) is reviewed as its own
    singleton group so untranslated posts surface as missing a counterpart
    rather than disappearing from the report. Group keys that have only one
    member are treated the same way.

    A group is reported when at least one issue applies:

    * ``missing_counterpart`` — a supported content language (zh/en) has no
      post in the group.
    * ``visibility_mismatch`` — members disagree on the editor-facing status
      (published / scheduled / draft), e.g. published content paired with a
      draft or scheduled counterpart.
    * ``drift`` — the newest and oldest ``updated_at`` timestamps differ by at
      least ``TRANSLATION_DRIFT_THRESHOLD`` (24 hours). Missing timestamps skip
      the drift check.

    Clean groups are excluded from ``findings`` but still counted in
    ``coverage``. The report reads all posts in one query and classifies in
    Python using the shared ``post_status`` helper, keeping SQLite and
    PostgreSQL behavior identical.
    """
    posts = list((await db.execute(select(models.Post).order_by(models.Post.id))).scalars().all())

    # Group keyed posts together; every NULL-key post is its own singleton group.
    keyed: dict[str, list[models.Post]] = {}
    keyed_order: list[str] = []
    groups_by_key: list[tuple[str | None, list[models.Post]]] = []
    for post in posts:
        key = post.translation_group_key
        if key:
            if key not in keyed:
                keyed[key] = []
                keyed_order.append(key)
            keyed[key].append(post)
        else:
            groups_by_key.append((None, [post]))
    groups_by_key.extend((key, keyed[key]) for key in keyed_order)

    findings: list[dict[str, object]] = []
    coverage = {
        "total_groups": len(groups_by_key),
        "total_posts": len(posts),
        "complete_groups": 0,
        "healthy_groups": 0,
        "flagged_groups": 0,
        "missing_counterpart_groups": 0,
        "visibility_mismatch_groups": 0,
        "drift_groups": 0,
    }

    for group_key, members in groups_by_key:
        members = sorted(members, key=lambda member: (member.language, member.id))
        languages = {member.language for member in members}
        missing_languages = [language for language in SUPPORTED_CONTENT_LANGUAGES if language not in languages]
        statuses = {post_status(member) for member in members}
        issues: list[str] = []
        if missing_languages:
            issues.append("missing_counterpart")
            coverage["missing_counterpart_groups"] += 1
        else:
            coverage["complete_groups"] += 1
        if len(statuses) > 1:
            issues.append("visibility_mismatch")
            coverage["visibility_mismatch_groups"] += 1

        timestamps = sorted(_naive_utc(member.updated_at) for member in members if member.updated_at is not None)
        drift_seconds = int((timestamps[-1] - timestamps[0]).total_seconds()) if len(timestamps) > 1 else None
        if drift_seconds is not None and drift_seconds >= int(TRANSLATION_DRIFT_THRESHOLD.total_seconds()):
            issues.append("drift")
            coverage["drift_groups"] += 1

        if not issues:
            coverage["healthy_groups"] += 1
            continue
        coverage["flagged_groups"] += 1
        findings.append(
            {
                "group_key": group_key,
                "issues": issues,
                "missing_languages": missing_languages,
                "drift_seconds": drift_seconds,
                "posts": [_health_post(member) for member in members],
            }
        )

    return {
        "drift_threshold_hours": TRANSLATION_DRIFT_HOURS,
        "coverage": coverage,
        "findings": findings,
    }
