"""
Posts service: post read/write/list/detail orchestration (archive, related, subscriptions, views, likes).
"""

from __future__ import annotations

from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth, models, schemas
from app.content.search_index import replace_post_search_bigrams
from app.repositories._base import (
    _POST_CHILD_TABLES,
    _reload_post_eager,
    is_publicly_visible,
    post_status,
)
from app.repositories._base import (
    _populate_post_metrics as populate_post_metrics,
)
from app.repositories.notifications import (
    maybe_notify_due_scheduled_posts_throttled as maybe_notify_due_scheduled_posts,
)
from app.repositories.posts import (
    _snapshot_revision,
    clear_stale_slug_redirect,
    get_adjacent_posts,
    get_archive,
    get_popular_posts,
    get_post,
    get_post_by_slug,
    get_post_revision,
    get_posts,
    get_related_posts,
    get_trending_posts,
    increment_likes,
    increment_views,
    post_exists,
    resolve_public_post_slug,
    resolve_slug_redirect,
)
from app.repositories.subscriptions import (
    add_comment_subscription,
    add_guest_comment_subscription,
    confirm_guest_comment_subscription,
    get_comment_subscription,
    get_guest_comment_subscription_by_token,
    remove_comment_subscription,
    set_guest_thread_digest,
    unsubscribe_guest_comment_subscription,
)
from app.services import post_lifecycle
from app.services import translations as translations_service

__all__ = [
    "add_comment_subscription",
    "add_guest_comment_subscription",
    "clone_post",
    "confirm_guest_comment_subscription",
    "create_post",
    "delete_post",
    "get_adjacent_posts",
    "get_archive",
    "get_comment_subscription",
    "get_guest_comment_subscription_by_token",
    "get_popular_posts",
    "get_post",
    "get_post_by_slug",
    "get_posts",
    "get_public_post",
    "get_related_posts",
    "get_trending_posts",
    "increment_likes",
    "increment_views",
    "is_publicly_visible",
    "maybe_notify_due_scheduled_posts",
    "populate_post_metrics",
    "post_exists",
    "post_status",
    "remove_comment_subscription",
    "resolve_public_post_slug",
    "resolve_slug_redirect",
    "restore_post_revision",
    "set_guest_thread_digest",
    "unsubscribe_guest_comment_subscription",
    "update_post",
]


async def get_public_post(db: AsyncSession, post_id: int) -> models.Post | None:
    """Post by id only when it is publicly visible, else ``None``."""
    post = await get_post(db, post_id)
    if post is None or not is_publicly_visible(post):
        return None
    return post


