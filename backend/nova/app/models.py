"""SQLAlchemy ORM models, typed in the SQLAlchemy 2.0 style.

``Mapped[...] = mapped_column(...)`` keeps instance attribute types precise
for ``ty``. Columns without ``nullable=False`` stay optional to match the
existing schema; tightening them requires a dedicated migration.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    event,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.content.post_templates import (
    MAX_TEMPLATE_DESCRIPTION_LEN,
    MAX_TEMPLATE_NAME_LEN,
    MAX_TEMPLATE_SLUG_LEN,
    MAX_TEMPLATE_TITLE_LEN,
)
from app.core.config import default_content_language
from app.core.database import Base
from app.core.database import NaiveUTCDateTime as DateTime
from app.media.media_metadata import MAX_ALT_TEXT_LENGTH, MAX_CAPTION_LENGTH

if TYPE_CHECKING:
    # ReaderAccount and User live in app.auth; import for type-checking only
    # so relationship annotations resolve without a runtime import cycle.
    from app.auth import ReaderAccount, User

post_tags = Table(
    "post_tags",
    Base.metadata,
    Column("post_id", Integer, ForeignKey("posts.id"), primary_key=True),
    Column("tag_id", Integer, ForeignKey("tags.id"), primary_key=True),
)


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(200), unique=True, index=True, nullable=False)
    language: Mapped[str] = mapped_column(
        String(8),
        nullable=False,
        default=default_content_language,
        server_default="zh",
        index=True,
    )
    # Translation pairing: posts in the same group are language variants of
    # one article. NULL = not linked; a unique index on (group, language)
    # enforces at most one post per language per group (NULL groups repeat
    # freely under SQLite and PostgreSQL unique semantics).
    translation_group_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Public transparency flag: true for language variants drafted with the
    # default-off AI translation endpoint; humans still review before publish.
    ai_assisted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Denormalized `reading_minutes(content)` maintained on every ORM insert /
    # update so list/feed queries never materialize the full body. Nullable so
    # raw-SQL rows remain readable; readers fall back to the content estimate.
    reading_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    excerpt: Mapped[str | None] = mapped_column(String(500))
    published: Mapped[bool | None] = mapped_column(Boolean, default=False, index=True)
    pinned: Mapped[bool | None] = mapped_column(Boolean, default=False)
    # Per-post comments on/off: an operator closes the door on a
    # post's comments (stale content, privacy, high-noise threads) without
    # deleting the conversation or disabling comments site-wide. Existing
    # comments stay visible; only new comment creation is gated (comments.py).
    comments_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    publish_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    # Durable exactly-once stamp for the new-post fan-out:
    # set the moment a post that became publicly visible without ever being
    # announced is claimed by the fire-on-read sweep (or immediately at write
    # time when created/updated already-visible). NULL before first claim;
    # a non-NULL value means followers were already notified, so the sweep and
    # the write-time fan-out never double-fire.
    new_post_notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Durable stamp for the default-off WebSub publisher: set after the hub
    # accepts a publish notification covering this newly-visible post, so the
    # periodic worker never announces the same post twice.
    websub_notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        index=True,
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), index=True)
    cover_image: Mapped[str | None] = mapped_column(String(500), nullable=True)
    views: Mapped[int | None] = mapped_column(Integer, default=0, index=True)
    likes: Mapped[int | None] = mapped_column(Integer, default=0)

    # No DB-level FOREIGN KEY on series_id, by design: the
    # series migration is entirely additive per and SQLite's alembic
    # dialect can't add an FK column to an existing table without batch-mode
    # table recreation. Referential integrity is enforced at the ORM layer
    # (the service layer validates series on create/update and unlinks posts on
    # series delete), so the join below is declared explicitly instead.
    series_id: Mapped[int | None] = mapped_column(Integer, index=True)
    series_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)
    # Author attribution: the admin user who wrote the post.
    # Plain integer + ORM-level relationship, no DB-level FK — the same
    # additive rationale as series_id (SQLite alembic can't add FK-carrying
    # columns to existing tables, enforced at the ORM layer). NULL on
    # pre-attribution posts; the public byline only renders when the author has
    # chosen a public pen name (User.display_name), so admin login usernames
    # never reach the public surface.
    author_id: Mapped[int | None] = mapped_column(Integer, index=True)
    # lazy="selectin" so list serialization loads every row's author in one
    # extra query (WHERE id IN (...)) instead of N+1 per post — no joinedload
    # bookkeeping needed at the ~a dozen PostList-producing query sites. The
    # explicit primaryjoin is required (like series_id) because author_id is a
    # plain integer with no DB-level FK.
    author: Mapped[User | None] = relationship(
        "User",
        primaryjoin="Post.author_id == User.id",
        foreign_keys="Post.author_id",
        lazy="selectin",
    )

    category: Mapped[Category | None] = relationship("Category", back_populates="posts")
    tags: Mapped[list[Tag]] = relationship("Tag", secondary=post_tags, back_populates="posts")
    series: Mapped[Series | None] = relationship(
        "Series",
        back_populates="posts",
        primaryjoin="Post.series_id == Series.id",
        foreign_keys="Post.series_id",
    )
    comments: Mapped[list[Comment]] = relationship(
        "Comment",
        back_populates="post",
        cascade="all, delete-orphan",
    )
    revisions: Mapped[list[PostRevision]] = relationship(
        "PostRevision",
        back_populates="post",
        cascade="all, delete-orphan",
        order_by="desc(PostRevision.id)",
        # post_id is a plain integer (no DB-level FK, SQLite-safe additive
        # convention), so the ORM join must be explicit — same as the
        # series_id relationship above.
        primaryjoin="Post.id == PostRevision.post_id",
        foreign_keys="PostRevision.post_id",
    )

    __table_args__ = (
        Index(
            "uq_posts_translation_group_language",
            "translation_group_key",
            "language",
            unique=True,
        ),
        Index("ix_posts_published_created_at", "published", "created_at"),
        Index("ix_posts_series_order", "series_id", "series_order"),
    )


def _sync_post_reading_minutes(_mapper: object, _connection: object, target: Post) -> None:
    """Persist `schemas.reading_minutes(content)` whenever a Post is written."""
    from sqlalchemy import inspect as sa_inspect

    from app.schemas import reading_minutes

    state = sa_inspect(target)
    if state is not None and "content" in state.unloaded:
        # Counter/flag-only UPDATE on a row loaded with deferred content: keep
        # the persisted estimate instead of triggering an async lazy load.
        return
    target.reading_minutes = reading_minutes(target.content)


event.listen(Post, "before_insert", _sync_post_reading_minutes)
event.listen(Post, "before_update", _sync_post_reading_minutes)


class PostRevision(Base):
    """An immutable snapshot of a post's editable fields.

    Captured on every admin create/update (and before a restore, so a restore
    is itself part of the history / undo-able). Lets the author view and
    restore any past state — per-post version history on top of the whole-blog
    backup. Additive table; the FK is a plain integer + ORM-level
    relationship (SQLite alembic can't add FK-carrying columns to existing
    tables), with cascade enforced at the ORM layer.
    """

    __tablename__ = "post_revisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    post_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(200), nullable=False)
    language: Mapped[str] = mapped_column(
        String(8),
        nullable=False,
        default=default_content_language,
        server_default="zh",
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    excerpt: Mapped[str | None] = mapped_column(String(500))
    cover_image: Mapped[str | None] = mapped_column(String(500))
    category_id: Mapped[int | None] = mapped_column(Integer)
    series_id: Mapped[int | None] = mapped_column(Integer)
    series_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)
    publish_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    pinned: Mapped[bool | None] = mapped_column(Boolean, default=False)
    published: Mapped[bool | None] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        index=True,
    )

    post: Mapped[Post] = relationship(
        "Post",
        back_populates="revisions",
        primaryjoin="PostRevision.post_id == Post.id",
        foreign_keys="PostRevision.post_id",
    )


class PostManifest(Base):
    """An immutable, signed snapshot of a post's public publication state.

    Append-only per post (unique post_id + version). Canonical JSON is stored
    verbatim so the Ed25519 signature can be verified without re-serializing;
    publication_sha256 enables idempotent re-issuance and manifest_sha256
    chains each version to its predecessor. Plain post_id (additive-table
    convention, no DB-level FK); post deletion purges rows explicitly.
    """

    __tablename__ = "post_manifests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    post_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    publication_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_json: Mapped[str] = mapped_column(Text, nullable=False)
    signature: Mapped[str] = mapped_column(String(128), nullable=False)
    key_id: Mapped[str] = mapped_column(String(80), nullable=False)
    public_key: Mapped[str] = mapped_column(String(64), nullable=False)
    signed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    __table_args__ = (
        UniqueConstraint("post_id", "version", name="uq_post_manifests_post_version"),
        Index("ix_post_manifests_post_version", "post_id", "version"),
    )


class PublicationLedgerEntry(Base):
    """One signed, hash-chained entry in the local publication ledger.

    Every newly issued post manifest appends one entry in the same transaction.
    Entries form a global append-only chain (``sequence`` 1..N, each entry's
    ``previous_entry_hash`` links to the prior entry) and are retained even
    when the referenced post or manifest is later deleted, preserving a local
    tamper-evident publication history without any external service.
    """

    __tablename__ = "publication_ledger_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_json: Mapped[str] = mapped_column(Text, nullable=False)
    signature: Mapped[str] = mapped_column(String(128), nullable=False)
    key_id: Mapped[str] = mapped_column(String(80), nullable=False)
    public_key: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    __table_args__ = (Index("ix_publication_ledger_entries_entry_hash", "entry_hash"),)


class PostPreviewLink(Base):
    """One issued shareable preview link for a draft/scheduled post.

    The signed JWT carries the row's ``jti``; the row is the revocation and
    lifecycle authority so a link can be listed, revoked individually or in
    bulk, and bound to the creator's credential epoch (``token_version``) and
    current admin role. New additive table, no DB-level FK (same convention
    as post_revisions); post/user deletion purges rows explicitly.
    """

    __tablename__ = "post_preview_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    post_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    jti: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    # Post status at mint time (draft | scheduled); the token claim must match
    # both the row and the current post status.
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    # Language and slug at mint time. A link only resolves while the post still
    # matches all three (status/language/slug); lifecycle mutations also revoke
    # outstanding rows. NULL on rows minted before this binding was added.
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    slug: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_by_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    # Creator's users.token_version at mint time: a password change bumps it
    # and invalidates outstanding links without needing a token scan.
    creator_token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)

    posts: Mapped[list[Post]] = relationship("Post", back_populates="category")


class CategoryFollow(Base):
    """A reader following a category.

    Durable, reader-level intent (cross-device, unlike the per-device new-post
    category pin on PushSubscription ): a follow with notify=true
    is fanned out in new-post dispatch for that category, and appears in the
    reader's Followed-categories list. ``notify`` decouples tracking from push
    (mirrors SeriesFollow). Additive table, no DB-level FK on
    the columns (SQLite alembic can't add FK-carrying columns to existing
    tables); integrity enforced at the API layer.
    """

    __tablename__ = "category_follows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    category_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    notify: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("reader_id", "category_id", name="uq_category_follows_reader_category"),)

    category: Mapped[Category | None] = relationship(
        "Category",
        primaryjoin="CategoryFollow.category_id == Category.id",
        foreign_keys="CategoryFollow.category_id",
    )


class TagFollow(Base):
    """A reader following a tag.

    Mirrors CategoryFollow: durable reader-level intent
    (cross-device) with a notify true/false that fans out new-post dispatch for
    that tag (a post's tags come from the post_tags junction) and decouples
    tracking from push. Tags are the fine-grained subscription axis categories
    are too coarse for — a reader follows ``rust``, not a whole taxonomy.
    Additive table, no DB-level FK on the columns (SQLite alembic can't add
    FK-carrying columns to existing tables); integrity enforced at
    the API layer.
    """

    __tablename__ = "tag_follows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    tag_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    notify: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("reader_id", "tag_id", name="uq_tag_follows_reader_tag"),)

    tag: Mapped[Tag | None] = relationship(
        "Tag",
        primaryjoin="TagFollow.tag_id == Tag.id",
        foreign_keys="TagFollow.tag_id",
    )


class SearchLog(Base):
    """Aggregated public search-term analytics.

    One row per normalized (lowercased, trimmed) query with a counter, a
    zero-result counter, and the last-searched time. Aggregate-only and never
    linked to a reader, so it is privacy-safe while giving the operator
    visibility into what visitors look for and what finds nothing. Additive
    table; no DB-level FK needed.
    """

    __tablename__ = "search_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    query: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    zero_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_searched_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class PostSearchBigram(Base):
    """Distinct CJK bigrams per post, for optional search-route narrowing.

    This is an accelerator, not the source of truth: a post with no rows is
    treated as unindexed and remains a candidate, so an empty or partially
    backfilled table can only make routing less aggressive, never hide a
    matching post. Rows are replaced transactionally on every post write.
    """

    __tablename__ = "post_search_bigrams"

    post_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bigram: Mapped[str] = mapped_column(String(8), primary_key=True)

    __table_args__ = (Index("ix_post_search_bigrams_bigram_post", "bigram", "post_id"),)


class SearchIndexState(Base):
    """Whether the post bigram sidecar has been fully backfilled.

    The router only skips the unindexed-post safety union when this is true;
    the backfill script flips it after a successful full refresh. A missing
    row is treated as not ready, so tests/partially migrated databases keep
    the conservative candidate superset.
    """

    __tablename__ = "search_index_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ready: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)

    posts: Mapped[list[Post]] = relationship("Post", secondary=post_tags, back_populates="tags")


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"), nullable=False, index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("comments.id"), nullable=True)
    nickname: Mapped[str] = mapped_column(String(50), nullable=False)
    email: Mapped[str | None] = mapped_column(String(100))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Bounded plain-text excerpt quoted from the post body or parent comment.
    # Rendered escaped (never through the Markdown HTML pipeline) so it cannot
    # smuggle markup/XSS into the thread; optional and does not affect replies.
    quote: Mapped[str | None] = mapped_column(String(300), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(50))
    is_approved: Mapped[bool | None] = mapped_column(Boolean, default=True, index=True)
    # Admin reply: immediately approved and badged as "author" in the thread.
    is_author_reply: Mapped[bool | None] = mapped_column(Boolean, default=False)
    # Moderator-selected featured comment: shown with a badge and ordered first
    # on the public thread; cleared whenever the comment leaves approval.
    is_featured: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # Comment upvotes (atomic increment only).
    likes: Mapped[int] = mapped_column(Integer, default=0, nullable=False, server_default="0")
    # Last moderation review time (approve or reject); NULL means pending.
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # First time the comment became public; prevents duplicate fan-out on re-approval.
    notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Last author edit time; NULL if never edited.
    edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    # Authenticated author (from reader JWT), NULL for anonymous comments;
    # email lives on reader_accounts or the anonymous email column.
    reader_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # Anonymous-comment "email me on reply" opt-in (signed-in readers use account prefs).
    reply_notify_email: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false(), default=False)
    # One-time unsubscribe token for guest reply email; NULL when opted out.
    reply_notify_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Backup restore idempotency key (`{post_slug}#{ordinal}`).
    import_key: Mapped[str | None] = mapped_column(String(100), nullable=True)

    post: Mapped[Post] = relationship("Post", back_populates="comments")
    parent: Mapped[Comment | None] = relationship("Comment", remote_side=[id], backref="replies")
    # Reader account that authored the comment (None for anonymous). No DB FK on
    # reader_id (additive column per SQLite alembic can't add an
    # FK-carrying column to an existing table); the join is explicit, mirroring
    # the ReaderBookmark/Series pattern.
    reader: Mapped[ReaderAccount | None] = relationship(
        "ReaderAccount",
        primaryjoin="Comment.reader_id == ReaderAccount.id",
        foreign_keys="Comment.reader_id",
    )
    # Votes/accusations die with their comment: CommentLike/CommentFlag are
    # additive tables with a plain-integer comment_id (no DB-level FK),
    # so without an ORM cascade removing a comment — directly, via bulk_delete,
    # or as part of a post delete — stranded rows permanently referenced a
    # deleted comment_id (deep-dive). ORM-level delete-orphan
    # mirrors the Post->Comment/PostRevision cascade convention (models.py:118).
    comment_likes: Mapped[list[CommentLike]] = relationship(
        "CommentLike",
        cascade="all, delete-orphan",
        primaryjoin="Comment.id == CommentLike.comment_id",
        foreign_keys="CommentLike.comment_id",
    )
    comment_flags: Mapped[list[CommentFlag]] = relationship(
        "CommentFlag",
        cascade="all, delete-orphan",
        primaryjoin="Comment.id == CommentFlag.comment_id",
        foreign_keys="CommentFlag.comment_id",
    )

    __table_args__ = (
        Index(
            "ix_comments_post_approved_featured_created",
            "post_id",
            "is_approved",
            "is_featured",
            "created_at",
        ),
        Index("ix_comments_approved_created", "is_approved", "created_at"),
    )


class Webmention(Base):
    """A verified external mention awaiting or carrying moderation status.

    Additive table with a plain-integer post_id (no DB-level FK, matching the
    other post-child tables); delete_post purges rows explicitly. Rows are
    only created by the default-off Webmention receiver after the source page
    is fetched and verified to link the target post.
    """

    __tablename__ = "webmentions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    post_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    target_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    source_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    source_ip: Mapped[str | None] = mapped_column(String(50), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="pending",
        server_default="pending",
        index=True,
    )
    reject_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("post_id", "source_url", name="uq_webmentions_post_source"),)

    post: Mapped[Post | None] = relationship(
        "Post",
        primaryjoin="Webmention.post_id == Post.id",
        foreign_keys="Webmention.post_id",
        viewonly=True,
    )


class WebmentionOutbox(Base):
    """Recorded outbound Webmention attempts for explicit admin-triggered sends.

    One row per (post, target) pair: repeated explicit sends/retries bump
    attempts and refresh the status/error fields. Additive table with a
    plain-integer post_id; delete_post purges rows with the other post children.
    """

    __tablename__ = "webmention_outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    post_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    target_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    endpoint_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="pending",
        server_default="pending",
        index=True,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )

    __table_args__ = (UniqueConstraint("post_id", "target_url", name="uq_webmention_outbox_post_target"),)

    post: Mapped[Post | None] = relationship(
        "Post",
        primaryjoin="WebmentionOutbox.post_id == Post.id",
        foreign_keys="WebmentionOutbox.post_id",
        viewonly=True,
    )


class CommentFlag(Base):
    """A reader flagging a comment for moderation.

    One flag per comment per visitor is enforced by the unique (comment_id,
    ip_key) pair, so repeated clicks by the same person are idempotent and the
    moderator sees a count of distinct reporters, not click spam. Additive table,
    no DB-level FK on the columns (SQLite alembic can't add FK-carrying columns
    to existing tables).
    """

    __tablename__ = "comment_flags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    comment_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    # Proxy-aware source key (same resolver as the rate limiter / stored ip).
    ip_key: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("comment_id", "ip_key", name="uq_comment_flags_comment_ip"),)


class CommentLike(Base):
    """A visitor liking a comment for the "most helpful" ranking.

    Mirrors CommentFlag: one like per comment per visitor enforced by the
    unique (comment_id, ip_key) pair, so repeated clicks by the same person are
    idempotent and the like count means distinct supporters, not click spam.
    Previously the count++ was guarded only by browser localStorage (abuse-
    hardening gap flagged in security review) — server-side dedupe now matches
    the flag dedupe. Additive table, no DB-level FK.
    """

    __tablename__ = "comment_likes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    comment_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    # Proxy-aware source key (same resolver as the rate limiter / stored ip).
    ip_key: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("comment_id", "ip_key", name="uq_comment_likes_comment_ip"),)


class CommentBlockRule(Base):
    """A normalized keyword or domain blocked from public comments.

    Rules are stored in canonical form (see ``app.content.comment_blocklist``), so the
    unique (kind, value) pair rejects case-insensitive duplicates at the DB
    boundary too. Comments matching any rule are stored unapproved for normal
    moderator review regardless of the verified-reader auto-approve setting.
    Additive table, no DB-level FK.
    """

    __tablename__ = "comment_block_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[str] = mapped_column(String(253), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("kind", "value", name="uq_comment_block_rules_kind_value"),)


class BookmarkFolder(Base):
    """A reader's bookmark folder/collection.

    One folder per reader with a unique (reader_id, name) pair, so a reader
    can organize saved posts by topic/project. Additive table, no DB-level FK
    (SQLite alembic can't add FK-carrying columns to existing tables);
    ownership is enforced at the API layer.
    """

    __tablename__ = "bookmark_folders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    # Per-folder opt-in for the anonymous reading-list share page: default OFF
    # so existing folders stay private until the owner explicitly publishes one.
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("reader_id", "name", name="uq_bookmark_folders_reader_name"),)


class ReaderBookmark(Base):
    """A reader's saved post (cloud-synced bookmarks).

    ``reader_accounts.id`` ↔ ``posts.id`` pair is unique (one bookmark per
    post per reader). An optional ``folder_id`` files the save into a
    BookmarkFolder. Referential integrity is enforced at
    the ORM layer and by a DB-level unique constraint on the pair; the
    migration creates the table/additive column entirely additively.
    """

    __tablename__ = "reader_bookmarks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    post_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    folder_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # Queue state: done separates "saved to read later"
    # from "already read / keep this". Defaults false so every existing bookmark
    # reads as To-read until the reader marks it done. Folders classify by
    # topic; this tracks the queue.
    done: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (
        UniqueConstraint("reader_id", "post_id", name="uq_reader_bookmarks_reader_post"),
        Index("ix_reader_bookmarks_reader_created_post", "reader_id", "created_at", "post_id"),
        Index(
            "ix_reader_bookmarks_reader_folder_done_created",
            "reader_id",
            "folder_id",
            "done",
            "created_at",
        ),
    )

    # No DB-level FK on the columns (SQLite alembic can't add FK-carrying
    # columns to existing tables) — the join is declared explicitly,
    # mirroring the Post.series_id pattern. Ownership/folder validity is
    # enforced at the API layer.
    post: Mapped[Post] = relationship(
        "Post",
        primaryjoin="ReaderBookmark.post_id == Post.id",
        foreign_keys="ReaderBookmark.post_id",
    )
    folder: Mapped[BookmarkFolder | None] = relationship(
        "BookmarkFolder",
        primaryjoin="ReaderBookmark.folder_id == BookmarkFolder.id",
        foreign_keys="ReaderBookmark.folder_id",
    )


class ReaderPostLike(Base):
    """A signed-in reader's like of a post (cloud-synced likes).

    Guest likes are anonymous + client-local (useLikes dedups in localStorage);
    a signed-in reader's like is durable here so it survives the
    device, can be un-liked (decrementing the public count), and is listed on
    the reader's "liked posts" surface — mirroring ReaderBookmark and the reading-history server trail. The
    ``reader_id`` ↔ ``post_id`` pair is unique: one like per post per reader,
    server-enforced. Additive table, no DB-level FK.
    """

    __tablename__ = "reader_post_likes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    post_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (
        UniqueConstraint("reader_id", "post_id", name="uq_reader_post_likes_reader_post"),
        Index("ix_reader_post_likes_reader_created_post", "reader_id", "created_at", "post_id"),
    )

    post: Mapped[Post] = relationship(
        "Post",
        primaryjoin="ReaderPostLike.post_id == Post.id",
        foreign_keys="ReaderPostLike.post_id",
    )


class ReadingHistory(Base):
    """A reader's server-backed view history.

    One row per reader↔post pair (unique constraint) holding the last time the
    reader viewed the post — an upsert updates ``viewed_at`` in place so there
    are no duplicate rows. This makes a signed-in reader's Continue-reading
    trail follow them across devices (the client-side localStorage trail,
    remains the guest fallback). Additive table, no DB-level
    FK on the columns (SQLite alembic can't add FK-carrying columns to existing
    tables; integrity enforced at the API layer like ReaderBookmark).
    """

    __tablename__ = "reading_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    post_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    # Naive UTC (naive DateTime column matching the API wire contract).
    viewed_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    # Denormalized `reading_minutes(content)` as of the last view (maintained
    # by the history write paths so stats aggregate in SQL).
    reading_minutes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", default=1)
    # Saved scroll offset in px; updated only when the client sends a value.
    scroll_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Cross-viewport resume fraction (0..1 of scrollable height).
    scroll_fraction: Mapped[float | None] = mapped_column(Float, nullable=True)

    __table_args__ = (
        UniqueConstraint("reader_id", "post_id", name="uq_reading_history_reader_post"),
        Index("ix_reading_history_reader_viewed_post", "reader_id", "viewed_at", "post_id"),
    )

    post: Mapped[Post] = relationship(
        "Post",
        primaryjoin="ReadingHistory.post_id == Post.id",
        foreign_keys="ReadingHistory.post_id",
    )


class ReaderHighlight(Base):
    """A signed-in reader's saved passage from a post.

    Passage-level capture over a whole-post bookmark or a like: the exact
    paragraph that matters, optionally with a short private note. Private by
    default (unlike the public_likes axis); ``is_public`` is an explicit
    per-highlight opt-in for the anonymous share page. The note stays private
    even when the passage is shared. Additive table with no DB-level FK on the
    columns (SQLite alembic can't add FK-carrying columns), so integrity is
    enforced at the API layer like ReaderBookmark. The reader/post/text triple
    is unique, so re-highlighting an identical passage is idempotent (returns
    the existing row).
    """

    __tablename__ = "reader_highlights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    post_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    # The selected passage, capped: v1 re-renders a saved highlight by a
    # best-effort exact text match inside the article, so a bounded stored text
    # keeps matching sane and avoids index-width surprises on Postgres.
    text: Mapped[str] = mapped_column(String(300), nullable=False)
    note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Default-private sharing switch: false for every existing row via the
    # migration server default; only public rows resolve on GET /api/highlights/{id}.
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("reader_id", "post_id", "text", name="uq_reader_highlights_reader_post_text"),)

    post: Mapped[Post] = relationship(
        "Post",
        primaryjoin="ReaderHighlight.post_id == Post.id",
        foreign_keys="ReaderHighlight.post_id",
    )


class CommentSubscription(Base):
    """A reader following a post's comment thread.

    One row per reader↔post pair (unique constraint): the reader opted in to a
    Web Push whenever a *new comment* on the post is approved. Distinct from
    reply notifications, which only target the replied-to author —
    this follows the whole discussion. Additive table, no DB-level FK on the
    columns (SQLite alembic can't add FK-carrying columns to existing tables);
    integrity (unknown post/reader) is enforced at the API layer,
    mirroring ReaderBookmark/PushSubscription.
    """

    __tablename__ = "comment_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    post_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("reader_id", "post_id", name="uq_comment_subscriptions_reader_post"),)

    post: Mapped[Post] = relationship(
        "Post",
        primaryjoin="CommentSubscription.post_id == Post.id",
        foreign_keys="CommentSubscription.post_id",
    )


class GuestCommentSubscription(Base):
    """An anonymous email subscribed to a post's comment thread.

    The auth-free cousin of CommentSubscription: thread-follow was
    reader-gated, so an anonymous visitor reading a discussion had no way to be
    emailed when it moved. One row per (email, post_id) pair; double opt-in
    (``is_confirmed`` flips only after the emailed token link is clicked —
    mirroring NewsletterSubscriber) so an address never receives thread mail
    until its owner proved it. ``token`` is the per-subscriber secret the
    confirm/unsubscribe links carry — a random opaque string stored as-is
    (not a JWT), never returned by any read surface, so an unknown token is
    indistinguishable from a never-existing subscription (no enumeration
    oracle). "email" is normalized to lowercase at the API boundary (unique
    pair). Additive table, no DB-level FK (SQLite alembic can't add FK-carrying
    columns to existing tables); integrity (unknown post) is enforced
    at the API layer.
    """

    __tablename__ = "guest_comment_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(254), nullable=False, index=True)
    post_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    is_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # Weekly-digest cadence: opt-in — a confirmed
    # follower who prefers one weekly summary to a mail per approved comment
    # flips ``digest_weekly`` (the token-gated cadence endpoint / the confirm
    # page toggle, mirroring NewsletterSubscriber.digest_weekly). Defaults
    # false so every existing follow stays per-comment until it opts in, and
    # weekly rows are excluded from the per-comment fan-out so exactly one
    # channel serves a subscriber parity.
    digest_weekly: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # Last weekly thread-digest send for this (email, post) row (naive UTC,
    # utc_now_naive in digest.py) — the idempotency/window marker the weekly
    # job uses so a follower is never re-mailed the same comments.
    digest_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Consent-restart gate (mirroring NewsletterSubscriber): set when the holder unsubscribes, so replaying the OLD
    # double-opt-in link can never silently re-subscribe — re-activation
    # requires a fresh subscribe with a fresh token + confirmation email.
    unsubscribed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("email", "post_id", name="uq_guest_thread_email_post"),)


class ReaderNotification(Base):
    """A durable, in-app notification for a signed-in reader.

    The blog's reader-facing notifications (new post in a followed
    series/category, a reply to the reader's comment, a new comment on a
    followed thread) are today delivered only as fire-and-forget browser Web
    Push — a reader who misses the push (browser closed, second device, blocked
    notifications) has no durable record of what they follow or what replied to
    them. This table persists one row per reader-facing notification event so
    a signed-in reader can review their activity in-app as a read/unread list,
    each row deep-linking to the source post/comment. Additive table, no DB-level
    FK (SQLite alembic can't add FK-carrying columns to existing tables);
    integrity (unknown reader) is enforced at the API layer like the other reader
    extension tables. Rows are written at the same dispatch points that fire the
    push, so the inbox and the push stay in sync.
    """

    __tablename__ = "reader_notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    # kind ∈ {new_post, series_new_part, reply, thread_comment, reader_comment,
    # mention}; distinguishes the event source for iconography/filtering on the
    # frontend. reader_comment is the reader-to-reader follow fan-out.
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="new_post")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str | None] = mapped_column(String(500))
    # Deep-link to the source (post page / post + comment anchor) so tapping an
    # inbox row navigates the reader to the thing they were notified about.
    url: Mapped[str | None] = mapped_column(String(500))
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        index=True,
    )

    __table_args__ = (Index("ix_reader_notifications_reader_id_id", "reader_id", "id"),)


class ReaderNotificationPref(Base):
    """Per-reader notification-kind opt-out.

    A signed-in reader silences a whole notification *kind* (new_post, reply,
    thread_comment) on top of the per-follow ``notify`` flags on
    CategoryFollow/SeriesFollow. Defaults everything on (None row reads as
    all-enabled, so the table stays empty for readers who never opt out). When
    a kind is off every dispatch point skips it — the durable inbox row AND the
    browser push. One row per reader (reader_id primary key). Additive table,
    no DB-level FK (SQLite alembic can't add FK-carrying columns to existing
    tables); integrity enforced at the API layer like the other reader
    extension tables.
    """

    __tablename__ = "reader_notification_prefs"

    reader_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    new_post: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    reply: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    thread_comment: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    # @-mentions: a durable inbox row when an approved
    # comment names this reader's display name as @<name>. On by default like
    # the other push/inbox kinds; additive column.
    mention: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    # Reader-to-reader follow: a durable inbox row when
    # an approved comment by a reader the reader FOLLOWS lands. On by default
    # like the other inbox kinds; additive column. Per-follow fine
    # control (ReaderFollow.notify) is a separate, reserved axis.
    reader_comment: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    # Email channel: a per-kind *opt-in* copy of the fan-out,
    # delivered over SMTP to the reader's registered address. Off by default —
    # email must never arrive unless the reader explicitly asked for it — and
    # independent of the push/inbox toggles above (a reader may want nothing on
    # site but email for replies, or push only). One row per reader still holds
    # both channels so the prefs surface stays a single object.
    email_new_post: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    email_reply: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    email_thread_comment: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # Email copy of @-mentions: the personal "someone
    # named you" kind reaches opted-in email readers off-site. Off by default
    # like the other email_* kinds; independent of the in-app 'mention' toggle
    # (a reader may silence the inbox row but still want the email, or vice
    # versa). Additive column.
    email_mention: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # Weekly digest: a separate *opt-in* recurring email —
    # one aggregated summary of the week's public posts, independent of the
    # per-event email_* toggles (a reader may want event mail off but the weekly
    # digest on, or both silently off by default).
    email_weekly_digest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # Optional content-language filter for the weekly digest: NULL sends every
    # public language, "zh"/"en" narrows the digest to that post language.
    digest_language: Mapped[str | None] = mapped_column(String(2), nullable=True, default=None)
    # Last weekly-digest send for this reader (naive UTC, utc_now_naive in
    # digest) — the idempotency/window marker the job uses so a reader is not
    # re-mailed for a window that already went out.
    digest_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Monthly reading recap: an opt-in recurring email summarizing the reader's
    # own reading activity for the previous calendar month; independent of the
    # weekly new-posts digest and off by default.
    email_monthly_recap: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # Last monthly-recap send for this reader (naive UTC): idempotency marker
    # so a repeated tick never re-sends the same calendar month.
    monthly_recap_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Set only on PATCH (naive UTC, utc_now_naive) — no model default, so
    # a GET-materialized row left untouched has NULL (never modified) and no
    # aware-vs-naive mix in one column.
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ReaderSavedSearch(Base):
    """A saved post-search filter set with opt-in new-post alerts.

    Signed-in readers can persist the search page's current filters and revisit
    them from /search. ``notify`` opts the saved search into the existing
    new_post fan-out (durable inbox, optional email/push), matching the post's
    title/excerpt/content, category, tag, series, author and
    language. Additive table, no DB-level FK (SQLite alembic cannot add
    FK-carrying columns); rows are account-private and removed on account deletion.
    """

    __tablename__ = "reader_saved_searches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    q: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    tag: Mapped[str | None] = mapped_column(String(50), nullable=True)
    series: Mapped[str | None] = mapped_column(String(200), nullable=True)
    author_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    language: Mapped[str | None] = mapped_column(String(2), nullable=True)
    sort: Mapped[str] = mapped_column(String(16), nullable=False, default="relevance")
    date_from: Mapped[str | None] = mapped_column(String(40), nullable=True)
    date_to: Mapped[str | None] = mapped_column(String(40), nullable=True)
    notify: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("reader_id", "name", name="uq_reader_saved_searches_reader_name"),)


class SeriesFollow(Base):
    """A reader following a series (notify control).

    One row per reader↔series pair (unique) records the reader's intent to be
    notified when a new public post is published in the series. ``notify``
    defaults true and decouples *tracking* (the follow, which powers the home
    "Your series" row) from *push*: a follow with notify=false still shows in
    the reader's followed series but is not fanned out in new-part dispatch.
    Delivery goes through the reader's browser Web Push subscriptions
    (PushSubscription); this table is the series-scoped opt-in. Additive table,
    no DB-level FK on the columns (SQLite alembic can't add FK-carrying columns
    to existing tables); integrity enforced at the API layer.
    """

    __tablename__ = "series_follows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    series_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    notify: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("reader_id", "series_id", name="uq_series_follows_reader_series"),)

    series: Mapped[Series | None] = relationship(
        "Series",
        primaryjoin="SeriesFollow.series_id == Series.id",
        foreign_keys="SeriesFollow.series_id",
    )


class AuthorFollow(Base):
    """A reader following a writer's new posts.

    On a multi-editor blog, a reader who loved one author's posts can now
    subscribe to JUST that writer — category/series follows are topic-shaped,
    so there was no way to follow the person. Mirrors CategoryFollow: one row
    per reader↔author pair, ``notify`` decouples tracking
    from push fan-out, and the durable new-post fan-out
    (notifications.record_new_post_notifications) + the Web Push fan-out (webpush
    dispatch_new_post) both reach writer followers. Only a pen-named author is
    followable (the public surface is no-oracle; a username-only admin has no
    public identity to follow). ``author_id`` is a plain integer with no
    DB-level FK (SQLite alembic can't add FK-carrying columns to existing
    tables); referential integrity is enforced at the API layer.
    """

    __tablename__ = "author_follows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    author_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    notify: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("reader_id", "author_id", name="uq_author_follows_reader_author"),)

    author: Mapped[User | None] = relationship(
        "User",
        primaryjoin="AuthorFollow.author_id == User.id",
        foreign_keys="AuthorFollow.author_id",
    )


class ReaderFollow(Base):
    """A reader following another READER's approved comments.

    The reader-to-reader follow axis: authors, tags, series and categories were
    followable, but a commenter whose takes a reader enjoys had no way to
    subscribe to the person. Mirrors AuthorFollow: one row per
    reader↔followed pair, ``notify`` decouples tracking from push fan-out, and
    the fan-out happens when a followed reader's comment is approved
    (comments.py _notify_comment_approved → a durable inbox row, unlike the
    author-follow new-post fan-out). Only an active reader is followable (the
    public surface is no-oracle); a reader cannot follow themself.
    ``followed_id`` is a plain integer without a DB-level FK (SQLite alembic
    can't add FK-carrying columns to existing tables); integrity is
    enforced at the API layer.
    """

    __tablename__ = "reader_follows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    followed_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    # Decouples "following the person" from "being notified": a reader can keep
    # following after muting push, and a mute never disturbs the relationship.
    notify: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("reader_id", "followed_id", name="uq_reader_follows_reader_followed"),)

    followed: Mapped[ReaderAccount | None] = relationship(
        "ReaderAccount",
        primaryjoin="ReaderFollow.followed_id == ReaderAccount.id",
        foreign_keys="ReaderFollow.followed_id",
    )


class ReaderBlock(Base):
    """A reader blocking another READER's personal fan-out.

    The harassment-control axis opposite ReaderFollow: a reader who
    blocks a commenter opts out of that commenter's @-mention / reply /
    thread-comment / follow-activity notifications at every dispatch point.
    One row per blocker↔blocked pair; the block is one-way and invisible (the
    blocked reader is never told and can keep posting — it is a receiver-side
    opt-out, not a content filter). ``blocked_id`` is a plain integer without a
    DB-level FK (SQLite alembic can't add FK-carrying columns);
    integrity is enforced at the API layer like the other reader extension
    tables.
    """

    __tablename__ = "reader_blocks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    blocker_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    blocked_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (UniqueConstraint("blocker_id", "blocked_id", name="uq_reader_blocks_blocker_blocked"),)


class PushSubscription(Base):
    """A reader's browser Web Push (RFC 8030) subscription.

    ``endpoint`` is the push service URL the browser returned at subscribe time;
    it is unique so re-subscribing the same browser upserts instead of
    duplicating rows. ``p256dh``/``auth`` are the subscription keys used to
    encrypt the notification payload for this endpoint (http-ece). Long-running
    subscribers whose endpoint goes 410/404 are removed on the next dispatch —
    the push service drops subscriptions that are no longer reachable.

    ``reader_id`` (nullable) binds the subscription to the
    reader account that subscribed, enabling targeted notifications (e.g. "someone
    replied to your comment"). Anonymous subscriptions (None) still receive the
    superuser broadcast. No DB FK on the column (additive per).


    """

    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Push endpoints are long vendor URLs; 500 accommodates the longest known
    # (Firefox/Web Push protocol endpoints) with headroom.
    endpoint: Mapped[str] = mapped_column(String(500), unique=True, nullable=False, index=True)
    p256dh: Mapped[str] = mapped_column(String(200), nullable=False)
    auth: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    # Reader account that subscribed this browser (None = anonymous). Enables
    # targeted per-reader notifications.
    reader_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # Client rate-limit key stamped only on ANONYMOUS rows (None when signed
    # in), so per-IP caps bound anonymous growth (security review; additive,).
    ip_key: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    # New-post notification opt-in. When True the browser
    # receives a push when a post is published; new_post_category_id narrows
    # that to a single followed category (None = all new posts). Both additive,
    # no DB FK on the category column convention.
    want_new_posts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    new_post_category_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)


class AdminPushSubscription(Base):
    """An admin's browser Web Push subscription for moderation alerts.

    The blog moderates every comment, and the author only learns a comment is
    pending by re-opening the admin moderation queue. This table lets an admin
    (superuser or editor) opt a browser into a push when a new comment
    is created — the receiver of the blog's one-sided push arc, which until now
    only went reader-ward (reply/new-post/thread).

    Deliberately a separate table from ``PushSubscription``: reader rows are
    mixed into anonymous + reader-bound broadcasts (``/api/push/notify`` queries
    every ``PushSubscription``), so mixing admin rows in would leak moderation
    pushes to reader fan-outs. It also mirrors the account-audience separation
    (``User`` vs ``ReaderAccount``). ``endpoint`` is unique per table
    so re-subscribing the same browser upserts; ``user_id`` binds it to the
    admin account (no DB FK — additive per integrity at the API layer,
    mirroring PushSubscription).
    """

    __tablename__ = "admin_push_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    endpoint: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    p256dh: Mapped[str] = mapped_column(String(200), nullable=False)
    auth: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class PostFeedback(Base):
    """Anonymous aggregate helpfulness votes for one public post.

    Stores counts only — never reader identities or IP addresses. Additive
    table without a DB-level FK (SQLite migration convention); deleting a post
    purges the row through ``_POST_CHILD_TABLES``.
    """

    __tablename__ = "post_feedback"

    post_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    helpful_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    unhelpful_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


class PostViewsDaily(Base):
    """Per-day view counts for reading-trend analytics.

    One row per (post, calendar day) — unique pair, monotonic ``views`` counter
    upserted from the same write-on-read path as ``Post.views``. This is the
    trend signal an operator's dashboard needs (which posts are gaining
    traction day by day); the aggregate ``Post.views`` counter stays as-is.

    Additive table, no DB-level FK on ``post_id`` (SQLite alembic can't add
    FK-carrying columns to existing tables) — integrity at the API
    layer, mirroring ReaderBookmark/CommentSubscription.
    """

    __tablename__ = "post_views_daily"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    views: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        UniqueConstraint("post_id", "day", name="uq_post_views_daily_post_day"),
        Index("ix_post_views_daily_day_post_views", "day", "post_id", "views"),
    )


class Series(Base):
    """An ordered group of posts presented as a multi-part sequence.

    Posts opt into a series via ``Post.series_id``; ``Post.series_order`` fixes
    their position so the public series detail renders a deterministic order the
    author controls (rather than feed order). ``slug`` is unique and follows the
    same slug pattern as posts so series URLs stay stable and shareable.


    """

    __tablename__ = "series"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(200), unique=True, index=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )

    # Ordered by series_order then id so equal orders fall back to insertion
    # order deterministically.
    posts: Mapped[list[Post]] = relationship(
        "Post",
        back_populates="series",
        order_by="Post.series_order, Post.id",
        primaryjoin="Post.series_id == Series.id",
        foreign_keys="Post.series_id",
    )


class Page(Base):
    """An admin-curated static page served publicly at ``/pages/{slug}``.

    A self-hosted blog is expected to answer for itself — privacy policy,
    terms, contact, changelog — but X-Blog only had a hardcoded ``/about``, so
    a site owner needed a code change + redeploy for every such page. This is
    the CMS slice: one row per page, markdown ``content`` rendered through the
    same public pipeline as posts, and a ``published`` flag gating the public
    route — an unpublished or unknown slug answers the same 404, so the
    surface cannot enumerate drafts. ``slug`` is unique and follows the same
    slug pattern as posts/series so page URLs stay stable and shareable.
    Additive table, no DB-level FK.
    """

    __tablename__ = "pages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slug: Mapped[str] = mapped_column(String(200), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    language: Mapped[str] = mapped_column(
        String(8),
        nullable=False,
        default=default_content_language,
        server_default="zh",
        index=True,
    )
    # Translation pairing mirrors posts: NULL = unlinked; the unique index
    # below enforces at most one page per language within a group.
    translation_group_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    published: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )

    __table_args__ = (
        Index(
            "uq_pages_translation_group_language",
            "translation_group_key",
            "language",
            unique=True,
        ),
    )


class PageRevision(Base):
    """An immutable snapshot of a page's editable fields.

    Captured on every admin create/import/update (and before a restore, so a
    restore is undoable). Additive table; ``page_id`` is a plain integer with
    no DB-level FK (SQLite-safe additive-table convention), and page deletion
    purges rows explicitly.
    """

    __tablename__ = "page_revisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    page_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(200), nullable=False)
    language: Mapped[str] = mapped_column(
        String(8),
        nullable=False,
        default=default_content_language,
        server_default="zh",
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    published: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        index=True,
    )


class PagePreviewLink(Base):
    """One issued shareable preview link for a draft static page.

    Mirrors PostPreviewLink's purpose-scoped JWT plus revocation row: the
    token carries the row's ``jti`` and resolves only while the page remains
    an editable draft with the same language/slug and the creator still holds
    admin access at the same credential epoch. Additive table; page/user
    deletion purges rows explicitly.
    """

    __tablename__ = "page_preview_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    page_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    jti: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    language: Mapped[str] = mapped_column(String(8), nullable=False)
    slug: Mapped[str] = mapped_column(String(200), nullable=False)
    created_by_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    creator_token_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SlugRedirect(Base):
    """A 301 redirect map from an old public slug to the current one.

    The admin editors let an operator re-slug posts, series and static pages
    freely, but the old URL then answered 404 — orphaning every inbound link,
    shared URL and search ranking that pointed at it. This table captures the
    OLD slug at rename time so the read routes can tell the web layer to emit
    a permanent (SEO-correct) 301 to the new location instead of a soft 404.

    ``kind`` scopes the map (post | series | page); ``(kind, old_slug)`` is
    unique — one canonical redirect per old URL. Additive table, no DB-level
    FK.

    ``is_manual`` marks rows created by an admin (automatic re-slug rows keep
    the default False); ``enabled`` lets an admin disable a row without losing
    it. Both default to preserving the original auto-redirect behavior.
    """

    __tablename__ = "slug_redirects"
    __table_args__ = (UniqueConstraint("kind", "old_slug", name="uq_slug_redirects_kind_old_slug"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    old_slug: Mapped[str] = mapped_column(String(200), nullable=False)
    new_slug: Mapped[str] = mapped_column(String(200), nullable=False)
    is_manual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class SiteSetting(Base):
    """Operator-controlled runtime settings, stored as key/value.

    The only current key is ``auto_approve_reader_comments`` (a boolean flag
    persisted as "true"/"false") which the comment-create path resolves with an
    env fallback, so an admin can flip the moderation trust tier at runtime
    without a redeploy. Additive table — no changes to existing tables.

    The only current key is ``auto_approve_reader_comments`` (a boolean flag
    persisted as "true"/"false") which the comment-create path resolves with an
    env fallback, so an admin can flip the moderation trust tier at runtime
    without a redeploy. Additive table — no changes to existing tables.
    """

    __tablename__ = "site_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )


class MediaMetadata(Base):
    """Alt text and caption metadata for one managed upload original.

    Keyed by the canonical original URL (``/static/uploads/YYYY/MM/<uuid>.<ext>``)
    because uploaded media lives on disk, not in a table. Additive table — no
    existing DDL is touched; rows are removed when their original file is
    deleted and round-trip through the v2 JSON backup snapshot.
    """

    __tablename__ = "media_metadata"

    url: Mapped[str] = mapped_column(String(255), primary_key=True)
    alt_text: Mapped[str] = mapped_column(String(MAX_ALT_TEXT_LENGTH), nullable=False, default="")
    caption: Mapped[str] = mapped_column(String(MAX_CAPTION_LENGTH), nullable=False, default="")
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )


class PostTemplate(Base):
    """Reusable Markdown scaffolding for the admin post editor.

    Editorial scaffolding only — templates have no ``published`` state and are
    never exposed on a public surface. Taxonomy defaults are stored as natural
    keys (category/tag names, series slug) so the table needs no FK columns and
    round-trips through the JSON backup snapshot without id remapping. Additive
    table; no existing schema is touched.
    """

    __tablename__ = "post_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(MAX_TEMPLATE_NAME_LEN), unique=True, index=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(MAX_TEMPLATE_DESCRIPTION_LEN), nullable=True)
    title: Mapped[str | None] = mapped_column(String(MAX_TEMPLATE_TITLE_LEN), nullable=True)
    slug: Mapped[str | None] = mapped_column(String(MAX_TEMPLATE_SLUG_LEN), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    category_name: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # JSON array of tag-name strings, portable across SQLite and PostgreSQL
    # without a dialect JSON column (same rationale as AuditLog.metadata_json).
    tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    series_slug: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )

    @property
    def tags(self) -> list[str]:
        """Decode the stored natural-key tag names for API serialization."""
        try:
            parsed = json.loads(self.tags_json or "[]")
        except TypeError, ValueError:
            return []
        if not isinstance(parsed, list):
            return []
        return [str(item) for item in parsed]


class AdminPasskeyCredential(Base):
    """WebAuthn credential registered by an admin account.

    ``credential_id``/``public_key`` are base64url strings so the table stays
    portable across SQLite and PostgreSQL without a BLOB dialect branch. The
    credential belongs to one admin (no DB-level FK, matching other additive
    auth-side tables) and never exposes its public key or credential id through
    the admin API beyond its row id and label.
    """

    __tablename__ = "admin_passkey_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    credential_id: Mapped[str] = mapped_column(String(1024), unique=True, nullable=False, index=True)
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    transports: Mapped[str | None] = mapped_column(String(255), nullable=True)
    device_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    backed_up: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AdminPasskeyChallenge(Base):
    """Short-lived, single-use WebAuthn challenge.

    Stored in the database rather than signed into a token so a challenge can
    only be redeemed once even with multiple workers; ``purpose`` segregates
    registration and authentication ceremonies and ``user_id`` binds a
    registration challenge to the authenticated admin.
    """

    __tablename__ = "admin_passkey_challenges"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(20), nullable=False)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    challenge: Mapped[str] = mapped_column(String(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )


class ReaderPasskeyCredential(Base):
    """WebAuthn credential registered by a reader as an alternative second factor."""

    __tablename__ = "reader_passkey_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    reader_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    credential_id: Mapped[str] = mapped_column(String(1024), unique=True, nullable=False, index=True)
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    transports: Mapped[str | None] = mapped_column(String(255), nullable=True)
    device_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    backed_up: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ReaderPasskeyChallenge(Base):
    """Short-lived single-use WebAuthn challenge for a reader ceremony."""

    __tablename__ = "reader_passkey_challenges"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(20), nullable=False)
    reader_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    challenge: Mapped[str] = mapped_column(String(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
    )


class AuditLog(Base):
    """Persistent admin audit trail for security-sensitive mutations.

    Deliberately independent of users/posts/pages (plain integer actor id, no
    DB-level FK) so the trail survives admin-user deletion, content backup
    restores, and content deletion. ``metadata_json`` is redacted JSON text so
    the store stays portable across SQLite and PostgreSQL without a dialect
    JSON type. ``target_summary`` holds natural keys (slugs/titles/paths) and
    never credentials or tokens. Excluded from content backup snapshots.
    """

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        index=True,
    )
    actor_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    actor_role: Mapped[str] = mapped_column(String(20), nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    target_summary: Mapped[str] = mapped_column(String(1000), nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class NewsletterSubscriber(Base):
    """An anonymous email address on the guest newsletter.

    The blog's email surface (weekly digest, per-event emails, guest reply
    emails) was gated behind a reader account or a comment, so an anonymous
    visitor who just wants "email me new posts" had no on-ramp other than RSS.
    This table is that on-ramp: one row per subscribed address, double opt-in
    (``is_confirmed`` flips only after the emailed token link is clicked) so a
    row never receives new-post email until its owner proved the address.

    ``token`` is the per-subscriber secret the confirmation/unsubscribe links
    carry — mirroring Comment.reply_notify_token, it is stored as a
    random opaque string (not a JWT) and never returned by any read surface, so
    an unknown token is indistinguishable from a never-existing subscription
    (no enumeration oracle). Additive table, no DB-level FK (SQLite alembic
    can't add FK-carrying columns to existing tables); \"email\" is
    normalized to lowercase at the API boundary and unique so re-subscribing
    can never create a duplicate row.
    """

    __tablename__ = "newsletter_subscribers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False, index=True)
    # Looked up by confirm/unsubscribe links, so indexed (unique — a token must
    # be unique, otherwise two subscribers could share one unsubscribe secret).
    token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    is_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Last unsubscribe time. A replayed confirm link cannot re-subscribe; a fresh token and double opt-in are required.
    unsubscribed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Weekly-digest cadence: opt-in — a subscriber who
    # prefers one weekly summary to per-post mail flips ``digest_weekly`` (the
    # default stays per-post, mirroring ``ReaderNotificationPref``).
    # ``digest_sent_at`` is the idempotency stamp of the guest digest job (same
    # semantics as the reader prefs stamp): the digest window starts there,
    # bounded to the rolling 7 days, and it is stamped ONLY after SMTP accepts
    # that subscriber's message, so a failed send leaves the window open.
    digest_weekly: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    # Optional content-language filter for the weekly digest (NULL = all).
    digest_language: Mapped[str | None] = mapped_column(String(2), nullable=True, default=None)
    digest_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        index=True,
    )
