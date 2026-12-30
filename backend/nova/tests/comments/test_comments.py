import pytest
from sqlalchemy import select, update


@pytest.fixture(scope="function")
async def post(client, auth_headers):
    response = await client.post(
        "/api/posts",
        json={
            "title": "Test Post",
            "slug": "test-post",
            "content": "Test content",
            "published": True,
        },
        headers=auth_headers,
    )
    return response.json()


async def test_create_comment(client, post):
    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Test User",
            "email": "test@example.com",
            "content": "Test comment",
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["nickname"] == "Test User"
    assert "email" not in data
    assert "ip_address" not in data
    assert data["content"] == "Test comment"
    assert data["post_id"] == post["id"]


async def test_create_comment_nul_rejected_422(client, post):
    """A NUL byte in any comment string must be a 422 gate, not an uncaught
    psycopg bind error -> 500."""
    for field in ("nickname", "email", "content"):
        payload = {
            "nickname": "Test User",
            "email": "test@example.com",
            "content": "Test comment",
        }
        payload[field] = "xx\x00yy"
        response = await client.post(
            f"/api/comments/post/{post['id']}",
            json=payload,
        )
        assert response.status_code == 422, f"{field} should be 422, got {response.status_code}"


async def test_create_comment_honeypot_rejected(client, post):
    """A non-empty `website` honeypot field must be rejected (bot signal)."""
    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Bot",
            "email": "bot@example.com",
            "content": "Click my link",
            "website": "http://spam.example.com",
        },
    )
    assert response.status_code == 422


async def test_create_comment_honeypot_empty_passes(client, post):
    """An empty honeypot field (normal human form) does not break submission."""
    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Test User",
            "email": "test@example.com",
            "content": "Test comment",
            "website": "",
        },
    )
    assert response.status_code == 201


async def test_posts_list_includes_comment_count(client, post, auth_headers):
    """PostList should expose comment_count, counting approved comments only.

    Comment create/approve must auto-invalidate the cached posts list; no manual cache clears here.
    """
    # No comments yet -> 0
    assert (await client.get("/api/posts")).json()["items"][0]["comment_count"] == 0

    # Add an unapproved comment -> still 0 (not counted)
    unapproved = (
        await client.post(
            f"/api/comments/post/{post['id']}",
            json={
                "nickname": "Spammer",
                "email": "spam@example.com",
                "content": "Buy now!",
            },
        )
    ).json()
    assert (await client.get("/api/posts")).json()["items"][0]["comment_count"] == 0

    # Approve it -> count becomes 1 (posts list cache invalidated on approve)
    await client.patch(
        f"/api/comments/{unapproved['id']}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert (await client.get("/api/posts")).json()["items"][0]["comment_count"] == 1


async def test_public_comment_list_never_selects_pii_columns(client, auth_headers, post, test_engine):
    """Public comment reads must not fetch email/ip/reply-notify secrets."""
    from sqlalchemy import event as _event

    created = await client.post(
        f"/api/comments/post/{post['id']}",
        json={"nickname": "Proj", "email": "proj@example.com", "content": "projected comment"},
    )
    assert created.status_code == 201
    await client.patch(
        f"/api/comments/{created.json()['id']}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(str(statement))

    _event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
    try:
        listed = await client.get(f"/api/comments/post/{post['id']}")
    finally:
        _event.remove(test_engine.sync_engine, "before_cursor_execute", capture)

    assert listed.status_code == 200, listed.text
    comment_selects = [s for s in statements if "FROM comments" in s]
    assert comment_selects
    assert all(
        "comments.email" not in s and "comments.ip_address" not in s and "comments.reply_notify_token" not in s
        for s in comment_selects
    ), comment_selects


async def test_list_comments_unknown_post_404(client):
    """An unknown post id must 404 on the list, not return an empty page."""
    list_response = await client.get("/api/comments/post/999999")
    assert list_response.status_code == 404
    assert list_response.json()["error"]["code"] == "NOT_FOUND"


async def test_create_comment_rejects_malformed_email(client, post):
    """A non-email 'email' is rejected with 422 instead of being persisted."""
    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Garbage",
            "email": "not-an-email",
            "content": "Should not be stored",
        },
    )
    assert response.status_code == 422


