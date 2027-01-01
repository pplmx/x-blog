"""Tests for CRUD operations."""

from datetime import UTC, datetime
from unittest.mock import DEFAULT, AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import auth, models, schemas
from app.infra import cache
from app.repositories._base import effective_publish_ts, utc_now_naive
from app.repositories.bookmarks import add_reader_bookmark
from app.repositories.categories import (
    create_category,
    delete_category,
    get_categories,
    get_category,
    update_category,
)
from app.repositories.comments import (
    approve_comment,
    create_comment,
    delete_comment,
    get_comments_paginated,
    like_comment,
)
from app.repositories.posts import (
    get_adjacent_posts,
    get_archive,
    get_popular_posts,
    get_post,
    get_post_by_slug,
    get_posts,
    get_related_posts,
    increment_likes,
    increment_views,
)
from app.repositories.reading_history import import_reader_history, record_reading_history
from app.repositories.search import search_posts
from app.repositories.series import delete_series
from app.repositories.tags import (
    create_tag,
    delete_tag,
    get_tag,
    get_tag_by_name,
    get_tags,
    update_tag,
)
from app.services import posts as posts_service


class TestEffectivePublishTs:
    """effective_publish_ts: the timestamp that puts a post on the
    "published when" line (scheduled publish_at when set, else created_at)
    so scheduled posts are never mis-dated by their draft time."""

    async def test_uses_publish_at_when_set(self):
        post = models.Post(
            published=True,
            publish_at=datetime(2024, 6, 1, 10, 0, 0),
            created_at=datetime(2024, 1, 15, 10, 30, 0),
        )
        assert effective_publish_ts(post) == datetime(2024, 6, 1, 10, 0, 0)

    async def test_falls_back_to_created_at_without_publish_at(self):
        post = models.Post(published=True, publish_at=None, created_at=datetime(2024, 3, 2, 9, 0, 0))
        assert effective_publish_ts(post) == datetime(2024, 3, 2, 9, 0, 0)

    async def test_normalizes_aware_created_at_to_naive_utc(self):
        # created_at carries an aware ORM default on some dialects; the
        # returned timestamp must be naive UTC (matching publish_at's domain).
        aware = datetime(2024, 3, 2, 9, 0, 0, tzinfo=UTC)
        post = models.Post(published=True, publish_at=None, created_at=aware)
        result = effective_publish_ts(post)
        assert result.tzinfo is None
        assert result == datetime(2024, 3, 2, 9, 0, 0)


class TestGetPosts:
    """Tests for get_posts function."""

    async def test_get_posts_default_pagination(self, db_session):
        """Test get_posts returns paginated results."""
        posts, total = await get_posts(db_session)
        assert isinstance(posts, list)
        assert isinstance(total, int)
        assert total >= 0

    async def test_get_posts_pagination(self, db_session):
        """Test get_posts with pagination parameters."""
        posts, _total = await get_posts(db_session, skip=0, limit=5)
        assert len(posts) <= 5

    async def test_get_posts_include_unpublished(self, db_session):
        """Test get_posts can include unpublished posts."""
        posts, _total = await get_posts(db_session, published=False)
        assert isinstance(posts, list)

    async def test_get_posts_filter_by_category(self, db_session):
        """Test get_posts filters by category_id."""
        posts, total = await get_posts(db_session, category_id=999)
        assert isinstance(posts, list)
        assert total == 0 or all(p.category_id == 999 for p in posts)

    async def test_get_posts_filter_by_tag(self, db_session):
        """Test get_posts filters by tag_id."""
        posts, total = await get_posts(db_session, tag_id=999)
        assert isinstance(posts, list)
        assert total == 0 or all(p.category_id == 999 for p in posts)

    async def test_get_posts_orders_scheduled_posts_by_effective_publish_time(self, db_session):
        """A post drafted in January but scheduled for June sorts by June —
        it must surface at the top of the feed when it actually goes live,
        not stay buried in its draft position."""
        db_session.add_all(
            [
                models.Post(
                    title="Drafted Jan, live Jun",
                    slug="scheduled-jun",
                    content="c",
                    published=True,
                    created_at=datetime(2024, 1, 15, 10, 30, 0),
                    publish_at=datetime(2024, 6, 1, 9, 0, 0),
                ),
                models.Post(
                    title="Unscheduled May",
                    slug="plain-may",
                    content="c",
                    published=True,
                    created_at=datetime(2024, 5, 10, 8, 0, 0),
                ),
                models.Post(
                    title="Unscheduled July",
                    slug="plain-jul",
                    content="c",
                    published=True,
                    created_at=datetime(2024, 7, 2, 8, 0, 0),
                ),
            ]
        )
        await db_session.commit()

        posts, _ = await get_posts(db_session, skip=0, limit=10)
        titles = [p.title for p in posts]
        # The June-scheduled post (effective Jun 1) sits after July, before May.
        assert titles == ["Unscheduled July", "Drafted Jan, live Jun", "Unscheduled May"]

    async def test_get_posts_ties_on_effective_publish_break_by_id_desc(self, db_session):
        """Equal effective publish times (two posts batch-scheduled to the same
        whole second) must order deterministically by id desc — otherwise the
        feed query (with joinedload JOINs) and the adjacent-posts bare-column
        scan can resolve a tie in different physical orders, so prev/next would
        disagree with the feed the reader is looking at."""
        db_session.add_all(
            [
                # Same publish_at on purpose: an exact effective-time tie.
                models.Post(
                    title="Tie Low",
                    slug="tie-low",
                    content="c",
                    published=True,
                    created_at=datetime(2024, 1, 15, 10, 30, 0),
                    publish_at=datetime(2024, 6, 1, 9, 0, 0),
                ),
                models.Post(
                    title="Tie High",
                    slug="tie-high",
                    content="c",
                    published=True,
                    created_at=datetime(2024, 1, 16, 10, 30, 0),
                    publish_at=datetime(2024, 6, 1, 9, 0, 0),
                ),
            ]
        )
        await db_session.commit()

        posts, _ = await get_posts(db_session, skip=0, limit=10)
        assert [p.title for p in posts] == ["Tie High", "Tie Low"]

        # get_adjacent_posts must agree with the feed exactly, tie included:
        # the lower-id tied post sits BELOW the higher-id one (id desc), so its
        # "previous" is Tie High and it has no next — never the reverse, and
        # never a None on the higher-id post where the feed has Tie Low below.
        low, high = posts[1], posts[0]  # posts = [Tie High, Tie Low]
        prev, next_ = await get_adjacent_posts(db_session, low.id)
        assert prev is not None and prev.title == "Tie High"
        assert next_ is None
        prev2, next2 = await get_adjacent_posts(db_session, high.id)
        assert prev2 is None  # head of the tied run
        assert next2 is not None and next2.title == "Tie Low"

    async def test_get_posts_year_month_filters_by_effective_publish_time(self, db_session):
        """The year/month feed filter keys off publish time: a post drafted in
        January and scheduled for June is found under June, not January."""
        db_session.add(
            models.Post(
                title="Drafted Jan, live Jun",
                slug="sched-jun-filter",
                content="c",
                published=True,
                created_at=datetime(2024, 1, 15, 10, 30, 0),
                publish_at=datetime(2024, 6, 1, 9, 0, 0),
            )
        )
        await db_session.commit()

        _, jan_total = await get_posts(db_session, year=2024, month=1)
        _, jun_total = await get_posts(db_session, year=2024, month=6)
        assert jan_total == 0
        assert jun_total == 1

    async def test_get_archive_groups_by_effective_publish_time(self, db_session):
        """The archive buckets a scheduled post in the month it went live —
        before this it landed under its draft month and was unfindable in the
        archive."""
        db_session.add_all(
            [
                models.Post(
                    title="Drafted Jan, live Jun",
                    slug="sched-jun-arch",
                    content="c",
                    published=True,
                    created_at=datetime(2024, 1, 15, 10, 30, 0),
                    publish_at=datetime(2024, 6, 1, 9, 0, 0),
                ),
                models.Post(
                    title="Plain May",
                    slug="plain-may-arch",
                    content="c",
                    published=True,
                    created_at=datetime(2024, 5, 10, 8, 0, 0),
                ),
            ]
        )
        await db_session.commit()

        rows = await get_archive(db_session)
        buckets = {(y, m): count for y, m, count in rows}
        # No January bucket (the drafted post is not "published in January")
        assert (2024, 1) not in buckets
        assert buckets.get((2024, 6)) == 1
        assert buckets.get((2024, 5)) == 1

    async def test_get_posts_filter_by_tag_correct_count(self, db_session):
        """Test get_posts returns correct total when filtering by tag_id.

        This catches a potential bug where query.count() after a join()
        with distinct() could return incorrect counts (counting joined
        rows instead of distinct parent entities).
        """
        # Create a category
        category = models.Category(name="Tag Filter Category")
        db_session.add(category)
        await db_session.flush()

        # Create tags
        tag1 = models.Tag(name="tag-filter-1")
        tag2 = models.Tag(name="tag-filter-2")
        db_session.add_all([tag1, tag2])
        await db_session.flush()
        tag1_id = tag1.id
        tag2_id = tag2.id

        # Create 3 posts with tag1 (published=True so they appear in default query)
        for i in range(3):
            post = models.Post(
                title=f"Tag Filter Post {i}",
                slug=f"tag-filter-{i}",
                content="Content",
                category_id=category.id,
                published=True,
            )
            post.tags.append(tag1)
            db_session.add(post)

        # Create 2 posts with tag2
        for i in range(2):
            post = models.Post(
                title=f"Tag2 Filter Post {i}",
                slug=f"tag2-filter-{i}",
                content="Content",
                category_id=category.id,
                published=True,
            )
            post.tags.append(tag2)
            db_session.add(post)

        await db_session.commit()

        # Filter by tag1 — should return exactly 3 posts and total=3
        posts_tag1, total_tag1 = await get_posts(db_session, tag_id=tag1_id)  # type: ignore[arg-type]
        assert len(posts_tag1) == 3
        assert total_tag1 == 3

        # Filter by tag2 — should return exactly 2 posts and total=2
        posts_tag2, total_tag2 = await get_posts(db_session, tag_id=tag2_id)  # type: ignore[arg-type]
        assert len(posts_tag2) == 2
        assert total_tag2 == 2

    async def test_get_posts_eager_loads_relations(self, db_session):
        """Test get_posts eager loads category and tags."""
        _posts, _ = await get_posts(db_session)
        # Check that query options are applied (eager loading)
        # Actual content depends on data in DB