async def create_post(
    db: AsyncSession,
    post: schemas.PostCreate,
    author_id: int | None = None,
    *,
    translation_group_key: str | None = None,
    ai_assisted: bool = False,
) -> models.Post:
    category = None
    if post.category_id:
        category = (
            (await db.execute(select(models.Category).where(models.Category.id == post.category_id))).scalars().first()
        )
        if not category:
            raise ValueError(f"Category with id {post.category_id} not found")

    if post.series_id:
        series = (await db.execute(select(models.Series).where(models.Series.id == post.series_id))).scalars().first()
        if not series:
            raise ValueError(f"Series with id {post.series_id} not found")

    if author_id is not None:
        author = (await db.execute(select(auth.User).where(auth.User.id == author_id))).scalars().first()
        if not author:
            raise ValueError(f"Author with id {author_id} not found")

    group_key = translation_group_key
    if post.translation_of_id is not None:
        source = await db.get(models.Post, post.translation_of_id)
        if not source:
            raise translations_service.TranslationError("Translation source post not found")
        group_key = await translations_service.prepare_translation_for_new_post(db, source, post.language)
    elif group_key is not None:
        group_key = translations_service.validate_translation_group_key(group_key)
        await translations_service.ensure_language_available(db, group_key, post.language)

    # Resolve every tag in one query: the old per-tag SELECT issued N
    # round-trips for an N-tag post, and a per-new-tag flush meant another
    # write per novel tag. Missing tags join the session and are flushed once
    # with the post below (SQLAlchemy orders the tag INSERTs before the
    # association rows).
    tag_names = list(dict.fromkeys(post.tags))
    existing_tags = (
        (await db.execute(select(models.Tag).where(models.Tag.name.in_(tag_names)))).scalars().all()
        if tag_names
        else []
    )
    tags_by_name = {tag.name: tag for tag in existing_tags}
    tags = []
    for tag_name in tag_names:
        tag = tags_by_name.get(tag_name)
        if tag is None:
            tag = models.Tag(name=tag_name)
            db.add(tag)
            tags_by_name[tag_name] = tag
        tags.append(tag)

    db_post = models.Post(
        title=post.title,
        slug=post.slug,
        language=post.language,
        translation_group_key=group_key,
        ai_assisted=ai_assisted,
        content=post.content,
        excerpt=post.excerpt,
        published=post.published,
        pinned=post.pinned,
        comments_enabled=post.comments_enabled,
        publish_at=post.publish_at,
        category_id=post.category_id,
        series_id=post.series_id,
        series_order=post.series_order,
        cover_image=post.cover_image,
        author_id=author_id,
    )
    # Creating an already-published post is not a draft->published
    # transition: passing the post's own status as the "before" state keeps
    # an explicit publish_at (or None, which falls back to created_at) intact
    # while an explicit future date still schedules the post.
    post_lifecycle.apply_publish_transition(
        db_post,
        before_status="published" if db_post.published else None,
        published=db_post.published,
        publish_at_provided=True,
        publish_at=db_post.publish_at,
    )
    db_post.tags = tags
    db.add(db_post)
    try:
        await clear_stale_slug_redirect(db, "post", post.slug)
        # Flush once so db_post.id is available, then capture the initial
        # revision in the SAME transaction as the post, and commit once. A
        # single commit keeps the unit test that mocks commit/refresh valid
        # (clears the tags cache exactly once, no double-flush slug clash).
        await db.flush()
        await replace_post_search_bigrams(db, db_post)
        await _snapshot_revision(db, db_post)
        await db.commit()
        await db.refresh(db_post)
    except IntegrityError as exc:
        await db.rollback()
        if group_key and "translation_group" in str(exc.orig).lower():
            raise ValueError("Translation group already contains a post in this language") from exc
        raise ValueError(f"Slug '{post.slug}' already exists") from exc
    except Exception:
        await db.rollback()
        raise

    post_lifecycle.invalidate_post_caches()

    # A post created as immediately visible is a new post — fan out the
    # new-post push. Best effort, no-op when unconfigured. The lifecycle
    # helper stamps new_post_notified_at before dispatch so the fire-on-read
    # sweep (maybe_notify_due_scheduled_posts) never double-fires a post that
    # was already announced at write time.
    await post_lifecycle.announce_published_posts(db, [db_post])
    # Re-load relationships (tags/series/category) inside the session loop for
    # response serialization — async: post-commit lazy access raises
    # MissingGreenlet ( ).
    return await _reload_post_eager(db, db_post.id) or db_post


async def clone_post(db: AsyncSession, source: models.Post) -> models.Post:
    """Duplicate a post into a fresh draft.

    An editor running repeat-shaped content (weekly digests, release notes,
    episode templates) hand-copies the previous post for every sibling —
    tedious and error-prone. Clone copies the content-facing fields verbatim
    (title/content/excerpt/cover/category/tags/series membership + author
    attribution) into a NEW post, derives a unique ``{slug}-copy[-N]`` slug,
    and clears every publication-metadata field (published False, publish_at
    None, pinned False, zeroed views/likes) so the copy is a private draft
    that can neither leak nor announce itself. No comments/notifications are
    copied — a fresh draft has none.
    """
    base = source.slug
    slug = f"{base}-copy"
    n = 2
    while (await db.execute(select(models.Post).where(models.Post.slug == slug))).scalars().first():
        slug = f"{base}-copy-{n}"
        n += 1

    db_post = models.Post(
        title=source.title,
        slug=slug,
        language=source.language,
        ai_assisted=bool(source.ai_assisted),
        content=source.content,
        excerpt=source.excerpt,
        published=False,
        pinned=False,
        publish_at=None,
        category_id=source.category_id,
        series_id=source.series_id,
        series_order=source.series_order,
        cover_image=source.cover_image,
        author_id=source.author_id,
        comments_enabled=bool(source.comments_enabled),
        views=0,
        likes=0,
    )
    # Reuse the source's tag objects so the copy carries the same taxonomy
    # without creating shadow duplicates.
    post_lifecycle.apply_publish_transition(
        db_post,
        before_status=None,
        published=False,
        publish_at_provided=True,
        publish_at=None,
    )
    db_post.tags = list(source.tags)
    db.add(db_post)
    try:
        await clear_stale_slug_redirect(db, "post", slug)
        # Same single-commit shape as create_post: flush for the id, snapshot
        # the initial revision in the same transaction, commit once.
        await db.flush()
        await replace_post_search_bigrams(db, db_post)
        await _snapshot_revision(db, db_post)
        await db.commit()
        await db.refresh(db_post)
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError(f"Slug '{slug}' already exists") from exc
    except Exception:
        await db.rollback()
        raise

    post_lifecycle.invalidate_post_caches()

    # The copy is always a draft — no new-post fan-out (unlike create_post,
    # which announces an immediately-visible post). Re-load relationships so
    # response serialization (tags/series/category) has them in-loop (async:
    # post-commit lazy access raises MissingGreenlet, ).
    return await _reload_post_eager(db, db_post.id) or db_post