async def test_create_comment_requires_moderation(client, post, auth_headers):
    """Comments can never self-approve: is_approved is server-controlled."""
    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Spammer",
            "email": "spam@example.com",
            "content": "Buy now!",
            "is_approved": True,
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["is_approved"] is False

    # Not visible publicly until an admin approves it
    list_response = await client.get(f"/api/comments/post/{post['id']}")
    assert len(list_response.json()["items"]) == 0

    approve_response = await client.patch(
        f"/api/comments/{data['id']}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert approve_response.status_code == 200


@pytest.fixture(scope="function")
async def draft_post(client, auth_headers):
    response = await client.post(
        "/api/posts",
        json={
            "title": "Draft Post",
            "slug": "draft-post",
            "content": "Not yet public",
            "published": False,
        },
        headers=auth_headers,
    )
    return response.json()


async def test_create_comment_on_draft_post_returns_404(client, draft_post):
    """Draft posts are invisible publicly, so commenting on them must 404.

    Without this guard the comment endpoint leaked that a hidden post exists
    (201 for drafts vs 400 "Post not found" for unknown ids) and let visitors
    queue comments on drafts that surface once the post goes public.
    """
    assert (await client.get(f"/api/posts/{draft_post['slug']}")).status_code == 404
    response = await client.post(
        f"/api/comments/post/{draft_post['id']}",
        json={
            "nickname": "Probe",
            "email": "probe@example.com",
            "content": "Should not be accepted",
        },
    )
    assert response.status_code == 404
    data = response.json()
    assert data["error"]["code"] == "NOT_FOUND"
    # The draft must not be discoverable via the comment list either — listing
    # 404s like create/like so draft ids are not an existence oracle.
    assert (await client.get(f"/api/comments/post/{draft_post['id']}")).status_code == 404


async def test_create_comment_on_scheduled_future_post_returns_404(client, auth_headers):
    """A scheduled post is not public before publish_at, so comments must 404."""
    future = "2099-01-01T00:00:00"
    response = await client.post(
        "/api/posts",
        json={
            "title": "Scheduled Post",
            "slug": "scheduled-post",
            "content": "Coming soon",
            "published": True,
            "publish_at": future,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201
    post_id = response.json()["id"]

    assert (await client.get("/api/posts/scheduled-post")).status_code == 404
    comment = await client.post(
        f"/api/comments/post/{post_id}",
        json={
            "nickname": "Probe",
            "email": "probe@example.com",
            "content": "Should not be accepted",
        },
    )
    assert comment.status_code == 404
    assert comment.json()["error"]["code"] == "NOT_FOUND"


async def test_list_comments(client, post, auth_headers):
    create_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Test User",
            "email": "test@example.com",
            "content": "Test comment",
        },
    )
    # Comments require moderation before appearing publicly
    await client.patch(
        f"/api/comments/{create_response.json()['id']}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    response = await client.get(f"/api/comments/post/{post['id']}")
    assert response.status_code == 200
    data = response.json()
    assert "items" in data
    assert len(data["items"]) == 1
    assert data["items"][0]["nickname"] == "Test User"
    assert data["total"] == 1
    assert data["page"] == 1
    assert data["limit"] == 20


async def test_list_comments_omits_pii(client, post, auth_headers):
    """Public comment list must not leak ip_address / email."""
    create_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Private User",
            "email": "private@example.com",
            "content": "Private comment",
        },
    )
    assert create_response.status_code == 201
    comment_id = create_response.json()["id"]
    await client.patch(
        f"/api/comments/{comment_id}/approve",
        json={"approved": True},
        headers=auth_headers,
    )

    # The created comment stores an IP (derived from the request); the list
    # endpoint must not surface it or the commenter's email.
    response = await client.get(f"/api/comments/post/{post['id']}")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert "ip_address" not in item
    assert "email" not in item
    assert item["nickname"] == "Private User"
    assert item["content"] == "Private comment"
    assert item["id"] == comment_id