class TestReadingMinutesProjection:
    """Persisted reading_minutes + deferred body read-path regressions."""

    async def test_orm_insert_and_content_update_persist_reading_minutes(self, db_session):
        post = models.Post(
            title="Persisted reading minutes",
            slug="persisted-reading-minutes",
            content="word " * 1200,
            published=True,
        )
        db_session.add(post)
        await db_session.commit()
        assert post.reading_minutes == 6

        post.content = "word " * 400
        await db_session.commit()
        await db_session.refresh(post)
        assert post.reading_minutes == 2

    async def test_get_posts_defers_content_and_uses_persisted_minutes(self, db_session, test_engine):
        from sqlalchemy import event as _event

        post = models.Post(
            title="Deferred body",
            slug="deferred-body",
            content="word " * 1200,
            excerpt="summary",
            published=True,
        )
        db_session.add(post)
        await db_session.commit()
        post_id = post.id
        db_session.expire_all()

        statements: list[str] = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(str(statement))

        _event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
        try:
            posts, total = await get_posts(db_session, limit=10)
        finally:
            _event.remove(test_engine.sync_engine, "before_cursor_execute", capture)

        assert total == 1
        assert posts[0].id == post_id
        assert posts[0].reading_time == 6
        assert any("FROM posts" in s for s in statements)
        assert all("posts.content" not in s for s in statements), statements

    async def test_null_reading_minutes_falls_back_to_content(self, client, db_session):
        post = models.Post(
            title="Legacy null minutes",
            slug="legacy-null-minutes",
            content="word " * 1200,
            excerpt="short",
            published=True,
        )
        db_session.add(post)
        await db_session.commit()
        await db_session.execute(
            models.Post.__table__.update().where(models.Post.__table__.c.id == post.id).values(reading_minutes=None)
        )
        await db_session.commit()

        resp = await client.get("/api/posts?limit=100")
        assert resp.status_code == 200, resp.text
        item = next(i for i in resp.json()["items"] if i["slug"] == "legacy-null-minutes")
        assert item["reading_time"] == 6

    async def test_related_and_adjacent_avoid_bodies_and_author_secrets(self, db_session, test_engine):
        from sqlalchemy import event as _event

        category = models.Category(name="Perf Related")
        tag = models.Tag(name="perf-tag")
        db_session.add_all([category, tag])
        await db_session.flush()
        source = models.Post(
            title="Source",
            slug="perf-source",
            content="word " * 1200,
            published=True,
            category_id=category.id,
        )
        source.tags.append(tag)
        other = models.Post(
            title="Other",
            slug="perf-other",
            content="word " * 1200,
            published=True,
            category_id=category.id,
        )
        other.tags.append(tag)
        db_session.add_all([source, other, models.Post(title="Hidden", slug="perf-hidden", content="x")])
        await db_session.commit()
        source_id, other_id = source.id, other.id
        db_session.expire_all()

        statements: list[str] = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(str(statement))

        _event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
        try:
            related = await get_related_posts(db_session, source_id, limit=5)
            prev, next_ = await get_adjacent_posts(db_session, other_id)
        finally:
            _event.remove(test_engine.sync_engine, "before_cursor_execute", capture)

        assert [p.id for p in related] == [other_id]
        assert {p.id for p in (prev, next_) if p is not None} == {source_id}
        assert all("posts.content" not in s for s in statements), statements
        assert all("users.password" not in s and "two_factor" not in s for s in statements), statements
        assert all("row_number" not in s.lower() for s in statements), statements


class TestGetPost:
    """Tests for get_post function."""

    async def test_get_post_returns_none_for_nonexistent(self, db_session):
        """Test get_post returns None for non-existent post."""
        result = await get_post(db_session, 99999)
        assert result is None

    async def test_get_post_returns_post(self, db_session):
        """Test get_post returns post when exists."""
        # Create a test post first
        category = models.Category(name="Test Category")
        db_session.add(category)
        await db_session.flush()

        post = models.Post(
            title="Test Post",
            slug="test-get-post",
            content="Content",
            category_id=category.id,
        )
        db_session.add(post)
        await db_session.commit()

        result = await get_post(db_session, post.id)
        assert result is not None
        assert result.title == "Test Post"
        assert result.category is not None

    async def test_get_post_eager_loads_relations(self, db_session):
        """Test get_post eager loads category and tags."""
        category = models.Category(name="Related Category")
        db_session.add(category)
        await db_session.flush()

        tag = models.Tag(name="related-tag")
        db_session.add(tag)
        await db_session.flush()

        post = models.Post(
            title="Eager Load Test",
            slug="eager-load-test",
            content="Content",
            category_id=category.id,
        )
        post.tags.append(tag)
        db_session.add(post)
        await db_session.commit()

        result = await get_post(db_session, post.id)
        assert result.category.name == "Related Category"
        assert len(result.tags) == 1


class TestGetPostBySlug:
    """Tests for get_post_by_slug function."""

    async def test_get_post_by_slug_returns_none(self, db_session):
        """Test get_post_by_slug returns None for non-existent slug."""
        result = await get_post_by_slug(db_session, "nonexistent-slug")
        assert result is None

    async def test_get_post_by_slug_returns_post(self, db_session):
        """Test get_post_by_slug returns post when exists."""
        post = models.Post(
            title="Slug Test",
            slug="unique-slug-12345",
            content="Content",
        )
        db_session.add(post)
        await db_session.commit()

        result = await get_post_by_slug(db_session, "unique-slug-12345")
        assert result is not None
        assert result.slug == "unique-slug-12345"


class TestCreatePost:
    """Tests for create_post function."""

    async def test_create_post_minimal(self, db_session):
        """Test creating post with minimal data."""
        post_data = schemas.PostCreate(
            title="New Post",
            slug="new-post-minimal",
            content="Post content",
        )

        with patch("app.services.post_lifecycle.clear_tags_cache"):
            post = await posts_service.create_post(db_session, post_data)

        assert post.id is not None
        assert post.title == "New Post"
        assert post.slug == "new-post-minimal"
        assert post.published is False
        assert post.pinned is False

    async def test_create_post_with_category(self, db_session):
        """Test creating post with a category."""
        category = models.Category(name="Test Category")
        db_session.add(category)
        await db_session.commit()

        post_data = schemas.PostCreate(
            title="Categorized Post",
            slug="categorized-post",
            content="Content",
            category_id=category.id,
        )

        with patch("app.services.post_lifecycle.clear_tags_cache"):
            post = await posts_service.create_post(db_session, post_data)

        assert post.category_id == category.id

    async def test_create_post_with_nonexistent_category(self, db_session):
        """Test creating post with non-existent category raises error."""
        post_data = schemas.PostCreate(
            title="Bad Category Post",
            slug="bad-category-post",
            content="Content",
            category_id=99999,
        )

        with (
            pytest.raises(ValueError) as exc_info,
            patch("app.services.post_lifecycle.clear_tags_cache"),
        ):
            await posts_service.create_post(db_session, post_data)
        assert "Category" in str(exc_info.value)
        assert "99999" in str(exc_info.value)

    async def test_create_post_with_tags(self, db_session):
        """Test creating post with tags."""
        post_data = schemas.PostCreate(
            title="Tagged Post",
            slug="tagged-post",
            content="Content",
            tags=["python", "fastapi"],
        )

        with patch("app.services.post_lifecycle.clear_tags_cache"):
            post = await posts_service.create_post(db_session, post_data)

        assert len(post.tags) == 2
        tag_names = [t.name for t in post.tags]
        assert "python" in tag_names
        assert "fastapi" in tag_names

    async def test_create_post_reuses_existing_tags(self, db_session):
        """Test creating post reuses existing tags."""
        existing_tag = models.Tag(name="reuse-tag")
        db_session.add(existing_tag)
        await db_session.commit()

        post_data = schemas.PostCreate(
            title="Reuse Tag Post",
            slug="reuse-tag-post",
            content="Content",
            tags=["reuse-tag"],
        )

        with patch("app.services.post_lifecycle.clear_tags_cache"):
            post = await posts_service.create_post(db_session, post_data)

        assert len(post.tags) == 1
        assert post.tags[0].id == existing_tag.id

    async def test_create_post_with_all_fields(self, db_session):
        """Test creating post with all optional fields."""
        category = models.Category(name="Full Post Category")
        db_session.add(category)
        await db_session.commit()

        post_data = schemas.PostCreate(
            title="Full Post",
            slug="full-post-test",
            content="Full content",
            excerpt="Short excerpt",
            published=True,
            pinned=True,
            category_id=category.id,
            cover_image="https://example.com/image.jpg",
            tags=["full", "test"],
        )

        with patch("app.services.post_lifecycle.clear_tags_cache"):
            post = await posts_service.create_post(db_session, post_data)

        assert post.published is True
        assert post.pinned is True
        assert post.excerpt == "Short excerpt"
        assert post.cover_image == "https://example.com/image.jpg"
        assert len(post.tags) == 2


