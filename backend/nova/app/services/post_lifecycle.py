"""Single authority for post lifecycle transitions.

Every backend write path that creates, edits, bulk-updates, imports, restores,
deletes, or re-links a post goes through the helpers here so the rules cannot
drift between endpoints:

- publishing normalizes ``publish_at`` (naive UTC; missing/future dates are
  stamped ``now`` when a publish transition is requested, while an explicit
  future date still schedules);
- drafting preserves stored dates/content/taxonomy/translations;
- status, language, or slug changes permanently revoke outstanding preview
  links in the same transaction;
- slug renames record the old->new redirect;
- public caches (posts, feeds, series, search, upload refs, taxonomy) are
  invalidated once after the commit;
- the new-post fan-out runs at most once per publish transition via the
  durable ``new_post_notified_at`` stamp (the stamp also suppresses the
  fire-on-read sweep for a post already announced by its write path);
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import or_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app import models
from app.infra.cache import (
    clear_categories_cache,
    clear_posts_list_cache,
    clear_tags_cache,
)
from app.repositories._base import (
    _reload_post_eager,
    is_publicly_visible,
    post_status,
    revoke_post_preview_links,
    utc_now_naive,
)
from app.repositories.notifications import fanout_published_post
from app.services.fanout_scheduling import enqueue_publish_fanout

logger = logging.getLogger(__name__)

__all__ = [
    "PostState",
    "announce_published_posts",
    "apply_publish_transition",
    "apply_slug_change",
    "capture_post_state",
    "invalidate_post_caches",
    "normalize_publish_at",
    "revoke_stale_preview_links",
]


@dataclass(frozen=True)
class PostState:
    """Post lifecycle snapshot captured before a mutation."""

    status: str
    visible: bool
    language: str
    slug: str


def capture_post_state(post: models.Post) -> PostState:
    """Capture the lifecycle-relevant fields before mutating a post."""
    return PostState(
        status=post_status(post),
        visible=is_publicly_visible(post),
        language=post.language,
        slug=post.slug,
    )


def normalize_publish_at(value: datetime | None) -> datetime | None:
    """Normalize an explicit publish_at to the naive-UTC storage domain."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def apply_publish_transition(
    post: models.Post,
    *,
    before_status: str | None,
    published: bool | None = None,
    publish_at_provided: bool = False,
    publish_at: datetime | None = None,
    now: datetime | None = None,
) -> None:
    """Apply one publish/draft/schedule transition consistently.

    ``before_status`` is the post's status before this mutation (``None`` for a
    newly created draft). ``publish_at_provided`` distinguishes an explicit
    client date (including an explicit ``None``) from an untouched field.

    Rules:
    - an explicit future ``publish_at`` is a schedule request and is kept;
    - a publish transition (``before_status`` not published, e.g. draft or
      scheduled) without an explicit future date stamps ``publish_at = now``
      when the stored value is missing or still in the future, so publishing is
      always immediately visible;
    - drafting or an unrelated edit preserves the stored date.
    """
    current_time = now or utc_now_naive()
    if published is not None:
        post.published = bool(published)
    if publish_at_provided:
        post.publish_at = normalize_publish_at(publish_at)

    # Leaving visibility (draft or scheduled-for-future) starts a fresh
    # notification cycle: clearing the stamp lets the scheduled sweep or a
    # later republish announce this post again.
    if not post.published:
        post.new_post_notified_at = None
        post.websub_notified_at = None
        return
    explicit_future = publish_at_provided and post.publish_at is not None and post.publish_at > current_time
    if explicit_future:
        post.new_post_notified_at = None
        post.websub_notified_at = None
        return
    # Only an explicit publish request (published=True) may stamp a missing/
    # future publish_at to now. A title/tag edit on an existing scheduled post
    # passes published=None and must leave its schedule untouched.
    if (
        published is True
        and before_status != "published"
        and (post.publish_at is None or post.publish_at > current_time)
    ):
        post.publish_at = current_time
    publish_at = post.publish_at
    if publish_at is not None and publish_at.tzinfo is not None:
        publish_at = publish_at.astimezone(UTC).replace(tzinfo=None)
    if publish_at is not None and publish_at > current_time:
        post.new_post_notified_at = None
        post.websub_notified_at = None