async def test_list_comments_pagination(client, post, auth_headers):
    # Create 5 comments
    comment_ids = []
    for i in range(5):
        create_response = await client.post(
            f"/api/comments/post/{post['id']}",
            json={
                "nickname": f"User {i}",
                "email": f"user{i}@example.com",
                "content": f"Comment {i}",
            },
        )
        comment_ids.append(create_response.json()["id"])

    # Approve all comments so they appear publicly
    for comment_id in comment_ids:
        await client.patch(
            f"/api/comments/{comment_id}/approve",
            json={"approved": True},
            headers=auth_headers,
        )

    # Get first page with limit 2
    response = await client.get(f"/api/comments/post/{post['id']}?page=1&limit=2")
    assert response.status_code == 200
    data = response.json()
    assert len(data["items"]) == 2
    assert data["total"] == 5
    assert data["page"] == 1
    assert data["limit"] == 2
    assert data["total_pages"] == 3

    # Get second page
    response = await client.get(f"/api/comments/post/{post['id']}?page=2&limit=2")
    data = response.json()
    assert len(data["items"]) == 2
    assert data["page"] == 2


async def test_list_comments_pagination_stable_with_tied_timestamps(client, db_session, post, auth_headers):
    """Offset paging must never repeat/skip comments when many share a created_at.

    A bulk-restore (restore_backup stamps created_at verbatim from the snapshot)
    or a same-instant burst yields tied timestamps. Sorting on created_at alone
    resolves ties by query plan, so the same comment can surface on two pages
    while another is skipped — crud pagination appends an id tiebreak, making
    the paging order deterministic.
    """
    from datetime import datetime

    from app import models

    for i in range(7):
        await _create_approved_comment(client, db_session, post["id"], f"Tie{i}", f"tied {i}", auth_headers)
    # Collapse every comment into a single instant (the tied-timestamp scenario).
    stamp = datetime(2024, 5, 1, 12, 0, 0)
    await db_session.execute(
        update(models.Comment).values({models.Comment.created_at: stamp}).execution_options(synchronize_session=False)
    )
    await db_session.commit()
    # The 7 comment ids in insertion order — the deterministic tiebreak axis.
    comment_ids = [
        row[0] for row in (await db_session.execute(select(models.Comment.id).order_by(models.Comment.id))).all()
    ]
    assert len(comment_ids) == 7

    expected = {
        # With all timestamps tied, id is the deterministic tiebreak:
        "newest": list(reversed(comment_ids)),  # created_at desc, then id desc
        "oldest": comment_ids,  # created_at asc, then id asc
        "likes": list(reversed(comment_ids)),  # likes tie, then created_at desc, id desc
    }
    for sort, order in expected.items():
        seen: list[int] = []
        page = 1
        for _ in range(10):
            data = (
                await client.get(
                    f"/api/comments/post/{post['id']}",
                    params={"sort": sort, "page": page, "limit": 3},
                )
            ).json()
            seen.extend(c["id"] for c in data["items"])
            if page >= data["total_pages"]:
                break
            page += 1
        assert len(seen) == 7, f"{sort}: got {len(seen)} rows across pages (repeat or skip?): {seen}"
        assert seen == order, f"{sort}: expected deterministic order {order}, got {seen}"


async def test_list_comments_keyword_filters_within_thread(client, post, auth_headers):
    """A q param on the thread list narrows to matching approved comments —
    the "search inside this thread" gap."""
    contents = ["Docker is the key", "An unrelated topic", "Docker compose too"]
    ids = []
    for content in contents:
        created = await client.post(
            f"/api/comments/post/{post['id']}",
            json={"nickname": "User", "email": f"u{len(ids)}@example.com", "content": content},
        )
        cid = created.json()["id"]
        ids.append(cid)
        await client.patch(
            f"/api/comments/{cid}/approve",
            json={"approved": True},
            headers=auth_headers,
        )

    # Unscoped list returns all three.
    full = await client.get(f"/api/comments/post/{post['id']}")
    assert len(full.json()["items"]) == 3

    # Scoped to "Docker": only the two matching rows, total reflects the filter.
    filtered = await client.get(f"/api/comments/post/{post['id']}", params={"q": "Docker"})
    assert filtered.status_code == 200
    items = filtered.json()["items"]
    assert len(items) == 2
    assert filtered.json()["total"] == 2
    assert {c["content"] for c in items} == {"Docker is the key", "Docker compose too"}

    # Case-insensitive substring: "docker" matches the same two.
    lower = await client.get(f"/api/comments/post/{post['id']}", params={"q": "docker"})
    assert len(lower.json()["items"]) == 2

    # No match is an empty result that still paginates sanely.
    empty = await client.get(f"/api/comments/post/{post['id']}", params={"q": "zzz-no-such-term"})
    assert empty.json()["items"] == []
    assert empty.json()["total"] == 0