class TestUpdatePost:
    """Tests for update_post function."""

    async def test_update_post_not_found(self, db_session):
        """Test update_post returns None for non-existent post."""
        update_data = schemas.PostUpdate(title="Updated Title")
        result = await posts_service.update_post(db_session, 99999, update_data)
        assert result is None

    async def test_update_post_partial_title(self, db_session):
        """Test update_post with only title change."""
        post = models.Post(
            title="Original Title",
            slug="partial-update-test",
            content="Content",
        )
        db_session.add(post)
        await db_session.commit()

        update_data = schemas.PostUpdate(title="New Title")
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)

        assert result is not None
        assert result.title == "New Title"
        assert result.slug == "partial-update-test"  # Unchanged

    async def test_update_post_multiple_fields(self, db_session):
        """Test update_post with multiple fields."""
        post = models.Post(
            title="Original",
            slug="multi-update-test",
            content="Original content",
            published=False,
        )
        db_session.add(post)
        await db_session.commit()

        update_data = schemas.PostUpdate(
            title="Updated Title",
            content="Updated content",
            published=True,
        )
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)

        assert result.title == "Updated Title"
        assert result.content == "Updated content"
        assert result.published is True

    async def test_update_post_with_tag_ids(self, db_session):
        """Test update_post with tag_ids (list of integers)."""
        # Create some existing tags first
        tag1 = models.Tag(name="existing-tag-1")
        tag2 = models.Tag(name="existing-tag-2")
        db_session.add_all([tag1, tag2])
        await db_session.commit()

        post = models.Post(
            title="Tag ID Update Test",
            slug="tag-id-update-test",
            content="Content",
        )
        db_session.add(post)
        await db_session.commit()

        update_data = schemas.PostUpdate(tag_ids=[tag1.id, tag2.id])
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)

        assert result is not None
        assert len(result.tags) == 2

    async def test_update_post_with_category(self, db_session):
        """Test update_post with category change."""
        category1 = models.Category(name="Category 1")
        category2 = models.Category(name="Category 2")
        db_session.add_all([category1, category2])
        await db_session.commit()

        post = models.Post(
            title="Category Update Test",
            slug="category-update-test",
            content="Content",
            category_id=category1.id,
        )
        db_session.add(post)
        await db_session.commit()

        update_data = schemas.PostUpdate(category_id=category2.id)
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)

        assert result.category_id == category2.id


class TestDeletePost:
    """Tests for delete_post function."""

    async def test_delete_post_not_found(self, db_session):
        """Test delete_post returns False for non-existent post."""
        result = await posts_service.delete_post(db_session, 99999)
        assert result is False

    async def test_delete_post_success(self, db_session):
        """Test delete_post successfully deletes post."""
        post = models.Post(
            title="Delete Test",
            slug="delete-test-post",
            content="Content to delete",
        )
        db_session.add(post)
        await db_session.commit()
        post_id = post.id

        result = await posts_service.delete_post(db_session, post_id)

        assert result is True
        assert await get_post(db_session, post_id) is None


class TestCategories:
    """Tests for category CRUD operations."""

    async def test_get_categories(self, db_session):
        """Test get_categories returns list."""
        categories = await get_categories(db_session)
        assert isinstance(categories, list)

    async def test_get_category_not_found(self, db_session):
        """Test get_category returns None for non-existent."""
        result = await get_category(db_session, 99999)
        assert result is None

    async def test_get_category_found(self, db_session):
        """Test get_category returns category when exists."""
        category = models.Category(name="Find Me Category")
        db_session.add(category)
        await db_session.commit()

        result = await get_category(db_session, category.id)
        assert result is not None
        assert result.name == "Find Me Category"

    async def test_create_category(self, db_session):
        """Test create_category creates new category."""
        category_data = schemas.CategoryCreate(name="New Category")
        with patch("app.repositories.categories.clear_categories_cache"):
            category = await create_category(db_session, category_data)

        assert category.id is not None
        assert category.name == "New Category"

    async def test_update_category(self, db_session):
        """Test update_category updates name."""
        category = models.Category(name="Original Name")
        db_session.add(category)
        await db_session.commit()

        update_data = schemas.CategoryCreate(name="Updated Name")
        with patch("app.repositories.categories.clear_categories_cache"):
            result = await update_category(db_session, category.id, update_data)

        assert result is not None
        assert result.name == "Updated Name"

    async def test_update_category_not_found(self, db_session):
        """Test update_category returns None for non-existent."""
        update_data = schemas.CategoryCreate(name="New Name")
        result = await update_category(db_session, 99999, update_data)
        assert result is None

    async def test_delete_category(self, db_session):
        """Test delete_category removes category."""
        category = models.Category(name="Delete Me")
        db_session.add(category)
        await db_session.commit()
        cat_id = category.id

        with patch("app.repositories.categories.clear_categories_cache"):
            result = await delete_category(db_session, cat_id)

        assert result is True
        assert await get_category(db_session, cat_id) is None


class TestTags:
    """Tests for tag CRUD operations."""

    async def test_get_tags(self, db_session):
        """Test get_tags returns list."""
        tags = await get_tags(db_session)
        assert isinstance(tags, list)

    async def test_get_tag_not_found(self, db_session):
        """Test get_tag returns None for non-existent."""
        result = await get_tag(db_session, 99999)
        assert result is None

    async def test_get_tag_found(self, db_session):
        """Test get_tag returns tag when exists."""
        tag = models.Tag(name="Find Tag")
        db_session.add(tag)
        await db_session.commit()

        result = await get_tag(db_session, tag.id)
        assert result is not None
        assert result.name == "Find Tag"

    async def test_get_tag_by_name(self, db_session):
        """Test get_tag_by_name returns tag."""
        tag = models.Tag(name="By Name Tag")
        db_session.add(tag)
        await db_session.commit()

        result = await get_tag_by_name(db_session, "By Name Tag")
        assert result is not None
        assert result.name == "By Name Tag"

    async def test_create_tag(self, db_session):
        """Test create_tag creates new tag."""
        tag_data = schemas.TagCreate(name="New Tag")
        with patch("app.repositories.tags.clear_tags_cache"):
            tag = await create_tag(db_session, tag_data)

        assert tag.id is not None
        assert tag.name == "New Tag"

    async def test_update_tag(self, db_session):
        """Test update_tag updates name."""
        tag = models.Tag(name="Original Tag Name")
        db_session.add(tag)
        await db_session.commit()

        update_data = schemas.TagCreate(name="Updated Tag Name")
        with patch("app.repositories.tags.clear_tags_cache"):
            result = await update_tag(db_session, tag.id, update_data)

        assert result is not None
        assert result.name == "Updated Tag Name"

    async def test_delete_tag(self, db_session):
        """Test delete_tag removes tag."""
        tag = models.Tag(name="Delete Tag")
        db_session.add(tag)
        await db_session.commit()
        tag_id = tag.id

        with patch("app.repositories.tags.clear_tags_cache"):
            result = await delete_tag(db_session, tag_id)

        assert result is True
        assert await get_tag(db_session, tag_id) is None