async def apply_slug_change(db: AsyncSession, post: models.Post, new_slug: str | None) -> bool:
    """Rename a post and record the redirect for its previous slug."""
    if not new_slug or new_slug == post.slug:
        return False
    # Local import breaks the repositories.posts <-> services.post_lifecycle
    # import cycle (repositories.posts uses the lifecycle helpers above).
    from app.repositories.posts import record_slug_redirect

    await record_slug_redirect(db, "post", post.slug, new_slug)
    post.slug = new_slug
    return True


async def revoke_stale_preview_links(
    db: AsyncSession,
    changes: Sequence[tuple[models.Post, PostState]],
) -> None:
    """Revoke preview links when status, language, or slug changed.

    No commit: revocation lands atomically with the post write that changed
    one of those fields. Revoked links never revive on a round-trip.
    """
    changed_ids: list[int] = []
    for post, before in changes:
        if post.id is None:
            continue
        after = capture_post_state(post)
        if after.status != before.status or after.language != before.language or after.slug != before.slug:
            changed_ids.append(post.id)
    await revoke_post_preview_links(db, changed_ids)


def invalidate_post_caches() -> None:
    """Drop every public read cache a post mutation can make stale.

    ``clear_posts_list_cache`` clears posts, feeds, series, search, and upload
    references (and bumps their shared-cache versions across workers);
    category/tag enumerations embed post counts, so they clear too.
    """
    clear_posts_list_cache()
    clear_categories_cache()
    clear_tags_cache()


async def announce_published_posts(
    db: AsyncSession,
    posts: Sequence[models.Post],
    log: logging.Logger | None = None,
) -> None:
    """Fire the new-post fan-out once for a post that just became visible.

    Callers pass only posts crossing from non-visible to visible (or a newly
    created visible post), so a draft -> published -> draft -> published cycle
    notifies followers for each legitimate publish transition. The durable
    ``new_post_notified_at`` stamp is committed before dispatch so the
    fire-on-read sweep and concurrent sweep workers cannot announce the same
    transition twice. Best-effort fan-out helpers never fail the publish.
    """
    active_logger = log or logger
    seen: set[int] = set()
    for post in posts:
        if post.id in seen:
            continue
        seen.add(post.id)
        if not is_publicly_visible(post):
            continue
        if post.id is None:
            continue
        now = utc_now_naive()
        # Atomic claim mirrors the scheduled-post sweep: a concurrent read
        # sweep (or another publisher) that already claimed this visibility
        # transition wins and this path must not fan out a second time.
        claimed = await db.execute(
            update(models.Post)
            .where(
                models.Post.id == post.id,
                models.Post.new_post_notified_at.is_(None),
                models.Post.published.is_(True),
                or_(
                    models.Post.publish_at.is_(None),
                    models.Post.publish_at <= now,
                ),
            )
            # Preserve updated_at: the claim is bookkeeping, not an edit to the
            # post's visible content (restore also depends on exact timestamps).
            .values(new_post_notified_at=now, updated_at=models.Post.updated_at)
            .returning(models.Post.id)
            .execution_options(synchronize_session=False)
        )
        if claimed.scalar_one_or_none() is None:
            continue
        await db.commit()
        set_committed_value(post, "new_post_notified_at", now)
        if await enqueue_publish_fanout(post.id):
            continue
        eager = await _reload_post_eager(db, post.id)
        if eager is None or not is_publicly_visible(eager):
            continue
        await fanout_published_post(db, eager, active_logger, unbounded_push=False)
