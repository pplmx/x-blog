"""Admin tag/category merge contract tests.

Covers both taxonomies end to end: post relationship moves/deduplication,
follow merges with notify OR and no duplicate reader rows, missing/self
validation, cache invalidation, admin-only access, audit events, the defined
no-alias historical behavior for merged ids, and backup/content-health
consistency. Runs on SQLite and PostgreSQL through the shared test engine.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select

from app import models
from app.services import admin as admin_service
from app.services import audit as audit_service


def _follow(reader_id: int, *, category_id: int | None = None, tag_id: int | None = None, notify: bool, when: datetime):
    if category_id is not None:
        return models.CategoryFollow(reader_id=reader_id, category_id=category_id, notify=notify, created_at=when)
    assert tag_id is not None
    return models.TagFollow(reader_id=reader_id, tag_id=tag_id, notify=notify, created_at=when)


async def _events(db_session, action: str) -> list[models.AuditLog]:
    stmt = select(models.AuditLog).where(models.AuditLog.action == action).order_by(models.AuditLog.id)
    return list((await db_session.execute(stmt)).scalars().all())


async def test_merge_category_moves_posts_and_merges_follows(client, auth_headers, db_session, monkeypatch):
    source = models.Category(name="Source Cat")
    target = models.Category(name="Target Cat")
    db_session.add_all([source, target])
    await db_session.flush()
    source_id, target_id = source.id, target.id

    db_session.add_all(
        [
            models.Post(
                title="Source 1",
                slug="merge-cat-1",
                content="Body",
                published=True,
                category_id=source_id,
            ),
            models.Post(
                title="Source 2",
                slug="merge-cat-2",
                content="Body",
                published=False,
                category_id=source_id,
            ),
            models.Post(
                title="Target 1",
                slug="merge-cat-3",
                content="Body",
                published=True,
                category_id=target_id,
            ),
            models.Post(title="None", slug="merge-cat-4", content="Body", published=True),
        ]
    )
    earlier = datetime(2026, 1, 1)
    later = datetime(2026, 1, 2)
    db_session.add_all(
        [
            models.PushSubscription(
                endpoint="https://push.example/merge-source",
                p256dh="key",
                auth="auth",
                want_new_posts=True,
                new_post_category_id=source_id,
            ),
            models.PushSubscription(
                endpoint="https://push.example/merge-target",
                p256dh="key",
                auth="auth",
                want_new_posts=True,
                new_post_category_id=target_id,
            ),
            _follow(1, category_id=source_id, notify=True, when=earlier),
            _follow(2, category_id=source_id, notify=False, when=earlier),
            _follow(2, category_id=target_id, notify=True, when=later),
            _follow(3, category_id=target_id, notify=False, when=earlier),
            _follow(4, category_id=source_id, notify=True, when=earlier),
        ]
    )
    await db_session.commit()

    cache_calls: list[str] = []
    monkeypatch.setattr(admin_service, "clear_posts_list_cache", lambda: cache_calls.append("posts"))
    monkeypatch.setattr(admin_service, "clear_categories_cache", lambda: cache_calls.append("categories"))
    monkeypatch.setattr(admin_service, "clear_tags_cache", lambda: cache_calls.append("tags"))

    response = await client.post(
        f"/api/admin/categories/{source_id}/merge",
        json={"target_id": target_id},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "source_id": source_id,
        "source_name": "Source Cat",
        "target_id": target_id,
        "target_name": "Target Cat",
        "moved_posts": 2,
        "deduplicated_posts": 0,
        "moved_follows": 2,
        "deduplicated_follows": 1,
    }
    assert cache_calls == ["posts", "categories", "tags"]

    db_session.expire_all()
    assert await db_session.get(models.Category, source_id) is None
    assert await db_session.get(models.Category, target_id) is not None
    posts = {post.slug: post for post in (await db_session.execute(select(models.Post))).scalars()}
    assert posts["merge-cat-1"].category_id == target_id
    assert posts["merge-cat-2"].category_id == target_id
    assert posts["merge-cat-3"].category_id == target_id
    assert posts["merge-cat-4"].category_id is None

    subs = {sub.endpoint: sub for sub in (await db_session.execute(select(models.PushSubscription))).scalars().all()}
    assert subs["https://push.example/merge-source"].new_post_category_id == target_id
    assert subs["https://push.example/merge-target"].new_post_category_id == target_id

    follows = list(
        (await db_session.execute(select(models.CategoryFollow).order_by(models.CategoryFollow.reader_id))).scalars()
    )
    assert [(f.reader_id, f.category_id, f.notify) for f in follows] == [
        (1, target_id, True),
        (2, target_id, True),
        (3, target_id, False),
        (4, target_id, True),
    ]
    assert next(f for f in follows if f.reader_id == 2).created_at == earlier

    events = await _events(db_session, audit_service.ACTION_CATEGORY_MERGE)
    assert len(events) == 1
    assert events[0].actor_id is not None
    assert "Source Cat -> Target Cat" in events[0].target_summary
    assert '"moved_posts": 2' in events[0].metadata_json
    assert '"deduplicated_follows": 1' in events[0].metadata_json


async def test_merge_tag_deduplicates_posts_and_merges_follows(client, auth_headers, db_session, monkeypatch):
    source = models.Tag(name="Source Tag")
    target = models.Tag(name="Target Tag")
    db_session.add_all([source, target])
    await db_session.flush()
    source_id, target_id = source.id, target.id

    p_source = models.Post(
        title="Tag source",
        slug="merge-tag-1",
        content="Body",
        published=True,
        tags=[source],
    )
    p_both = models.Post(
        title="Tag both",
        slug="merge-tag-2",
        content="Body",
        published=True,
        tags=[source, target],
    )
    p_target = models.Post(
        title="Tag target",
        slug="merge-tag-3",
        content="Body",
        published=True,
        tags=[target],
    )
    db_session.add_all([p_source, p_both, p_target])
    earlier = datetime(2026, 1, 1)
    later = datetime(2026, 1, 2)
    db_session.add_all(
        [
            _follow(1, tag_id=source_id, notify=True, when=earlier),
            _follow(2, tag_id=source_id, notify=False, when=earlier),
            _follow(2, tag_id=target_id, notify=True, when=later),
            _follow(3, tag_id=target_id, notify=False, when=earlier),
            _follow(4, tag_id=source_id, notify=True, when=earlier),
        ]
    )
    await db_session.commit()
    post_ids = {p_source.id, p_both.id, p_target.id}

    cache_calls: list[str] = []
    monkeypatch.setattr(admin_service, "clear_posts_list_cache", lambda: cache_calls.append("posts"))
    monkeypatch.setattr(admin_service, "clear_categories_cache", lambda: cache_calls.append("categories"))
    monkeypatch.setattr(admin_service, "clear_tags_cache", lambda: cache_calls.append("tags"))

    response = await client.post(
        f"/api/admin/tags/{source_id}/merge",
        json={"target_id": target_id},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "source_id": source_id,
        "source_name": "Source Tag",
        "target_id": target_id,
        "target_name": "Target Tag",
        "moved_posts": 1,
        "deduplicated_posts": 1,
        "moved_follows": 2,
        "deduplicated_follows": 1,
    }
    assert cache_calls == ["posts", "categories", "tags"]

    db_session.expire_all()
    assert await db_session.get(models.Tag, source_id) is None
    assert await db_session.get(models.Tag, target_id) is not None
    rows = (await db_session.execute(select(models.post_tags.c.post_id, models.post_tags.c.tag_id))).all()
    assert {tag_id for _, tag_id in rows} == {target_id}
    assert len(rows) == 3
    assert {post_id for post_id, _ in rows} == post_ids

    follows = list((await db_session.execute(select(models.TagFollow).order_by(models.TagFollow.reader_id))).scalars())
    assert [(f.reader_id, f.tag_id, f.notify) for f in follows] == [
        (1, target_id, True),
        (2, target_id, True),
        (3, target_id, False),
        (4, target_id, True),
    ]
    assert next(f for f in follows if f.reader_id == 2).created_at == earlier

    # Admin list counts stay accurate and merged source disappears.
    tags = (await client.get("/api/admin/tags", headers=auth_headers)).json()
    assert all(tag["id"] != source_id for tag in tags)
    assert next(tag for tag in tags if tag["id"] == target_id)["post_count"] == 3

    # Source endpoints stop resolving; deleting target with posts still 400s.
    assert (await client.get(f"/api/tags/{source_id}")).status_code == 404
    assert (await client.delete(f"/api/admin/tags/{source_id}", headers=auth_headers)).status_code == 404
    assert (await client.delete(f"/api/admin/tags/{target_id}", headers=auth_headers)).status_code == 400

    events = await _events(db_session, audit_service.ACTION_TAG_MERGE)
    assert len(events) == 1
    assert "Source Tag -> Target Tag" in events[0].target_summary
    assert '"deduplicated_posts": 1' in events[0].metadata_json


async def test_merge_invalidates_cached_public_taxonomy_and_post_lists(client, auth_headers, db_session):
    cat_source = models.Category(name="Cache Source Cat")
    cat_target = models.Category(name="Cache Target Cat")
    tag_source = models.Tag(name="Cache Source Tag")
    tag_target = models.Tag(name="Cache Target Tag")
    db_session.add_all([cat_source, cat_target, tag_source, tag_target])
    await db_session.flush()
    post = models.Post(
        title="Cached post",
        slug="cache-merge-post",
        content="Body",
        published=True,
        category_id=cat_source.id,
        tags=[tag_source],
    )
    db_session.add(post)
    await db_session.commit()

    # Warm the taxonomy and filtered post-list caches before either merge.
    assert any(c["id"] == cat_source.id for c in (await client.get("/api/categories")).json())
    assert any(t["id"] == tag_source.id for t in (await client.get("/api/tags")).json())
    cat_before = (await client.get(f"/api/posts?category_id={cat_source.id}")).json()
    assert cat_before["pagination"]["total"] == 1
    tag_before = (await client.get(f"/api/posts?tag_id={tag_source.id}")).json()
    assert tag_before["pagination"]["total"] == 1

    cat_merge = await client.post(
        f"/api/admin/categories/{cat_source.id}/merge",
        json={"target_id": cat_target.id},
        headers=auth_headers,
    )
    assert cat_merge.status_code == 200, cat_merge.text

    cats_after = (await client.get("/api/categories")).json()
    assert all(c["id"] != cat_source.id for c in cats_after)
    assert next(c for c in cats_after if c["id"] == cat_target.id)["post_count"] == 1
    cat_after = (await client.get(f"/api/posts?category_id={cat_source.id}")).json()
    assert cat_after["pagination"]["total"] == 0

    tag_merge = await client.post(
        f"/api/admin/tags/{tag_source.id}/merge",
        json={"target_id": tag_target.id},
        headers=auth_headers,
    )
    assert tag_merge.status_code == 200, tag_merge.text

    tags_after = (await client.get("/api/tags")).json()
    assert all(t["id"] != tag_source.id for t in tags_after)
    assert next(t for t in tags_after if t["id"] == tag_target.id)["post_count"] == 1
    tag_after = (await client.get(f"/api/posts?tag_id={tag_source.id}")).json()
    assert tag_after["pagination"]["total"] == 0


async def test_merge_validation_rejects_self_and_missing_without_writes(client, auth_headers, db_session, monkeypatch):
    cat_source = models.Category(name="Validation Source Cat")
    cat_target = models.Category(name="Validation Target Cat")
    tag_source = models.Tag(name="Validation Source Tag")
    tag_target = models.Tag(name="Validation Target Tag")
    db_session.add_all([cat_source, cat_target, tag_source, tag_target])
    await db_session.flush()
    post = models.Post(
        title="Validation post",
        slug="merge-validation-post",
        content="Body",
        published=True,
        category_id=cat_source.id,
        tags=[tag_source],
    )
    db_session.add(post)
    db_session.add(_follow(9, category_id=cat_source.id, notify=True, when=datetime(2026, 1, 1)))
    db_session.add(_follow(9, tag_id=tag_source.id, notify=True, when=datetime(2026, 1, 1)))
    await db_session.commit()
    cat_source_id, cat_target_id = cat_source.id, cat_target.id
    tag_source_id, tag_target_id = tag_source.id, tag_target.id

    cache_calls: list[str] = []
    monkeypatch.setattr(admin_service, "clear_posts_list_cache", lambda: cache_calls.append("posts"))
    monkeypatch.setattr(admin_service, "clear_categories_cache", lambda: cache_calls.append("categories"))
    monkeypatch.setattr(admin_service, "clear_tags_cache", lambda: cache_calls.append("tags"))

    assert (
        await client.post(
            f"/api/admin/categories/{cat_source_id}/merge",
            json={"target_id": cat_source_id},
            headers=auth_headers,
        )
    ).status_code == 400
    assert (
        await client.post(
            "/api/admin/categories/999999/merge",
            json={"target_id": cat_target_id},
            headers=auth_headers,
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/api/admin/categories/{cat_source_id}/merge",
            json={"target_id": 999999},
            headers=auth_headers,
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/api/admin/categories/{cat_source_id}/merge",
            json={"target_id": 0},
            headers=auth_headers,
        )
    ).status_code == 422
    assert (
        await client.post(
            f"/api/admin/tags/{tag_source_id}/merge",
            json={"target_id": tag_source_id},
            headers=auth_headers,
        )
    ).status_code == 400
    assert (
        await client.post(
            "/api/admin/tags/999999/merge",
            json={"target_id": tag_target_id},
            headers=auth_headers,
        )
    ).status_code == 404
    assert (
        await client.post(
            f"/api/admin/tags/{tag_source_id}/merge",
            json={"target_id": 999999},
            headers=auth_headers,
        )
    ).status_code == 404

    assert cache_calls == []
    db_session.expire_all()
    assert await db_session.get(models.Category, cat_source_id) is not None
    assert await db_session.get(models.Tag, tag_source_id) is not None
    posts = (await db_session.execute(select(models.Post))).scalars().all()
    assert [p.category_id for p in posts] == [cat_source_id]
    tag_rows = (await db_session.execute(select(models.post_tags.c.tag_id))).scalars().all()
    assert tag_rows == [tag_source_id]
    assert len((await db_session.execute(select(models.CategoryFollow))).scalars().all()) == 1
    assert len((await db_session.execute(select(models.TagFollow))).scalars().all()) == 1
    assert await _events(db_session, audit_service.ACTION_CATEGORY_MERGE) == []
    assert await _events(db_session, audit_service.ACTION_TAG_MERGE) == []


async def test_merge_requires_admin_and_allows_editor(client, auth_headers, editor_headers, db_session):
    cat_source = models.Category(name="Auth Source Cat")
    cat_target = models.Category(name="Auth Target Cat")
    tag_source = models.Tag(name="Auth Source Tag")
    tag_target = models.Tag(name="Auth Target Tag")
    db_session.add_all([cat_source, cat_target, tag_source, tag_target])
    await db_session.commit()

    anon = await client.post(
        f"/api/admin/categories/{cat_source.id}/merge",
        json={"target_id": cat_target.id},
    )
    assert anon.status_code == 401

    registration = await client.post(
        "/api/reader/register",
        json={"email": "merge-reader@example.com", "password": "readerpass123"},
    )
    reader_headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    reader_cat = await client.post(
        f"/api/admin/categories/{cat_source.id}/merge",
        json={"target_id": cat_target.id},
        headers=reader_headers,
    )
    assert reader_cat.status_code == 401
    reader_tag = await client.post(
        f"/api/admin/tags/{tag_source.id}/merge",
        json={"target_id": tag_target.id},
        headers=reader_headers,
    )
    assert reader_tag.status_code == 401

    # Editors are admins (same tier as category/tag CRUD), and both succeed.
    editor_cat = await client.post(
        f"/api/admin/categories/{cat_source.id}/merge",
        json={"target_id": cat_target.id},
        headers=editor_headers,
    )
    assert editor_cat.status_code == 200, editor_cat.text
    editor_tag = await client.post(
        f"/api/admin/tags/{tag_source.id}/merge",
        json={"target_id": tag_target.id},
        headers=editor_headers,
    )
    assert editor_tag.status_code == 200, editor_tag.text

    # Admin (superuser) token remains able to read the resulting audit trail.
    cat_events = await client.get(
        f"/api/admin/audit-logs?action={audit_service.ACTION_CATEGORY_MERGE}",
        headers=auth_headers,
    )
    assert cat_events.status_code == 200
    assert cat_events.json()["pagination"]["total"] == 1
    assert cat_events.json()["items"][0]["actor_role"] == "editor"


async def test_merge_no_alias_and_backup_health_consistency(client, auth_headers, db_session):
    cat_source = models.Category(name="Alias Source Cat")
    cat_target = models.Category(name="Alias Target Cat")
    tag_source = models.Tag(name="Alias Source Tag")
    tag_target = models.Tag(name="Alias Target Tag")
    db_session.add_all([cat_source, cat_target, tag_source, tag_target])
    await db_session.flush()
    post = models.Post(
        title="Alias post",
        slug="alias-merge-post",
        content="Body",
        published=True,
        category_id=cat_source.id,
        tags=[tag_source],
    )
    db_session.add(post)
    await db_session.commit()

    cat_merge = await client.post(
        f"/api/admin/categories/{cat_source.id}/merge",
        json={"target_id": cat_target.id},
        headers=auth_headers,
    )
    assert cat_merge.status_code == 200, cat_merge.text
    tag_merge = await client.post(
        f"/api/admin/tags/{tag_source.id}/merge",
        json={"target_id": tag_target.id},
        headers=auth_headers,
    )
    assert tag_merge.status_code == 200, tag_merge.text
    # The test fixture shares one AsyncSession across requests with
    # expire_on_commit=False; drop stale ORM relationship state before the
    # backup query joins Post.tags.
    db_session.expire_all()

    # Defined historical behavior: no alias/slug redirect is created; the old
    # numeric ids 404 on item/admin endpoints and match no posts in old
    # query-filter deep links.
    assert (await client.get(f"/api/categories/{cat_source.id}")).status_code == 404
    assert (await client.get(f"/api/tags/{tag_source.id}")).status_code == 404
    assert (await client.delete(f"/api/admin/categories/{cat_source.id}", headers=auth_headers)).status_code == 404
    assert (await client.delete(f"/api/admin/tags/{tag_source.id}", headers=auth_headers)).status_code == 404
    assert (await client.get(f"/api/posts?category_id={cat_source.id}")).json()["pagination"]["total"] == 0
    assert (await client.get(f"/api/posts?tag_id={tag_source.id}")).json()["pagination"]["total"] == 0
    redirect_count = (await db_session.execute(select(func.count()).select_from(models.SlugRedirect))).scalar()
    assert redirect_count == 0

    # Admin counts/deletes stay accurate after the merge.
    categories = (await client.get("/api/admin/categories", headers=auth_headers)).json()
    assert [(c["id"], c["name"], c["post_count"]) for c in categories] == [(cat_target.id, "Alias Target Cat", 1)]
    tags = (await client.get("/api/admin/tags", headers=auth_headers)).json()
    assert [(t["id"], t["name"], t["post_count"]) for t in tags] == [(tag_target.id, "Alias Target Tag", 1)]

    # Backup exports the merged taxonomy and post links by natural key.
    snapshot = (await client.get("/api/admin/backup", headers=auth_headers)).json()
    assert snapshot["categories"] == [{"name": "Alias Target Cat"}]
    assert snapshot["tags"] == [{"name": "Alias Target Tag"}]
    post_snapshot = next(p for p in snapshot["posts"] if p["slug"] == "alias-merge-post")
    assert post_snapshot["category"] == "Alias Target Cat"
    assert post_snapshot["tags"] == ["Alias Target Tag"]

    # Content health remains available and consistent after the merge.
    health = await client.get("/api/admin/content-health", headers=auth_headers)
    assert health.status_code == 200, health.text
    assert health.json()["summary"]["invalid_redirects"] == 0


async def test_admin_delete_taxonomy_purges_follow_rows(client, auth_headers, db_session):
    category = models.Category(name="Delete Follow Cat")
    tag = models.Tag(name="Delete Follow Tag")
    db_session.add_all([category, tag])
    await db_session.flush()
    db_session.add_all(
        [
            _follow(7, category_id=category.id, notify=True, when=datetime(2026, 1, 1)),
            _follow(7, tag_id=tag.id, notify=True, when=datetime(2026, 1, 1)),
        ]
    )
    await db_session.commit()

    assert (await client.delete(f"/api/admin/categories/{category.id}", headers=auth_headers)).status_code == 204
    assert (await client.delete(f"/api/admin/tags/{tag.id}", headers=auth_headers)).status_code == 204
    db_session.expire_all()
    assert (await db_session.execute(select(models.CategoryFollow))).scalars().all() == []
    assert (await db_session.execute(select(models.TagFollow))).scalars().all() == []