class TestComments:
    """Tests for comment CRUD operations."""

    async def test_get_comments_paginated(self, db_session):
        """Test get_comments_paginated returns tuple."""
        comments, total = await get_comments_paginated(db_session, 99999)
        assert isinstance(comments, list)
        assert isinstance(total, int)

    async def test_create_comment(self, db_session):
        """Test create_comment creates comment."""
        # Create a post first
        post = models.Post(title="Comment Post", slug="comment-post", content="Content")
        db_session.add(post)
        await db_session.commit()

        comment_data = schemas.CommentCreate(
            nickname="Test User",
            email="test@example.com",
            content="Test comment",
        )

        comment = await create_comment(
            db_session,
            post.id,
            comment_data,
            ip_address="127.0.0.1",
        )

        assert comment.id is not None
        assert comment.nickname == "Test User"
        assert comment.email == "test@example.com"
        assert comment.content == "Test comment"
        assert comment.ip_address == "127.0.0.1"

    async def test_approve_comment(self, db_session):
        """Test approve_comment updates is_approved."""
        post = models.Post(title="Approve Post", slug="approve-post", content="Content")
        db_session.add(post)
        await db_session.commit()

        comment = models.Comment(
            post_id=post.id,
            nickname="User",
            email="user@test.com",
            content="Comment",
            is_approved=False,
        )
        db_session.add(comment)
        await db_session.commit()

        result = await approve_comment(db_session, comment.id, approved=True)
        assert result is not None
        assert result.is_approved is True

    async def test_delete_comment(self, db_session):
        """Test delete_comment removes comment."""
        post = models.Post(title="Delete Comment Post", slug="delete-comment-post", content="Content")
        db_session.add(post)
        await db_session.commit()

        comment = models.Comment(
            post_id=post.id,
            nickname="User",
            email="user@test.com",
            content="Comment to delete",
        )
        db_session.add(comment)
        await db_session.commit()
        comment_id = comment.id

        result = await delete_comment(db_session, comment_id)
        assert result is True

    async def test_delete_comment_cleans_likes_and_flags(self, db_session):
        """A like/flag row must never outliven its comment: deleting the
        comment (or, transitively, its post) removes them with it (ORM
        delete-orphan cascade). Previously these additive tables
        orphaned rows pointing at a deleted comment_id forever."""
        post = models.Post(title="Orphan Test Post", slug="orphan-test-post", content="Content")
        db_session.add(post)
        await db_session.commit()
        comment = models.Comment(post_id=post.id, nickname="U", email="u@t.com", content="c")
        db_session.add(comment)
        await db_session.commit()
        cid = comment.id
        db_session.add_all(
            [
                models.CommentLike(comment_id=cid, ip_key="127.0.0.2"),
                models.CommentFlag(comment_id=cid, ip_key="127.0.0.3", reason="spam"),
            ]
        )
        await db_session.commit()

        assert await delete_comment(db_session, cid) is True
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.CommentLike).where(models.CommentLike.comment_id == cid)
            )
        ).scalar_one() == 0
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.CommentFlag).where(models.CommentFlag.comment_id == cid)
            )
        ).scalar_one() == 0

    async def test_delete_post_cleans_comment_likes_and_flags(self, db_session):
        """Post deletion cascades to comments AND their votes/accusations."""
        post = models.Post(title="Post Orphan", slug="post-orphan", content="Content")
        db_session.add(post)
        await db_session.commit()
        comment = models.Comment(post_id=post.id, nickname="U", email="u@t.com", content="c")
        db_session.add(comment)
        await db_session.commit()
        cid = comment.id
        db_session.add(models.CommentLike(comment_id=cid, ip_key="127.0.0.4"))
        db_session.add(models.CommentFlag(comment_id=cid, ip_key="127.0.0.5"))
        await db_session.commit()

        assert await posts_service.delete_post(db_session, post.id) is True
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.CommentLike).where(models.CommentLike.comment_id == cid)
            )
        ).scalar_one() == 0
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.CommentFlag).where(models.CommentFlag.comment_id == cid)
            )
        ).scalar_one() == 0

    async def test_delete_post_cleans_reader_post_likes(self, db_session):
        """Post deletion purges the reader-like rows too (deep-dive finding).

        ReaderPostLike is an additive table with no ORM cascade — the
        same class as bookmarks/history/subscriptions, which _POST_CHILD_TABLES
        already covers. Without it, a deleted post left orphaned like rows that
        drifted the reader's like count and, on SQLite autoincrement id reuse,
        could surface a later post as "liked" without the reader ever liking it.
        """
        from app.auth import ReaderAccount

        reader = ReaderAccount(email="like@example.com", password="x", is_active=True)
        db_session.add(reader)
        await db_session.commit()
        post = models.Post(title="Like Orphan", slug="like-orphan", content="Content")
        db_session.add(post)
        await db_session.commit()
        db_session.add(models.ReaderPostLike(reader_id=reader.id, post_id=post.id))
        await db_session.commit()

        assert await posts_service.delete_post(db_session, post.id) is True
        remaining = (
            await db_session.execute(
                select(func.count()).select_from(models.ReaderPostLike).where(models.ReaderPostLike.post_id == post.id)
            )
        ).scalar_one()
        assert remaining == 0

    async def test_delete_post_cleans_guest_comment_subscriptions(self, db_session):
        """Post deletion purges anonymous thread subscriptions too.

        GuestCommentSubscription is an additive table with no ORM
        cascade from Post (the same class _POST_CHILD_TABLES covers). Without
        it, a deleted post left orphaned (email, post_id) rows that, on SQLite
        autoincrement id reuse, could deliver another post's comment emails to
        the guest who never opted into that thread — a genuine privacy/fan-out
        leak. Confirmed by the same deep-dive audit as reader likes.
        """
        post = models.Post(title="Guest Sub Orphan", slug="guest-sub-orphan", content="Content")
        db_session.add(post)
        await db_session.commit()
        db_session.add(
            models.GuestCommentSubscription(
                email="guest@example.com",
                post_id=post.id,
                token="token-guest-sub-orphan",
                is_confirmed=True,
            )
        )
        await db_session.commit()

        assert await posts_service.delete_post(db_session, post.id) is True
        remaining = (
            await db_session.execute(
                select(func.count())
                .select_from(models.GuestCommentSubscription)
                .where(models.GuestCommentSubscription.post_id == post.id)
            )
        ).scalar_one()
        assert remaining == 0

    async def test_delete_category_cleans_reader_follows(self, db_session):
        """Category deletion purges follow rows when no posts reference it.

        CategoryFollow is an additive table with no ORM cascade from
        Category — delete_category only refuses when posts reference the
        category, so a follower with zero posts left an orphaned row that, on
        SQLite autoincrement id reuse, re-pointed at an unrelated later
        category (deep-dive finding, same class as guest thread subs).
        """
        from app.auth import ReaderAccount

        reader = ReaderAccount(email="cat-follow@example.com", password="x", is_active=True)
        db_session.add(reader)
        await db_session.commit()
        category = models.Category(name="Follow Orphan Cat")
        db_session.add(category)
        await db_session.commit()
        db_session.add(models.CategoryFollow(reader_id=reader.id, category_id=category.id))
        await db_session.commit()

        with patch("app.repositories.categories.clear_categories_cache"):
            assert await delete_category(db_session, category.id) is True

        remaining = (
            await db_session.execute(
                select(func.count())
                .select_from(models.CategoryFollow)
                .where(models.CategoryFollow.category_id == category.id)
            )
        ).scalar_one()
        assert remaining == 0

    async def test_delete_category_disables_push_subscriptions_pinned_to_it(self, db_session):
        category = models.Category(name="Push Pin Delete Cat")
        other = models.Category(name="Push Pin Other Cat")
        db_session.add_all([category, other])
        await db_session.flush()
        pinned = models.PushSubscription(
            endpoint="https://push.example/delete-pinned",
            p256dh="key",
            auth="auth",
            want_new_posts=True,
            new_post_category_id=category.id,
        )
        untouched = models.PushSubscription(
            endpoint="https://push.example/delete-other",
            p256dh="key",
            auth="auth",
            want_new_posts=True,
            new_post_category_id=other.id,
        )
        db_session.add_all([pinned, untouched])
        await db_session.commit()

        with patch("app.repositories.categories.clear_categories_cache"):
            assert await delete_category(db_session, category.id) is True

        await db_session.refresh(pinned)
        await db_session.refresh(untouched)
        assert pinned.want_new_posts is False
        assert pinned.new_post_category_id is None
        assert untouched.want_new_posts is True
        assert untouched.new_post_category_id == other.id

    async def test_delete_tag_cleans_reader_follows(self, db_session):
        """Tag deletion purges follow rows when no posts reference it.

        Mirrors the CategoryFollow case: TagFollow is an additive table
        with no ORM cascade from Tag, so deleting a tag with followers but no
        posts left orphaned rows (deep-dive finding).
        """
        from app.auth import ReaderAccount

        reader = ReaderAccount(email="tag-follow@example.com", password="x", is_active=True)
        db_session.add(reader)
        await db_session.commit()
        tag = models.Tag(name="Follow Orphan Tag")
        db_session.add(tag)
        await db_session.commit()
        db_session.add(models.TagFollow(reader_id=reader.id, tag_id=tag.id))
        await db_session.commit()

        with patch("app.repositories.tags.clear_tags_cache"):
            assert await delete_tag(db_session, tag.id) is True

        remaining = (
            await db_session.execute(
                select(func.count()).select_from(models.TagFollow).where(models.TagFollow.tag_id == tag.id)
            )
        ).scalar_one()
        assert remaining == 0

    async def test_delete_series_cleans_reader_follows(self, db_session):
        """Series deletion purges follow rows too.

        SeriesFollow is an additive table with no ORM cascade from
        Series — deleting a series left orphaned follows that, on SQLite
        autoincrement id reuse, re-pointed at an unrelated later series
        (deep-dive finding, same class as category/tag follows).
        """
        from app.auth import ReaderAccount

        reader = ReaderAccount(email="series-follow@example.com", password="x", is_active=True)
        db_session.add(reader)
        await db_session.commit()
        series = models.Series(title="Follow Orphan Series", slug="follow-orphan-series")
        db_session.add(series)
        await db_session.commit()
        db_session.add(models.SeriesFollow(reader_id=reader.id, series_id=series.id))
        await db_session.commit()

        with (
            patch("app.repositories.series.clear_series_cache"),
            patch("app.repositories.series.clear_posts_list_cache"),
        ):
            assert await delete_series(db_session, series.id) is True

        remaining = (
            await db_session.execute(
                select(func.count()).select_from(models.SeriesFollow).where(models.SeriesFollow.series_id == series.id)
            )
        ).scalar_one()
        assert remaining == 0


