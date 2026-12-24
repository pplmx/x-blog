"""Tests for stats endpoint."""


async def test_get_stats(client):
    """Test get blog stats endpoint."""
    response = await client.get("/api/stats")
    assert response.status_code == 200
    data = response.json()

    # Check all expected fields exist
    assert "total_posts" in data
    assert "published_posts" in data
    assert "scheduled_posts" in data
    assert "total_categories" in data
    assert "total_tags" in data
    assert "total_comments" in data
    assert "total_views" in data
    assert "total_likes" in data

    # Check types
    assert isinstance(data["total_posts"], int)
    assert isinstance(data["published_posts"], int)
    assert isinstance(data["scheduled_posts"], int)
    assert isinstance(data["total_categories"], int)
    assert isinstance(data["total_tags"], int)
    assert isinstance(data["total_comments"], int)
    assert isinstance(data["total_views"], int)
    assert isinstance(data["total_likes"], int)


async def test_stats_has_request_id(client):
    """Test stats endpoint returns request ID header."""
    response = await client.get("/api/stats")
    assert response.status_code == 200
    assert "X-Request-ID" in response.headers


async def test_stats_values_non_negative(client):
    """Test all stats values are non-negative."""
    response = await client.get("/api/stats")
    assert response.status_code == 200
    data = response.json()

    assert data["total_posts"] >= 0
    assert data["published_posts"] >= 0
    assert data["total_categories"] >= 0
    assert data["total_tags"] >= 0
    assert data["total_comments"] >= 0
    assert data["total_views"] >= 0


async def test_stats_published_less_than_total(client):
    """Test published posts <= total posts."""
    response = await client.get("/api/stats")
    assert response.status_code == 200
    data = response.json()

    assert data["published_posts"] <= data["total_posts"]


async def test_stats_scheduled_post_not_counted_publicly(client, auth_headers):
    """A future-dated post is invisible in every public stats total."""
    await client.post(
        "/api/posts",
        json={
            "title": "Scheduled Stats Post",
            "slug": "scheduled-stats-post",
            "content": "Not published yet",
            "published": True,
            "publish_at": "2099-01-01T00:00:00",
        },
        headers=auth_headers,
    )
    response = await client.get("/api/stats")
    assert response.status_code == 200
    data = response.json()
    assert data["published_posts"] == 0
    assert data["scheduled_posts"] == 0
    assert data["total_posts"] == 0


async def test_stats_public_counts_ignore_drafts_and_scheduled(client, auth_headers):
    """Drafts/scheduled posts do not leak through the public aggregate counts."""
    await client.post(
        "/api/posts",
        json={"title": "Real Draft", "slug": "real-draft", "content": "working draft", "published": False},
        headers=auth_headers,
    )
    await client.post(
        "/api/posts",
        json={
            "title": "Scheduled Post",
            "slug": "scheduled-post",
            "content": "not yet",
            "published": True,
            "publish_at": "2099-01-01T00:00:00",
        },
        headers=auth_headers,
    )
    response = await client.get("/api/stats")
    assert response.status_code == 200
    data = response.json()
    assert data["total_posts"] == 0
    assert data["published_posts"] == 0
    assert data["scheduled_posts"] == 0


async def test_stats_no_longer_exposes_pending(client, db_session):
    """GET /api/stats must NOT expose the moderation backlog.

    The unauthenticated endpoint previously answered pending_comments — the
    live unmoderated-queue depth. That let a spammer poll to learn whether
    their comment was still pending and scrape queue depth. The count moved
    to the admin-scoped /api/admin/stats/comments; the public response must
    not carry it (semantics preserved by test_reader_comment_stats).
    """
    from datetime import datetime

    from app import models

    post = models.Post(title="Stats Pending Post", slug="stats-pending-post", content="x", published=True)
    db_session.add(post)
    await db_session.flush()
    db_session.add_all(
        [
            models.Comment(post_id=post.id, nickname="A", content="pending", is_approved=False, reviewed_at=None),
            models.Comment(
                post_id=post.id,
                nickname="B",
                content="rejected",
                is_approved=False,
                reviewed_at=datetime(2024, 1, 1),
            ),
            models.Comment(post_id=post.id, nickname="C", content="approved", is_approved=True),
        ]
    )
    await db_session.commit()

    data = (await client.get("/api/stats")).json()
    # Pending is gone from the public surface entirely; only approved comments
    # on the public post are counted.
    assert "pending_comments" not in data
    assert data["total_comments"] == 1


async def test_admin_blog_stats_are_scoped_and_include_every_state(client, auth_headers, db_session):
    """The admin stats endpoint keeps the unfiltered dashboard counts."""
    from datetime import UTC, datetime, timedelta

    from app import models

    now = datetime.now(UTC).replace(tzinfo=None)
    public_post = models.Post(
        title="Public",
        slug="stats-admin-public",
        content="x",
        published=True,
        views=10,
        likes=2,
    )
    draft_post = models.Post(
        title="Draft",
        slug="stats-admin-draft",
        content="x",
        published=False,
        views=7,
        likes=3,
    )
    scheduled_post = models.Post(
        title="Scheduled",
        slug="stats-admin-scheduled",
        content="x",
        published=True,
        publish_at=now + timedelta(days=1),
        views=5,
        likes=1,
    )
    db_session.add_all([public_post, draft_post, scheduled_post])
    await db_session.flush()
    db_session.add_all(
        [
            models.Comment(post_id=public_post.id, nickname="A", content="approved", is_approved=True),
            models.Comment(post_id=public_post.id, nickname="B", content="pending", is_approved=False),
            models.Comment(post_id=public_post.id, nickname="C", content="rejected", is_approved=False),
        ]
    )
    await db_session.commit()

    assert (await client.get("/api/admin/stats/blog")).status_code == 401
    response = await client.get("/api/admin/stats/blog", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["total_posts"] == 3
    assert data["published_posts"] == 1
    assert data["scheduled_posts"] == 1
    assert data["total_comments"] == 3
    assert data["total_views"] == 22
    assert data["total_likes"] == 6

    public = (await client.get("/api/stats")).json()
    assert public["total_posts"] == 1
    assert public["published_posts"] == 1
    assert public["scheduled_posts"] == 0
    assert public["total_comments"] == 1
    assert public["total_views"] == 10
    assert public["total_likes"] == 2