async def test_list_comments_keyword_escapes_like_metacharacters(client, post, auth_headers):
    """A q of '%' or '_' must be treated literally, not as SQL wildcards —
    else one % returns every comment (follow-on, search_posts parity)."""
    for content in ["literal percent", "literal underscore"]:
        created = await client.post(
            f"/api/comments/post/{post['id']}",
            json={"nickname": "User", "email": "m@example.com", "content": content},
        )
        await client.patch(
            f"/api/comments/{created.json()['id']}/approve",
            json={"approved": True},
            headers=auth_headers,
        )

    # '%' as a literal search term matches nothing (not everything).
    response = await client.get(f"/api/comments/post/{post['id']}", params={"q": "%"})
    assert response.json()["items"] == []
    assert response.json()["total"] == 0


async def test_delete_comment(client, post, auth_headers):
    create_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Test User",
            "email": "test@example.com",
            "content": "Test comment",
        },
    )
    comment_id = create_response.json()["id"]
    response = await client.delete(
        f"/api/comments/{comment_id}",
        headers=auth_headers,
    )
    assert response.status_code == 204
    list_response = await client.get(f"/api/comments/post/{post['id']}")
    assert len(list_response.json()["items"]) == 0


async def test_delete_comment_reparents_nested_replies(client, post, auth_headers, db_session):
    from app import models

    parent = models.Comment(post_id=post["id"], nickname="Parent", content="parent", is_approved=True)
    db_session.add(parent)
    await db_session.flush()
    child = models.Comment(
        post_id=post["id"],
        nickname="Child",
        content="child",
        parent_id=parent.id,
        is_approved=True,
    )
    db_session.add(child)
    await db_session.flush()
    grandchild = models.Comment(
        post_id=post["id"],
        nickname="Grandchild",
        content="grandchild",
        parent_id=child.id,
        is_approved=True,
    )
    db_session.add(grandchild)
    await db_session.commit()

    response = await client.delete(f"/api/comments/{child.id}", headers=auth_headers)
    assert response.status_code == 204
    await db_session.refresh(grandchild)
    assert grandchild.parent_id == parent.id
    assert await db_session.get(models.Comment, child.id) is None


async def test_delete_comment_not_found(client, auth_headers):
    response = await client.delete(
        "/api/comments/99999",
        headers=auth_headers,
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_delete_comment_requires_auth(client, post):
    create_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Test User",
            "email": "test@example.com",
            "content": "Test comment",
        },
    )
    comment_id = create_response.json()["id"]
    response = await client.delete(f"/api/comments/{comment_id}")
    assert response.status_code == 401


async def test_approve_comment(client, post, auth_headers):
    create_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Test User",
            "email": "test@example.com",
            "content": "Test comment",
        },
    )
    comment_id = create_response.json()["id"]
    response = await client.patch(
        f"/api/comments/{comment_id}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert response.json()["is_approved"] is True


async def test_approve_comment_not_found(client, auth_headers):
    response = await client.patch(
        "/api/comments/99999/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_approve_comment_unauthorized(client, post):
    create_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Test User",
            "email": "test@example.com",
            "content": "Test comment",
        },
    )
    comment_id = create_response.json()["id"]
    response = await client.patch(
        f"/api/comments/{comment_id}/approve",
        json={"approved": True},
    )
    assert response.status_code == 401


# --- Comment likes ---