async def update_post(db: AsyncSession, post_id: int, post: schemas.PostUpdate) -> models.Post | None:
    db_post = await get_post(db, post_id)
    if not db_post:
        return None

    # Capture the lifecycle state before any field changes so the shared
    # transition helpers can detect status/language/slug transitions.
    before = post_lifecycle.capture_post_state(db_post)
    update_data = post.model_dump(exclude_unset=True)

    if update_data.get("language"):
        # A language edit can collide with an existing translation in the
        # group; validate before mutating anything so the write is atomic.
        await translations_service.ensure_language_change_available(db, db_post, update_data["language"])

    if "category_id" in update_data and update_data["category_id"] is not None:
        category = (
            (await db.execute(select(models.Category).where(models.Category.id == update_data["category_id"])))
            .scalars()
            .first()
        )
        if not category:
            raise ValueError(f"Category with id {update_data['category_id']} not found")

    if "series_id" in update_data and update_data["series_id"] is not None:
        series = (
            (await db.execute(select(models.Series).where(models.Series.id == update_data["series_id"])))
            .scalars()
            .first()
        )
        if not series:
            raise ValueError(f"Series with id {update_data['series_id']} not found")

    if "author_id" in update_data and update_data["author_id"] is not None:
        # Author reassignment: an id that
        # no longer exists would serialize author: null, 404 the writer
        # archive/RSS and silently miss the author-follow fan-out — same
        # stale-id contract as category_id/series_id above.
        author = (await db.execute(select(auth.User).where(auth.User.id == update_data["author_id"]))).scalars().first()
        if not author:
            raise ValueError(f"Author with id {update_data['author_id']} not found")

    if "tag_ids" in update_data:
        tag_id_list = update_data.pop("tag_ids")
        # Explicit null means "leave tags untouched" (matches the admin update
        # route); only a provided list replaces the association.
        if tag_id_list is not None:
            # Duplicate ids are redundant, not unknown tags; normalize before
            # comparing fetched rows against the requested length.
            tag_id_list = list(dict.fromkeys(tag_id_list))
            tags = (
                list((await db.execute(select(models.Tag).where(models.Tag.id.in_(tag_id_list)))).scalars())
                if tag_id_list
                else []
            )
            if tag_id_list and len(tags) != len(tag_id_list):
                # Same unknown-id contract as the admin route:
                # a deleted/stale selection is an error, not a silent drop from the
                # editor's save.
                missing = [tid for tid in tag_id_list if tid not in {t.id for t in tags}]
                raise ValueError(f"Tag(s) with id {missing} not found")
            db_post.tags = tags

    if "slug" in update_data:
        new_slug = update_data.pop("slug")
        if new_slug is not None:
            await post_lifecycle.apply_slug_change(db, db_post, new_slug)

    if "language" in update_data:
        language = update_data.pop("language")
        if language is not None:
            db_post.language = language

    published_value = update_data.pop("published", None)
    publish_at_provided = "publish_at" in update_data
    publish_at_value = update_data.pop("publish_at", None)

    # Nullable-clearable columns may be explicitly emptied; every other field
    # treats explicit null as "don't update" (matching the admin update route)
    # rather than writing None into a NOT NULL column and misreporting 409.
    clearable_fields = {"category_id", "series_id", "excerpt", "cover_image"}
    for field, value in update_data.items():
        if value is None and field not in clearable_fields:
            continue
        setattr(db_post, field, value)

    post_lifecycle.apply_publish_transition(
        db_post,
        before_status=before.status,
        published=published_value,
        publish_at_provided=publish_at_provided,
        publish_at=publish_at_value,
    )

    try:
        await post_lifecycle.revoke_stale_preview_links(db, [(db_post, before)])
        # Capture the updated content-facing bigrams in the same transaction
        # as the post row, then snapshot and commit once (single-commit
        # pattern).
        await replace_post_search_bigrams(db, db_post)
        await _snapshot_revision(db, db_post)
        await db.commit()
        await db.refresh(db_post)
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("Slug or unique constraint already exists") from exc
    except Exception:
        await db.rollback()
        raise

    post_lifecycle.invalidate_post_caches()

    # Only the transition into visibility fans out; the lifecycle helper's
    # durable stamp keeps the fire-on-read sweep from ever re-announcing it.
    after = post_lifecycle.capture_post_state(db_post)
    if not before.visible and after.visible:
        await post_lifecycle.announce_published_posts(db, [db_post])
    # Re-load relationships (tags/series/category) inside the session loop for
    # response serialization — async: post-commit lazy access raises
    # MissingGreenlet ( ).
    return await _reload_post_eager(db, db_post.id) or db_post