class TestLikeCommentAtomicity:
    """like_comment must persist row + counter in ONE transaction."""

    async def _comment(self, db_session) -> models.Comment:
        post = models.Post(title="Like", slug="like-atomic", content="Content")
        db_session.add(post)
        await db_session.commit()
        comment = models.Comment(post_id=post.id, nickname="L", content="like me", is_approved=True)
        db_session.add(comment)
        await db_session.commit()
        return comment

    async def test_like_comment_bumps_counter_and_creates_row(self, db_session):
        comment = await self._comment(db_session)
        is_new, updated = await like_comment(db_session, comment.id, "ip-1")
        assert is_new is True
        assert updated is not None
        assert updated.likes == 1
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.CommentLike).where(models.CommentLike.comment_id == comment.id)
            )
        ).scalar_one() == 1

    async def test_like_comment_single_commit_survives_counter_commit_failure(self, db_session, monkeypatch):
        """A failed second commit must be UNREACHABLE — the like is one write.

        The old code committed the CommentLike insert first, then the atomic
        counter bump in a SECOND commit; a failure there left a committed row
        with no count and no re-sync path (comments can only ever be liked).
        Fail the second commit: the fixed code commits exactly once, so the
        like still lands atomically with row + counter intact; the old code
        would raise on that second commit after persisting the row.
        """
        comment = await self._comment(db_session)

        original_commit = db_session.commit
        calls = {"n": 0}

        def failing_second_commit():
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("simulated DB hiccup on the second commit")
            return original_commit()

        monkeypatch.setattr(db_session, "commit", failing_second_commit)

        is_new, updated = await like_comment(db_session, comment.id, "ip-1")

        # One commit total (the second is never reached): row + counter are
        # one atomic write.
        assert calls["n"] == 1
        assert is_new is True
        assert updated.likes == 1
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.CommentLike).where(models.CommentLike.comment_id == comment.id)
            )
        ).scalar_one() == 1


class TestSearchPosts:
    """Tests for search_posts function."""

    async def test_search_posts_empty_results(self, db_session):
        """Test search_posts with no matches."""
        posts, total = await search_posts(db_session, "nonexistentsearchterm12345")
        assert isinstance(posts, list)
        assert total == 0

    async def test_search_posts_by_title(self, db_session):
        """Test search_posts finds posts by title."""
        post = models.Post(
            title="Unique Search Term Post",
            slug="search-title-test",
            content="Some content",
            published=True,
        )
        db_session.add(post)
        await db_session.commit()

        posts, total = await search_posts(db_session, "Unique Search")
        assert total >= 1
        assert any("Unique Search" in p.title for p in posts)

    async def test_search_posts_by_content(self, db_session):
        """Test search_posts finds posts by content."""
        post = models.Post(
            title="Content Search Test",
            slug="search-content-test",
            content="This has a very unique content string XYZ123",
            published=True,
        )
        db_session.add(post)
        await db_session.commit()

        _posts, total = await search_posts(db_session, "XYZ123")
        assert total >= 1

    async def test_search_posts_pagination(self, db_session):
        """Test search_posts with pagination."""
        posts, _total = await search_posts(db_session, "test", page=1, limit=5)
        assert isinstance(posts, list)
        assert len(posts) <= 5

    async def test_has_searchable_token(self):
        """Only queries tsvector can tokenize should take the tsvector path.

        Postgres plainto_tsquery('english', ...) tokenizes punctuation-only
        input to an empty tsquery matching nothing, while the ILIKE substring
        path escapes and matches those literals — so punctuation-only queries
        must stay on the substring path for consistent cross-backend results
        (PG-harness finding).
        """
        from app.repositories.search import _has_searchable_token

        assert _has_searchable_token("python asyncio")
        assert _has_searchable_token("c++ 40%")
        assert not _has_searchable_token("%")
        assert not _has_searchable_token("___ ..")
        assert not _has_searchable_token("--")

    async def test_search_posts_percent_wildcard_matches_literally(self, db_session):
        """A bare % must not match every post — it is escaped (issue #20)."""
        db_session.add_all(
            [
                models.Post(
                    title="Plain Title",
                    slug="plain-title",
                    content="No percent here",
                    published=True,
                ),
                models.Post(
                    title="50% Off Deal",
                    slug="percent-deal",
                    content="Contains a literal percent",
                    published=True,
                ),
            ]
        )
        await db_session.commit()

        posts, total = await search_posts(db_session, "%")
        assert total == 1
        assert posts[0].title == "50% Off Deal"

    async def test_search_posts_underscore_wildcard_matches_literally(self, db_session):
        """A bare _ must not act as a single-char wildcard (issue #20)."""
        db_session.add_all(
            [
                models.Post(
                    title="Title One",
                    slug="title-one",
                    content="No underscores",
                    published=True,
                ),
                models.Post(
                    title="snake_case_note",
                    slug="snake-case-note",
                    content="Has underscores",
                    published=True,
                ),
            ]
        )
        await db_session.commit()

        posts, total = await search_posts(db_session, "_")
        assert total == 1
        assert posts[0].title == "snake_case_note"


class TestRelatedPosts:
    """Tests for get_related_posts function."""

    async def test_get_related_posts_not_found(self, db_session):
        """Test get_related_posts returns empty for non-existent post."""
        posts = await get_related_posts(db_session, 99999)
        assert isinstance(posts, list)

    async def test_get_related_posts_fallback_category(self, db_session):
        """Test get_related_posts falls back to category when no tags."""
        category = models.Category(name="Related Category")
        db_session.add(category)
        await db_session.commit()

        # Create source post
        source_post = models.Post(
            title="Source Post",
            slug="source-post-for-related",
            content="Source content",
            published=True,
            category_id=category.id,
        )
        db_session.add(source_post)
        await db_session.commit()

        # Create related post in same category
        related_post = models.Post(
            title="Related Post",
            slug="related-post-for-source",
            content="Related content",
            published=True,
            category_id=category.id,
        )
        db_session.add(related_post)
        await db_session.commit()

        posts = await get_related_posts(db_session, source_post.id)
        assert isinstance(posts, list)

    async def test_get_related_posts_with_tags_and_category(self, db_session):
        """Test get_related_posts with tags and category priority branch."""
        category = models.Category(name="Tag Related Category")
        db_session.add(category)
        await db_session.flush()

        tag1 = models.Tag(name="related-tag-1")
        tag2 = models.Tag(name="related-tag-2")
        db_session.add_all([tag1, tag2])
        await db_session.flush()

        # Source post with tags and category
        source_post = models.Post(
            title="Source Post With Tags",
            slug="source-with-tags",
            content="Source content",
            published=True,
            category_id=category.id,
        )
        source_post.tags.extend([tag1, tag2])
        db_session.add(source_post)
        await db_session.commit()

        # Related post in same category with shared tag
        related_post = models.Post(
            title="Related By Tags",
            slug="related-by-tags",
            content="Related content",
            published=True,
            category_id=category.id,
        )
        related_post.tags.append(tag1)
        db_session.add(related_post)
        await db_session.commit()

        # Unrelated post (different category, no shared tags)
        other_post = models.Post(
            title="Unrelated Post",
            slug="unrelated-post",
            content="Other content",
            published=True,
        )
        db_session.add(other_post)
        await db_session.commit()

        posts = await get_related_posts(db_session, source_post.id, limit=5)
        assert isinstance(posts, list)
        assert len(posts) >= 1
        # The related post should be in the results
        post_ids = [p.id for p in posts]
        assert related_post.id in post_ids
        # The source post itself should NOT be in the results
        assert source_post.id not in post_ids


class TestPopularPosts:
    """Tests for get_popular_posts function."""

    async def test_get_popular_posts(self, db_session):
        """Test get_popular_posts returns posts."""
        posts = await get_popular_posts(db_session, limit=5)
        assert isinstance(posts, list)
        assert len(posts) <= 5