async def test_like_comment(client, post, auth_headers):
    create_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={"nickname": "Test User", "email": "test@example.com", "content": "Nice snippet"},
    )
    comment_id = create_response.json()["id"]
    approved = await client.patch(
        f"/api/comments/{comment_id}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert approved.status_code == 200
    response = await client.post(f"/api/comments/{comment_id}/like")
    assert response.status_code == 201  # first like from this source creates
    data = response.json()
    assert data["id"] == comment_id
    assert data["likes"] == 1


async def test_like_reader_comment_serializes_reader_after_fresh_load(client, post, auth_headers, db_session):
    """Liking a reader-authored comment must eager-load Comment.reader.

    Production uses a fresh AsyncSession per request; a db.refresh-only reload
    leaves the relationship unloaded and serializing CommentPublic hits a
    MissingGreenlet 500. Expunge the shared test identity map to reproduce the
    fresh-session condition.
    """
    registered = await client.post(
        "/api/reader/register",
        json={"email": "like-reader@example.com", "password": "readerpass123", "display_name": "Riki"},
    )
    assert registered.status_code == 201, registered.text
    token = registered.json()["access_token"]
    created = await client.post(
        f"/api/comments/post/{post['id']}",
        json={"nickname": "forged", "email": "forged@example.com", "content": "reader comment"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert created.status_code == 201, created.text
    comment_id = created.json()["id"]
    approved = await client.patch(
        f"/api/comments/{comment_id}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert approved.status_code == 200, approved.text

    db_session.expunge_all()
    response = await client.post(f"/api/comments/{comment_id}/like")
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["likes"] == 1
    assert data["reader"]["display_name"] == "Riki"


async def test_like_comment_is_idempotent_per_source(client, post, auth_headers):
    """A second like from the same source is a no-op (security review).

    Comments ranking by 'most helpful' must count distinct supporters, not
    click spam: the same dedupe semantics as flags, so one caller (or many
    calls from one IP) cannot inflate the count.
    """
    create_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={"nickname": "Test User", "email": "test@example.com", "content": "Again"},
    )
    comment_id = create_response.json()["id"]
    approved = await client.patch(
        f"/api/comments/{comment_id}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert approved.status_code == 200
    first = await client.post(f"/api/comments/{comment_id}/like")
    assert first.status_code == 201  # new like from this source
    assert first.json()["likes"] == 1
    second = await client.post(f"/api/comments/{comment_id}/like")
    assert second.status_code == 200  # idempotent no-op
    assert second.json()["likes"] == 1


async def test_like_comment_exposes_likes_on_public_list(client, post, auth_headers):
    create_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={"nickname": "Test User", "email": "test@example.com", "content": "Snippet"},
    )
    comment_id = create_response.json()["id"]
    approved = await client.patch(
        f"/api/comments/{comment_id}/approve",
        json={"approved": True},
        headers=auth_headers,
    )
    assert approved.status_code == 200
    liked = await client.post(f"/api/comments/{comment_id}/like")
    assert liked.status_code == 201  # first like from this source creates
    listed = (await client.get(f"/api/comments/post/{post['id']}")).json()["items"]
    assert [c["likes"] for c in listed if c["id"] == comment_id] == [1]


async def test_like_comment_not_found(client):
    response = await client.post("/api/comments/99999/like")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_huge_comment_id_is_422_not_500(client):
    """An out-of-range comment id must be a 422, never a 500.

    Mirrors the posts fix: an unbounded ``comment_id: int`` path
    param fed an oversized-beyond-64-bit value into the DBAPI bind and 500'd
    the public like route. The IdInt bound turns it into the repo-standard 422.
    """
    huge = "9" * 25
    response = await client.post(f"/api/comments/{huge}/like")
    assert response.status_code == 422
    assert "error" in response.json()


async def test_like_comment_on_non_public_post_returns_404(client, db_session, draft_post):
    """A comment on a hidden post must 404 like an unknown id."""
    from app import models

    comment = models.Comment(
        post_id=draft_post["id"],
        nickname="Probe",
        email="probe@example.com",
        content="hidden comment",
    )
    db_session.add(comment)
    await db_session.flush()
    response = await client.post(f"/api/comments/{comment.id}/like")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_like_pending_comment_returns_404_without_leaking_content(client, post):
    """Pending comments are not public: the like route must not reveal or tally them."""
    create_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={"nickname": "Pending", "email": "p@example.com", "content": "pending secret body"},
    )
    assert create_response.status_code == 201
    comment_id = create_response.json()["id"]
    response = await client.post(f"/api/comments/{comment_id}/like")
    assert response.status_code == 404
    assert "pending secret body" not in response.text
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def _create_approved_comment(client, db_session, post_id, nickname, content, auth_headers, likes=0):
    """Create a comment, seed it with likes from DISTINCT sources, approve it.

    Likes are per-(comment, ip_key), so seeding them through repeated same-IP
    HTTP calls (the TestClient always peers from 127.0.0.1) would collapse to a
    single like. Insert distinct source rows directly so the 'most helpful'
    ordering tests exercise real distinct supporters.
    """
    from app import models

    created = await client.post(
        f"/api/comments/post/{post_id}",
        json={"nickname": nickname, "email": f"{nickname}@example.com", "content": content},
    )
    assert created.status_code == 201
    cid = created.json()["id"]
    for i in range(likes):
        db_session.add(models.CommentLike(comment_id=cid, ip_key=f"127.0.0.{i + 2}"))
    if likes:
        await db_session.execute(
            update(models.Comment)
            .where(models.Comment.id == cid)
            .values({models.Comment.likes: likes})
            .execution_options(synchronize_session=False)
        )
        await db_session.commit()
    approved = await client.patch(f"/api/comments/{cid}/approve", json={"approved": True}, headers=auth_headers)
    assert approved.status_code == 200
    return cid


async def test_list_comments_sort_likes_most_helpful_first(client, db_session, post, auth_headers):
    """sort=likes orders approved comments by like count desc."""
    low = await _create_approved_comment(client, db_session, post["id"], "Low", "not as helpful", auth_headers, likes=1)
    high = await _create_approved_comment(
        client, db_session, post["id"], "High", "the helpful answer", auth_headers, likes=5
    )
    mid = await _create_approved_comment(client, db_session, post["id"], "Mid", "kinda helpful", auth_headers, likes=3)

    items = (await client.get(f"/api/comments/post/{post['id']}", params={"sort": "likes"})).json()["items"]
    ids = [c["id"] for c in items]
    # Most helpful first; the 5-like comment leads.
    assert [c for c in ids if c in {low, high, mid}] == [high, mid, low]


async def test_list_comments_sort_oldest_first(client, db_session, post, auth_headers):
    """sort=oldest returns approved comments by created_at asc."""
    first = await _create_approved_comment(client, db_session, post["id"], "First", "first comment", auth_headers)
    second = await _create_approved_comment(client, db_session, post["id"], "Second", "second comment", auth_headers)
    third = await _create_approved_comment(client, db_session, post["id"], "Third", "third comment", auth_headers)

    items = (await client.get(f"/api/comments/post/{post['id']}", params={"sort": "oldest"})).json()["items"]
    ids = [c["id"] for c in items]
    assert [c for c in ids if c in {first, second, third}] == [first, second, third]


async def test_list_comments_default_sort_newest_first(client, db_session, post, auth_headers):
    """With no sort param, comments return newest-first (backwards compatible)."""
    first = await _create_approved_comment(client, db_session, post["id"], "Old", "older comment", auth_headers)
    second = await _create_approved_comment(client, db_session, post["id"], "New", "newer comment", auth_headers)

    items = (await client.get(f"/api/comments/post/{post['id']}")).json()["items"]
    ids = [c["id"] for c in items]
    assert [c for c in ids if c in {first, second}] == [second, first]


async def test_list_comments_rejects_invalid_sort(client, post):
    """An unknown sort value is rejected with 422 (validated at the boundary)."""
    response = await client.get(f"/api/comments/post/{post['id']}", params={"sort": "random"})
    assert response.status_code == 422


async def test_create_comment_on_nonexistent_post(client):
    """Creating a comment on a non-existent post should return 404.

    404 (not 400) matches the visibility guard: hidden drafts, scheduled
    posts and nonexistent ids all answer the same way, so the endpoint no
    longer leaks whether a hidden post exists.
    """
    response = await client.post(
        "/api/comments/post/99999",
        json={
            "nickname": "Test User",
            "email": "test@example.com",
            "content": "Test comment",
        },
    )
    assert response.status_code == 404
    assert "not found" in response.json()["error"]["message"]


async def test_create_comment_with_parent_from_different_post(client, post, auth_headers):
    """Replying to a parent comment from a different post should return 400."""
    # Create a second post
    other_post = await client.post(
        "/api/posts",
        json={
            "title": "Another Post",
            "slug": "another-post",
            "content": "More content",
            "published": True,
        },
        headers=auth_headers,
    )
    assert other_post.status_code in (200, 201), f"Failed to create second post: {other_post.json()}"

    # Create a comment on the original post
    parent_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Parent",
            "email": "parent@example.com",
            "content": "Parent comment",
        },
    )
    parent_id = parent_response.json()["id"]

    # Try to create a reply on the other post referencing the parent
    response = await client.post(
        f"/api/comments/post/{other_post.json()['id']}",
        json={
            "nickname": "Child",
            "email": "child@example.com",
            "content": "Reply to parent",
            "parent_id": parent_id,
        },
    )
    assert response.status_code == 400
    assert "Parent comment does not belong to this post" in response.json()["error"]["message"]