async def restore_post_revision(
    db: AsyncSession,
    post_id: int,
    revision_id: int,
) -> models.Post:
    """Apply a stored revision to the live post, snapshotting the current state
    first so the restore itself is part of the history (undo-able)."""
    db_post = await get_post(db, post_id)
    if not db_post:
        raise ValueError("Post not found")
    target = await get_post_revision(db, post_id, revision_id)
    if not target:
        raise ValueError("Revision not found")

    # A revision restore can change the content language; validate against the
    # translation group before snapshotting or mutating anything.
    await translations_service.ensure_language_change_available(db, db_post, target.language)
    if target.category_id is not None and await db.get(models.Category, target.category_id) is None:
        raise ValueError("Category no longer exists")
    if target.series_id is not None and await db.get(models.Series, target.series_id) is None:
        raise ValueError("Series no longer exists")

    before = post_lifecycle.capture_post_state(db_post)

    await _snapshot_revision(db, db_post)
    db_post.title = target.title
    await post_lifecycle.apply_slug_change(db, db_post, target.slug)
    db_post.language = target.language
    db_post.content = target.content
    db_post.excerpt = target.excerpt
    db_post.cover_image = target.cover_image
    db_post.category_id = target.category_id
    db_post.series_id = target.series_id
    db_post.series_order = target.series_order
    db_post.pinned = bool(target.pinned)
    post_lifecycle.apply_publish_transition(
        db_post,
        before_status=before.status,
        published=bool(target.published),
        publish_at_provided=True,
        publish_at=target.publish_at,
    )
    try:
        await post_lifecycle.revoke_stale_preview_links(db, [(db_post, before)])
        await replace_post_search_bigrams(db, db_post)
        await db.commit()
        # db.refresh() expires relationships; response serialization would
        # lazy-load category/tags via MissingGreenlet. Reload eagerly instead.
        reloaded = await get_post(db, post_id)
        if reloaded is None:
            raise ValueError("Post not found")
        db_post = reloaded
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("Slug or unique constraint already exists") from exc
    post_lifecycle.invalidate_post_caches()

    after = post_lifecycle.capture_post_state(db_post)
    if not before.visible and after.visible:
        await post_lifecycle.announce_published_posts(db, [db_post])
    return db_post


async def delete_post(db: AsyncSession, post_id: int) -> bool:
    db_post = await db.get(models.Post, post_id)
    if not db_post:
        return False
    group_key = db_post.translation_group_key
    # Dependent tables carry post_id as a plain integer with no DB-level FK and
    # no ORM cascade from Post (the additive-table convention, enforced
    # at the API layer) — delete them explicitly so a post delete never leaves
    # orphaned reader bookmarks / reading history / comment subscriptions /
    # per-day view rows behind. Comments and revisions cascade
    # through Post.comments/Post.revisions, so they are not listed here.
    for model, _col in _POST_CHILD_TABLES:
        await db.execute(delete(model).where(_col == post_id))
    await db.execute(
        delete(models.SlugRedirect).where(
            models.SlugRedirect.kind == "post",
            or_(
                models.SlugRedirect.old_slug == db_post.slug,
                models.SlugRedirect.new_slug == db_post.slug,
            ),
        )
    )
    await db.delete(db_post)
    await translations_service.cleanup_group_after_delete(db, group_key, post_id)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ValueError("Cannot delete post: it has dependent records") from exc
    post_lifecycle.invalidate_post_caches()
    return True