class TestCacheInteraction:
    """Tests for cache interaction in CRUD operations."""

    async def test_get_categories_uses_cache(self, db_session):
        """Test get_categories checks the shared L1 cache before querying DB."""
        from app.infra.cache import categories_cache

        categories_cache["all_categories"] = ["cached"]
        result = await get_categories(db_session)
        assert result == ["cached"]

    async def test_get_tags_uses_cache(self, db_session):
        """Test get_tags checks the shared L1 cache before querying DB."""
        from app.infra.cache import tags_cache

        tags_cache["all_tags"] = ["cached_tag"]
        result = await get_tags(db_session)
        assert result == ["cached_tag"]

    async def test_create_post_clears_cache(self, db_session):
        """Test create_post clears caches after creation."""
        post_data = schemas.PostCreate(
            title="Cache Test Post",
            slug="cache-test-post",
            content="Content",
        )

        with (
            patch("app.services.post_lifecycle.clear_tags_cache") as mock_clear_tags,
            patch.object(db_session, "commit", new_callable=AsyncMock),
            patch.object(db_session, "refresh", new_callable=AsyncMock),
        ):
            await posts_service.create_post(db_session, post_data)

        mock_clear_tags.assert_called_once()

    async def test_create_category_clears_cache(self, db_session):
        """Test create_category clears category cache."""
        category_data = schemas.CategoryCreate(name="Cache Category")

        with patch("app.repositories.categories.clear_categories_cache") as mock_clear:
            with (
                patch.object(db_session, "commit", new_callable=AsyncMock),
                patch.object(db_session, "refresh", new_callable=AsyncMock),
            ):
                await create_category(db_session, category_data)

            mock_clear.assert_called_once()

    async def test_create_tag_clears_cache(self, db_session):
        """Test create_tag clears tag cache."""
        tag_data = schemas.TagCreate(name="Cache Tag")

        with patch("app.repositories.tags.clear_tags_cache") as mock_clear:
            with (
                patch.object(db_session, "commit", new_callable=AsyncMock),
                patch.object(db_session, "refresh", new_callable=AsyncMock),
            ):
                await create_tag(db_session, tag_data)

            mock_clear.assert_called_once()


class TestIncrementViewsAndLikes:
    """Tests for increment_views and increment_likes functions."""

    async def test_increment_views_not_found(self, db_session):
        """Test increment_views returns None for non-existent post."""
        result = await increment_views(db_session, 99999)
        assert result is None

    async def test_increment_views_success(self, db_session):
        """Test increment_views increments view count."""
        post = models.Post(
            title="Views Test",
            slug="views-test",
            content="Content",
            views=10,
        )
        db_session.add(post)
        await db_session.commit()

        result = await increment_views(db_session, post.id)
        assert result is not None
        assert result.views == 11

    async def test_increment_likes_not_found(self, db_session):
        """Test increment_likes returns None for non-existent post."""
        result = await increment_likes(db_session, 99999)
        assert result is None

    async def test_increment_likes_success(self, db_session):
        """Test increment_likes increments like count."""
        post = models.Post(
            title="Likes Test",
            slug="likes-test",
            content="Content",
            likes=5,
        )
        db_session.add(post)
        await db_session.commit()

        result = await increment_likes(db_session, post.id)
        assert result is not None
        assert result.likes == 6

    async def test_counter_updates_preserve_updated_at(self, db_session):
        old_updated = datetime(2024, 1, 2, 3, 4, 5)
        post = models.Post(
            title="Counter Timestamp",
            slug="counter-timestamp",
            content="Content",
            views=1,
            likes=1,
            published=True,
            updated_at=old_updated,
        )
        db_session.add(post)
        await db_session.commit()

        viewed = await increment_views(db_session, post.id)
        liked = await increment_likes(db_session, post.id)
        assert viewed is not None and liked is not None
        assert viewed.updated_at == old_updated
        assert liked.updated_at == old_updated

        from app.repositories.bookmarks import add_reader_post_like, remove_reader_post_like

        await add_reader_post_like(db_session, 7, post.id)
        await remove_reader_post_like(db_session, 7, post.id)
        await db_session.refresh(post)
        assert post.views == 2
        assert post.likes == 2
        assert post.updated_at == old_updated

    async def test_increment_views_commit_failure_rolls_back(self):
        """Test increment_views rolls back on commit failure."""
        mock_db = AsyncMock()
        mock_db.commit.side_effect = Exception("Commit failed")
        mock_result = MagicMock()
        mock_result.rowcount = 1
        mock_db.execute.return_value = mock_result

        with pytest.raises(Exception, match="Commit failed"):
            await increment_views(mock_db, 1)

        mock_db.rollback.assert_called_once()

    async def test_increment_views_recovers_from_daily_row_race(self):
        """Two concurrent first-view pageviews on a day resolve, not 500.

        The loser's commit hits the unique uq_post_views_daily_post_day row and
        must roll back, then re-apply the increments as atomic UPDATEs so the
        view is still counted and no IntegrityError escapes to the public
        POST /api/posts/{id}/view endpoint.
        """
        mock_db = AsyncMock()
        # First commit loses the race (IntegrityError); the recovery commit wins.
        mock_db.commit.side_effect = [
            IntegrityError("INSERT INTO post_views_daily", {}, Exception("UNIQUE constraint")),
            DEFAULT,
        ]
        mock_result = MagicMock()
        mock_result.rowcount = 1
        mock_db.execute.return_value = mock_result
        # The losing transaction never saw the other writer's daily row.
        mock_db.query.return_value.filter_by.return_value.first.return_value = None

        result = await increment_views(mock_db, 1)

        assert result is not None
        # Initial commit + recovery commit; the failed one was rolled back.
        assert mock_db.commit.call_count == 2
        mock_db.rollback.assert_called_once()

    async def test_increment_views_keeps_short_ttl_caches_warm(self, db_session):
        """Counter writes must not invalidate the whole public cache graph.

        Routine pageviews are high-frequency; clearing posts/series/search and
        publishing a Valkey invalidation on every view made the caches cold
        under traffic. Counters are allowed to lag within the short TTL while
        the live detail response still returns the incremented value.
        """
        post = models.Post(title="Cache Views", slug="cache-views", content="Content")
        db_session.add(post)
        await db_session.commit()

        cache.posts_list_cache[(1, 10, None, None)] = {"items": [{"id": post.id, "views": 0}]}

        result = await increment_views(db_session, post.id)

        assert result is not None
        assert result.views == 1
        assert len(cache.posts_list_cache) == 1