async def test_create_comment_with_out_of_range_parent_id_is_422(client, post):
    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Child",
            "email": "child@example.com",
            "content": "Reply",
            "parent_id": 2_147_483_648,
        },
    )
    assert response.status_code == 422


async def test_create_comment_with_nonexistent_parent(client, post):
    """Replying to a non-existent parent comment should return 400."""
    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Child",
            "email": "child@example.com",
            "content": "Reply",
            "parent_id": 99999,
        },
    )
    assert response.status_code == 400
    assert "Parent comment with id 99999 not found" in response.json()["error"]["message"]


async def test_create_comment_rejects_reply_to_unapproved_parent(client, post):
    """A reply to a pending (awaiting-approval) parent comment must return 400.

    API-created comments are never auto-approved, so a pending parent is not
    publicly visible; allowing a reply could orphan an approved reply under a
    parent a moderator later rejects.
    """
    parent_response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Pending Parent",
            "email": "parent@example.com",
            "content": "Awaiting approval",
        },
    )
    assert parent_response.status_code == 201
    pending_parent_id = parent_response.json()["id"]

    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "Child",
            "email": "child@example.com",
            "content": "Reply to pending parent",
            "parent_id": pending_parent_id,
        },
    )
    assert response.status_code == 400
    assert "Cannot reply to a comment awaiting approval" in response.json()["error"]["message"]


async def test_list_comments_rejects_invalid_pagination(client, post):
    """Negative/zero/oversized limits must be rejected, not 500."""
    response = await client.get(f"/api/comments/post/{post['id']}?limit=-1")
    assert response.status_code == 422

    response = await client.get(f"/api/comments/post/{post['id']}?limit=0")
    assert response.status_code == 422

    response = await client.get(f"/api/comments/post/{post['id']}?limit=1000")
    assert response.status_code == 422

    response = await client.get(f"/api/comments/post/{post['id']}?page=0")
    assert response.status_code == 422


async def test_create_comment_rejects_overlong_nickname(client, post):
    """Over-length nickname must be rejected as 422, never stored or 500.

    Regresses the schema/column mismatch: on PostgreSQL an over-length
    nickname used to surface as an uncaught DataError -> 500; the max_length
    boundary now rejects it consistently on every backend.
    """
    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "n" * 51,
            "email": "test@example.com",
            "content": "Too long a nickname",
        },
    )
    assert response.status_code == 422

    list_response = await client.get(f"/api/comments/post/{post['id']}")
    assert len(list_response.json()["items"]) == 0


async def test_create_comment_rejects_overlong_content(client, post):
    """Over-length comment content is rejected as 422 (bounded CommentBase.content).

    The public comment endpoint is unauthenticated, so an unbounded content field
    would let anyone bloat the DB/response with multi-MB bodies.
    """
    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "tester",
            "email": "test@example.com",
            "content": "x" * 5001,
        },
    )
    assert response.status_code == 422


async def test_create_comment_accepts_boundary_length_content(client, post):
    """Exactly max_length (5000) content is accepted."""
    response = await client.post(
        f"/api/comments/post/{post['id']}",
        json={
            "nickname": "tester",
            "email": "test@example.com",
            "content": "x" * 5000,
        },
    )
    assert response.status_code == 201