class TestReaderUpsertIdempotency:
    """Concurrent duplicate-key writes on reader follows/bookmarks/subscriptions
    must resolve as idempotent (re-fetch the winner) instead of 500."""

    async def test_add_reader_bookmark_recovers_from_duplicate_key_race(self):
        mock_db = AsyncMock()
        # The first commit loses the unique-key race; the recovery re-fetches the
        # winner WITHOUT a second write (no further commit is made).
        mock_db.commit.side_effect = [
            IntegrityError("INSERT INTO reader_bookmarks", {}, Exception("UNIQUE constraint")),
            DEFAULT,
        ]
        existing = MagicMock()
        # Pre-check sees no row; after the rollback the re-fetch sees the winner.
        mock_db.execute.return_value = MagicMock()
        mock_db.execute.return_value.scalars.return_value.first.side_effect = [None, existing]

        bookmark, created = await add_reader_bookmark(mock_db, 1, 2)

        assert created is False
        assert bookmark is existing
        # Only the failed attempt commits; no second write, rollback once.
        assert mock_db.commit.call_count == 1
        mock_db.rollback.assert_called_once()

    async def test_record_reading_history_recovers_from_duplicate_key_race(self):
        mock_db = AsyncMock()
        mock_db.commit.side_effect = [
            IntegrityError("INSERT INTO reading_history", {}, Exception("UNIQUE constraint")),
            None,
        ]
        existing = MagicMock()
        no_row = MagicMock(rowcount=0)
        merged = MagicMock(rowcount=1)
        found = MagicMock()
        found.scalars.return_value.first.return_value = existing
        mock_db.execute.side_effect = [no_row, merged, found]
        # The denormalized reading_minutes estimate reads the post's
        # content via db.get; a short post keeps minutes == 1.
        mock_db.get.return_value = models.Post(content="# Hello")

        row, created = await record_reading_history(mock_db, 1, 2)

        assert created is False
        assert row is existing
        assert mock_db.commit.call_count == 2
        mock_db.rollback.assert_called_once()

    async def test_record_reading_history_writes_naive_utc(self):
        """viewed_at written by the history upsert (and the ORM
        column default) is naive UTC — never an aware datetime — so no
        tzoffset can leak into a cache/serialization layer above the DB."""
        default = models.ReadingHistory.viewed_at.default.arg
        assert callable(default)
        # SQLAlchemy invokes column defaults with a context argument.
        assert default(None).tzinfo is None

        # Create path: hours stamped in the Python constructor must be naive.
        create_db = AsyncMock()
        create_result = MagicMock(rowcount=0)
        create_db.execute.return_value = create_result
        create_db.get.return_value = models.Post(content="# Hello")
        row, created = await record_reading_history(create_db, 1, 2)
        assert created is True
        assert row.viewed_at.tzinfo is None

        # Update path: the atomic UPDATE bump must carry a naive viewed_at.
        existing = MagicMock()
        update_result = MagicMock(rowcount=1)
        select_result = MagicMock()
        select_result.scalars.return_value.first.return_value = existing
        update_db = AsyncMock()
        update_db.execute.side_effect = [update_result, select_result]
        update_db.get.return_value = models.Post(content="# Hello")
        _, created = await record_reading_history(update_db, 1, 2)
        assert created is False
        stmt = update_db.execute.call_args_list[0].args[0]
        viewed_values = [v for v in stmt.compile().params.values() if isinstance(v, datetime)]
        assert viewed_values
        assert all(v.tzinfo is None for v in viewed_values)

    async def test_import_reader_history_recovers_from_duplicate_key_race(self):
        """Concurrent imports of the same previously-unseen post slug must not
        500 on the unique (reader_id, post_id) row.

        Both race through the existing_by_post check, both add a fresh row, and
        the loser's commit raises IntegrityError. The retry re-runs the merge:
        the winner's row is now found by the existing query, so it resolves as
        an idempotent existing entry instead of escaping as a 500. The docstring
        promises idempotency for exactly this retry-without-duplication case.
        """
        mock_db = AsyncMock()
        winner = MagicMock()
        winner.post_id = 2
        winner.viewed_at = datetime(2024, 3, 1, 10, 30, 0)

        def _post_result() -> MagicMock:
            result = MagicMock()
            # Projection row: (post_id, slug, reading_minutes).
            result.all.return_value = [(2, "race-post", 1)]
            return result

        def _history_result(rows: list) -> MagicMock:
            result = MagicMock()
            result.scalars.return_value = rows
            return result

        # Post projection then history pass; the first attempt sees no history
        # rows, the retry sees the winner (post rows present both attempts).
        mock_db.execute.side_effect = [
            _post_result(),
            _history_result([]),
            _post_result(),
            _history_result([winner]),
        ]
        # First commit loses the unique-key race; the recovery commit wins.
        mock_db.commit.side_effect = [
            IntegrityError("INSERT INTO reading_history", {}, Exception("UNIQUE constraint")),
            DEFAULT,
        ]

        imported, skipped = await import_reader_history(mock_db, 1, [("race-post", datetime(2024, 3, 1, 10, 30, 0))])

        assert (imported, skipped) == (1, 0)
        # Initial commit + recovery commit; the failed one was rolled back.
        assert mock_db.commit.call_count == 2
        mock_db.rollback.assert_called_once()

    async def test_increment_likes_commit_failure_rolls_back(self):
        """Test increment_likes rolls back on commit failure."""
        mock_db = AsyncMock()
        mock_db.commit.side_effect = Exception("Commit failed")
        mock_result = MagicMock()
        mock_result.rowcount = 1
        mock_db.execute.return_value = mock_result

        with pytest.raises(Exception, match="Commit failed"):
            await increment_likes(mock_db, 1)

        mock_db.rollback.assert_called_once()


class TestDeletePostForeignKey:
    """Tests for delete_post with foreign key constraints."""

    async def test_delete_post_with_comments(self, db_session):
        """Test delete_post successfully deletes post with associated comments (cascade)."""
        post = models.Post(title="Cascade Delete Post", slug="cascade-delete-post", content="Content")
        db_session.add(post)
        await db_session.flush()

        comment = models.Comment(
            post_id=post.id,
            nickname="Commenter",
            email="c@test.com",
            content="A comment",
        )
        db_session.add(comment)
        await db_session.commit()
        post_id = post.id

        result = await posts_service.delete_post(db_session, post_id)

        assert result is True
        # Comments should be cascade-deleted
        deleted_comment = await db_session.get(models.Comment, comment.id)
        assert deleted_comment is None

    async def test_delete_post_purges_orphan_child_rows(self, db_session):
        """delete_post must purge rows in the child tables (no DB-level
        FK, no ORM cascade) or every post delete leaves permanent orphan rows
        behind."""
        post = models.Post(title="Orphan Purge Post", slug="orphan-purge-post", content="Content")
        db_session.add(post)
        await db_session.flush()

        bookmark = models.ReaderBookmark(reader_id=42, post_id=post.id)
        history = models.ReadingHistory(reader_id=42, post_id=post.id, viewed_at=utc_now_naive())
        subscription = models.CommentSubscription(reader_id=42, post_id=post.id)
        daily = models.PostViewsDaily(post_id=post.id, day=utc_now_naive().date())
        highlight = models.ReaderHighlight(reader_id=42, post_id=post.id, text="passage")
        db_session.add_all([bookmark, history, subscription, daily, highlight])
        await db_session.commit()
        post_id = post.id

        result = await posts_service.delete_post(db_session, post_id)

        assert result is True
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.ReaderBookmark).where(models.ReaderBookmark.post_id == post_id)
            )
        ).scalar_one() == 0
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.ReadingHistory).where(models.ReadingHistory.post_id == post_id)
            )
        ).scalar_one() == 0
        assert (
            await db_session.execute(
                select(func.count())
                .select_from(models.CommentSubscription)
                .where(models.CommentSubscription.post_id == post_id)
            )
        ).scalar_one() == 0
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.PostViewsDaily).where(models.PostViewsDaily.post_id == post_id)
            )
        ).scalar_one() == 0
        assert (
            await db_session.execute(
                select(func.count())
                .select_from(models.ReaderHighlight)
                .where(models.ReaderHighlight.post_id == post_id)
            )
        ).scalar_one() == 0
        assert await db_session.get(models.Post, post_id) is None


class TestDeleteCategoryForeignKey:
    """Tests for delete_category with foreign key constraints."""

    async def test_delete_category_with_posts_raises_error(self, db_session):
        """Test delete_category raises ValueError when category has posts."""
        category = models.Category(name="Protected Category")
        db_session.add(category)
        await db_session.flush()

        post = models.Post(
            title="Post with Category",
            slug="post-with-category",
            content="Content",
            category_id=category.id,
        )
        db_session.add(post)
        await db_session.commit()

        with pytest.raises(ValueError, match="posts"):
            await delete_category(db_session, category.id)

    async def test_delete_category_without_posts(self, db_session):
        """Test delete_category succeeds when category has no posts."""
        category = models.Category(name="Empty Category")
        db_session.add(category)
        await db_session.commit()
        cat_id = category.id

        with patch("app.repositories.categories.clear_categories_cache"):
            result = await delete_category(db_session, cat_id)

        assert result is True
        assert await get_category(db_session, cat_id) is None


class TestDeleteTagForeignKey:
    """Tests for delete_tag with foreign key constraints."""

    async def test_delete_tag_with_posts_raises_error(self, db_session):
        """Test delete_tag raises ValueError when tag is used in posts."""
        tag = models.Tag(name="Protected Tag")
        db_session.add(tag)
        await db_session.flush()

        post = models.Post(
            title="Post with Tag",
            slug="post-with-tag",
            content="Content",
        )
        post.tags.append(tag)
        db_session.add(post)
        await db_session.commit()

        with pytest.raises(ValueError, match="posts"):
            await delete_tag(db_session, tag.id)

    async def test_delete_tag_without_posts(self, db_session):
        """Test delete_tag succeeds when tag has no posts."""
        tag = models.Tag(name="Unused Tag")
        db_session.add(tag)
        await db_session.commit()
        tag_id = tag.id

        with patch("app.repositories.tags.clear_tags_cache"):
            result = await delete_tag(db_session, tag_id)

        assert result is True
        assert await get_tag(db_session, tag_id) is None


class TestUpdatePostTagIds:
    """Tests for update_post with tag_ids field."""

    async def test_update_post_with_new_tag_ids(self, db_session):
        """Test update_post with tag_ids assigns tags to post."""
        tag1 = models.Tag(name="updated-tag-1")
        tag2 = models.Tag(name="updated-tag-2")
        db_session.add_all([tag1, tag2])
        await db_session.commit()

        post = models.Post(
            title="Tag IDs Update Test",
            slug="tag-ids-update-test",
            content="Content",
        )
        db_session.add(post)
        await db_session.commit()

        update_data = schemas.PostUpdate(tag_ids=[tag1.id, tag2.id])
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)

        assert result is not None
        assert len(result.tags) == 2
        tag_ids = [t.id for t in result.tags]
        assert tag1.id in tag_ids
        assert tag2.id in tag_ids

    async def test_update_post_replace_tag_ids(self, db_session):
        """Test update_post with tag_ids replaces existing tags."""
        old_tag = models.Tag(name="old-tag")
        new_tag = models.Tag(name="new-tag")
        db_session.add_all([old_tag, new_tag])
        await db_session.commit()

        post = models.Post(
            title="Replace Tags Test",
            slug="replace-tags-test",
            content="Content",
        )
        post.tags.append(old_tag)
        db_session.add(post)
        await db_session.commit()

        assert len(post.tags) == 1

        update_data = schemas.PostUpdate(tag_ids=[new_tag.id])
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)

        assert result is not None
        assert len(result.tags) == 1
        assert result.tags[0].id == new_tag.id

    async def test_update_post_deduplicates_repeated_tag_ids(self, db_session):
        tag = models.Tag(name="deduped-tag")
        db_session.add(tag)
        post = models.Post(title="Dedupe Tags", slug="dedupe-tags", content="Content")
        db_session.add(post)
        await db_session.commit()

        update_data = schemas.PostUpdate(tag_ids=[tag.id, tag.id])
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)

        assert result is not None
        assert [t.id for t in result.tags] == [tag.id]

    async def test_update_post_clear_tag_ids(self, db_session):
        """Test update_post with empty tag_ids removes all tags."""
        tag1 = models.Tag(name="clear-tag-1")
        db_session.add(tag1)
        await db_session.commit()

        post = models.Post(
            title="Clear Tags Test",
            slug="clear-tags-test",
            content="Content",
        )
        post.tags.append(tag1)
        db_session.add(post)
        await db_session.commit()

        assert len(post.tags) == 1

        update_data = schemas.PostUpdate(tag_ids=[])
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)

        assert result is not None
        assert len(result.tags) == 0


class TestUpdatePostValidation:
    """update_post FK/reference validation.

    category_id/series_id already raise ValueError on an unknown id; until this
    round author_id was assigned blindly (serializing author: null, 404ing the
    writer archive/RSS, and silently missing the author-follow fan-out) and
    unknown tag_ids were silently dropped from the save. Both must now reject
    with a clear ValueError like the sibling fields.
    """

    async def test_update_post_rejects_unknown_author_id(self, db_session):
        """An author_id that no longer exists must raise ValueError."""
        post = models.Post(title="Orphan Author", slug="orphan-author-test", content="Content")
        db_session.add(post)
        await db_session.commit()

        update_data = schemas.PostUpdate(author_id=99999)
        with pytest.raises(ValueError, match="99999"):
            await posts_service.update_post(db_session, post.id, update_data)

    async def test_update_post_accepts_known_author_id(self, db_session):
        """A valid author_id reassignment still saves cleanly."""
        user = auth.User(username="writer2", password="x", role=auth.ROLE_EDITOR)
        db_session.add(user)
        await db_session.commit()

        post = models.Post(title="Reassign", slug="reassign-author-test", content="Content")
        db_session.add(post)
        await db_session.commit()

        update_data = schemas.PostUpdate(author_id=user.id)
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)
        assert result is not None
        assert result.author_id == user.id

    async def test_update_post_rejects_unknown_tag_ids(self, db_session):
        """An unknown tag id must raise ValueError listing the missing ids, not
        silently disappear from the save (same contract as the admin route)."""
        tag = models.Tag(name="keep")
        db_session.add(tag)
        await db_session.commit()

        post = models.Post(title="Unknown Tag", slug="unknown-tag-test", content="Content")
        db_session.add(post)
        await db_session.commit()

        update_data = schemas.PostUpdate(tag_ids=[tag.id, 99999])
        with pytest.raises(ValueError, match="99999"):
            await posts_service.update_post(db_session, post.id, update_data)

    async def test_update_post_clear_tag_ids_still_works(self, db_session):
        """An EMPTY tag_ids list (clearing all tags) is not an unknown-id error."""
        tag = models.Tag(name="to-clear")
        db_session.add(tag)
        await db_session.commit()

        post = models.Post(title="Clear Tags", slug="clear-tags-test", content="Content")
        post.tags.append(tag)
        db_session.add(post)
        await db_session.commit()
        assert len(post.tags) == 1

        update_data = schemas.PostUpdate(tag_ids=[])
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)
        assert result is not None
        assert len(result.tags) == 0


class TestIntegrityErrorHandling:
    """Tests for IntegrityError handling in category/tag CRUD operations."""

    async def test_create_category_duplicate_integrity_error(self, db_session):
        """Test create_category raises ValueError on duplicate name (IntegrityError)."""
        category = models.Category(name="Duplicate Cat")
        db_session.add(category)
        await db_session.commit()

        category_data = schemas.CategoryCreate(name="Duplicate Cat")
        with (
            patch("app.repositories.categories.clear_categories_cache"),
            pytest.raises(ValueError, match="already exists"),
        ):
            await create_category(db_session, category_data)

    async def test_update_category_duplicate_integrity_error(self, db_session):
        """Test update_category raises ValueError on duplicate name (IntegrityError)."""
        cat1 = models.Category(name="Category One")
        cat2 = models.Category(name="Category Two")
        db_session.add_all([cat1, cat2])
        await db_session.commit()

        update_data = schemas.CategoryCreate(name="Category One")
        with (
            patch("app.repositories.categories.clear_categories_cache"),
            pytest.raises(ValueError, match="already exists"),
        ):
            await update_category(db_session, cat2.id, update_data)

    async def test_create_tag_duplicate_integrity_error(self, db_session):
        """Test create_tag raises ValueError on duplicate name (IntegrityError)."""
        tag = models.Tag(name="Duplicate Tag")
        db_session.add(tag)
        await db_session.commit()

        tag_data = schemas.TagCreate(name="Duplicate Tag")
        with (
            patch("app.repositories.tags.clear_tags_cache"),
            pytest.raises(ValueError, match="already exists"),
        ):
            await create_tag(db_session, tag_data)

    async def test_update_tag_duplicate_integrity_error(self, db_session):
        """Test update_tag raises ValueError on duplicate name (IntegrityError)."""
        tag1 = models.Tag(name="Tag One")
        tag2 = models.Tag(name="Tag Two")
        db_session.add_all([tag1, tag2])
        await db_session.commit()

        update_data = schemas.TagCreate(name="Tag One")
        with (
            patch("app.repositories.tags.clear_tags_cache"),
            pytest.raises(ValueError, match="already exists"),
        ):
            await update_tag(db_session, tag2.id, update_data)

    async def test_create_post_duplicate_slug_integrity_error(self, db_session):
        """Test create_post raises ValueError on duplicate slug (IntegrityError)."""
        post = models.Post(title="Original Post", slug="duplicate-slug-test", content="Content")
        db_session.add(post)
        await db_session.commit()

        post_data = schemas.PostCreate(title="Duplicate Post", slug="duplicate-slug-test", content="Other content")
        with (
            patch("app.services.post_lifecycle.clear_tags_cache"),
            pytest.raises(ValueError, match="already exists"),
        ):
            await posts_service.create_post(db_session, post_data)

    async def test_update_post_duplicate_slug_integrity_error(self, db_session):
        """Test update_post raises ValueError on duplicate slug (IntegrityError)."""
        post1 = models.Post(title="Post One", slug="post-one-slug", content="Content")
        post2 = models.Post(title="Post Two", slug="post-two-slug", content="Content")
        db_session.add(post1)
        db_session.add(post2)
        await db_session.commit()

        update_data = schemas.PostUpdate(slug="post-one-slug")
        with (
            patch("app.services.post_lifecycle.clear_tags_cache"),
            pytest.raises(ValueError, match="already exists"),
        ):
            await posts_service.update_post(db_session, post2.id, update_data)


class TestCreatePostCoverImage:
    """Tests for cover_image handling in create_post."""

    async def test_create_post_with_cover_image(self, db_session):
        """Test creating a post with cover_image saves it correctly."""
        post_data = schemas.PostCreate(
            title="Cover Image Post",
            slug="cover-image-post-test",
            content="Content",
            cover_image="https://example.com/cover.jpg",
        )

        with patch("app.services.post_lifecycle.clear_tags_cache"):
            post = await posts_service.create_post(db_session, post_data)

        assert post.cover_image == "https://example.com/cover.jpg"

    async def test_create_post_without_cover_image_defaults_none(self, db_session):
        """Test creating a post without cover_image defaults to None."""
        post_data = schemas.PostCreate(
            title="No Cover Post",
            slug="no-cover-post-test",
            content="Content",
        )

        with patch("app.services.post_lifecycle.clear_tags_cache"):
            post = await posts_service.create_post(db_session, post_data)

        assert post.cover_image is None


class TestUpdatePostCoverImage:
    """Tests for cover_image handling in update_post."""

    async def test_update_post_with_cover_image(self, db_session):
        """Test updating a post's cover_image via update_post."""
        post = models.Post(
            title="Update Cover Post",
            slug="update-cover-post",
            content="Content",
        )
        db_session.add(post)
        await db_session.commit()

        update_data = schemas.PostUpdate(cover_image="https://example.com/updated.jpg")
        with patch("app.services.post_lifecycle.clear_tags_cache"):
            result = await posts_service.update_post(db_session, post.id, update_data)

        assert result is not None
        assert result.cover_image == "https://example.com/updated.jpg"
