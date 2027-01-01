"""Full-blog backup & restore contract tests.

Covers:
- GET /api/admin/backup is superuser-only (401 anon/reader, 403 editor) and
  returns the whole blog as an ``x-blog-backup`` v2 snapshot — categories,
  tags, series, posts (category/tags/series links + view/like counters) and
  comment threads with parent ordinals and the reader-attributed marker —
  while NEVER carrying auth data (no reader accounts / users / password
  hashes / push subscriptions).
- POST /api/admin/backup/restore round-trips the snapshot: categories/tags by
  name, series by slug, posts by slug, comments re-attached (post-level) with
  parents re-wired across export order; reader-linked comments degrade to
  anonymous (reader accounts don't round-trip).
- Restoring the same snapshot twice is idempotent (import_key dedupe — no
  duplicate comments; posts upserted, not duplicated).
- Unknown format / too many posts are rejected with 422.
"""

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import joinedload

from app import models
from app.infra import cache as cache_module
from app.infra import shared_cache
from app.schemas import PostCreate
from app.services import translations as translations_service
from app.services.posts import create_post
from tests.support import auth_header as _auth


async def _create_post(db_session, slug, *, category=None, tags=None, series=None, published=True):
    post = await create_post(
        db_session,
        PostCreate(title=f"Title {slug}", slug=slug, content=f"# {slug}", published=published),
    )
    if category is not None:
        post.category = category
    if tags:
        post.tags = tags
    if series is not None:
        post.series = series
        post.series_order = 1
    await db_session.flush()
    return post


async def _seed_blog(db_session):
    cat = models.Category(name="技术")
    tag_a = models.Tag(name="python")
    tag_b = models.Tag(name="nuxt")
    srs = models.Series(title="系列一", slug="series-one", description="d")
    db_session.add_all([cat, tag_a, tag_b, srs])
    await db_session.flush()

    post = await _create_post(db_session, "hello-world", category=cat, tags=[tag_a, tag_b], series=srs)
    post.views = 123
    post.likes = 4
    parent = models.Comment(
        post_id=post.id,
        nickname="Guest",
        email="g@x.com",
        content="top comment",
        quote="quoted excerpt",
        is_approved=True,
        is_author_reply=True,
    )
    db_session.add(parent)
    await db_session.flush()
    db_session.add(
        models.Comment(
            post_id=post.id,
            parent_id=parent.id,
            nickname="Reader",
            email=None,
            content="a reply",
            is_approved=False,
            reader_id=99,  # reader 99 does not exist here — the link must degrade
        )
    )
    await _create_post(db_session, "draft-post", published=False, tags=[tag_b])
    await db_session.flush()
    return post


async def _wipe_content(db_session):
    await db_session.execute(delete(models.Comment))
    await db_session.execute(delete(models.Webmention))
    await db_session.execute(delete(models.WebmentionOutbox))
    await db_session.execute(delete(models.PostManifest))
    await db_session.execute(delete(models.PublicationLedgerEntry))
    # post_tags is the join table with FKs into posts/tags — clear it before
    # deleting either side (SQLite enforces FKs in the test engine).
    await db_session.execute(delete(models.post_tags))
    await db_session.execute(delete(models.Post))
    await db_session.execute(delete(models.Series))
    await db_session.execute(delete(models.Tag))
    await db_session.execute(delete(models.Category))
    await db_session.execute(delete(models.Page))
    await db_session.execute(delete(models.SlugRedirect))
    await db_session.execute(delete(models.SiteSetting))
    await db_session.execute(delete(models.CommentBlockRule))
    await db_session.flush()


class TestBackupAuthz:
    async def test_anonymous_rejected(self, client):
        assert (await client.get("/api/admin/backup")).status_code == 401

    async def test_reader_token_rejected(self, client):
        from app.auth import create_reader_token

        token = create_reader_token({"sub": 1})
        assert (await client.get("/api/admin/backup", headers=_auth(token))).status_code == 401

    async def test_editor_rejected(self, client, editor_headers):
        # Export carries commenter PII and restore is a bulk write — both are
        # superuser-only (editors moderate content but must not dump/overwrite).
        assert (await client.get("/api/admin/backup", headers=editor_headers)).status_code == 403
        assert (
            await client.post(
                "/api/admin/backup/restore",
                json={"format": "x-blog-backup", "version": 2, "posts": []},
                headers=editor_headers,
            )
        ).status_code == 403
        assert (
            await client.post(
                "/api/admin/backup/preview",
                json={"format": "x-blog-backup", "version": 2, "posts": []},
                headers=editor_headers,
            )
        ).status_code == 403

    async def test_restore_anonymous_rejected(self, client):
        for path in ("/api/admin/backup/restore", "/api/admin/backup/preview"):
            assert (
                await client.post(
                    path,
                    json={"format": "x-blog-backup", "version": 2, "posts": []},
                )
            ).status_code == 401


class TestBackupSnapshot:
    async def test_exports_full_blog_without_auth_data(self, client, db_session, auth_headers):
        await _seed_blog(db_session)
        response = await client.get("/api/admin/backup", headers=auth_headers)
        assert response.status_code == 200
        snap = response.json()
        assert snap["format"] == "x-blog-backup"
        assert snap["version"] == 2
        assert snap["pages"] == []
        assert snap["slug_redirects"] == []
        assert snap["site_settings"] == []
        assert snap["comment_block_rules"] == []
        assert snap["webmentions"] == []
        assert snap["webmention_outbox"] == []
        assert [c["name"] for c in snap["categories"]] == ["技术"]
        assert {t["name"] for t in snap["tags"]} == {"python", "nuxt"}
        assert [s["slug"] for s in snap["series"]] == ["series-one"]
        by_slug = {p["slug"]: p for p in snap["posts"]}

        post = by_slug["hello-world"]
        assert post["category"] == "技术"
        assert set(post["tags"]) == {"python", "nuxt"}
        assert post["series"] == "series-one"
        assert post["views"] == 123
        assert post["likes"] == 4
        assert post["published"] is True

        comments = post["comments"]
        assert len(comments) == 2
        top = next(c for c in comments if c["nickname"] == "Guest")
        reply = next(c for c in comments if c["nickname"] == "Reader")
        assert top["parent_ordinal"] is None
        assert top["quote"] == "quoted excerpt"
        assert top["is_author_reply"] is True
        assert reply["parent_ordinal"] == comments.index(top)
        assert top["reader"] is False
        assert reply["reader"] is True
        assert by_slug["draft-post"]["published"] is False

        # Auth data must never leak into the snapshot. (`import_key` is part of
        # the format — the restore idempotency anchor — so it's expected.)
        raw = response.text
        for forbidden in (
            "password",
            "want_new_posts",
            "reader_accounts",
            "token_version",
            "two_factor",
            "reset_token",
            "push_subscription",
            "newsletter",
            "preview_token",
            "uploads",
        ):
            assert forbidden not in raw, f"backup must not contain {forbidden!r} (leaked auth/impl data)"


class TestBackupRestore:
    async def test_round_trip_restores_full_blog(self, client, db_session, auth_headers):
        await _seed_blog(db_session)
        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()

        await _wipe_content(db_session)
        assert (await db_session.execute(select(func.count()).select_from(models.Post))).scalar() == 0

        response = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert response.status_code == 200, response.text
        counts = response.json()
        assert counts["categories"] == 1
        assert counts["tags"] == 2
        assert counts["series"] == 1
        assert counts["posts_created"] == 2
        assert counts["posts_updated"] == 0
        assert counts["comments_created"] == 2
        assert counts["comments_skipped"] == 0

        # Categories/tags/series by natural key.
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.Category).where(models.Category.name == "技术")
            )
        ).scalar() == 1
        assert (await db_session.execute(select(func.count()).select_from(models.Tag))).scalar() == 2
        series = (
            (await db_session.execute(select(models.Series).where(models.Series.slug == "series-one"))).scalars().one()
        )

        # Posts restored with links + counters; comments re-attached + parent
        # re-wired (restore re-creates the reply and its parent link).
        post = (
            (
                await db_session.execute(
                    select(models.Post)
                    .options(joinedload(models.Post.category), joinedload(models.Post.tags))
                    .where(models.Post.slug == "hello-world")
                )
            )
            .unique()
            .scalars()
            .one()
        )
        assert post.views == 123 and post.likes == 4
        from app.schemas import reading_minutes

        assert post.reading_minutes == reading_minutes(post.content)
        assert post.category.name == "技术"
        assert {t.name for t in post.tags} == {"python", "nuxt"}
        assert post.series_id == series.id
        draft = (await db_session.execute(select(models.Post).where(models.Post.slug == "draft-post"))).scalars().one()
        assert draft.published is False

        comments = (
            (await db_session.execute(select(models.Comment).where(models.Comment.post_id == post.id))).scalars().all()
        )
        assert len(comments) == 2
        reply = next(c for c in comments if c.nickname == "Reader")
        guest = next(c for c in comments if c.nickname == "Guest")
        assert guest.quote == "quoted excerpt"
        assert guest.is_author_reply is True
        assert reply.is_author_reply is False
        assert reply.parent_id is not None  # parent link survived the round trip
        assert reply.parent.nickname == "Guest"
        # reader-linked comment degrades to anonymous; import_key preserved.
        assert reply.reader_id is None
        assert reply.import_key == "hello-world#1"

    async def test_restore_into_existing_blog_upserts_and_merges(self, client, db_session, auth_headers):
        """Re-importing into an existing restore: same slugs are UPDATED, and
        comments already imported (their import_key matches) are skipped —
        never duplicated."""
        await _seed_blog(db_session)
        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        await _wipe_content(db_session)
        first = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert first.status_code == 200  # comments now carry import_key

        # Perturb the live post, then restore again: the existing row updates.
        post = (await db_session.execute(select(models.Post).where(models.Post.slug == "hello-world"))).scalars().one()
        post.title = "changed locally"
        post.published = False
        await db_session.commit()
        await db_session.refresh(post)

        response = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert response.status_code == 200
        counts = response.json()
        assert counts["posts_created"] == 0  # both slugs already exist
        assert counts["posts_updated"] == 2
        assert counts["comments_skipped"] == 2  # import_key matches the imported rows

        post = (await db_session.execute(select(models.Post).where(models.Post.slug == "hello-world"))).scalars().one()
        assert post.title == "Title hello-world"  # restored from the snapshot
        assert post.published is True
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.Comment).where(models.Comment.post_id == post.id)
            )
        ).scalar() == 2  # no dupes

    async def test_restore_preserves_comment_import_keys_across_post_rename(self, client, db_session, auth_headers):
        await _seed_blog(db_session)
        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        await _wipe_content(db_session)
        first = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert first.status_code == 200, first.text

        post = (await db_session.execute(select(models.Post).where(models.Post.slug == "hello-world"))).scalars().one()
        renamed = await client.put(
            f"/api/admin/posts/{post.id}",
            headers={**auth_headers, "Content-Type": "application/json"},
            json={"slug": "hello-renamed"},
        )
        assert renamed.status_code == 200, renamed.text

        snap2 = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        renamed_post = next(item for item in snap2["posts"] if item["slug"] == "hello-renamed")
        keys = {c["import_key"] for c in renamed_post["comments"]}
        assert keys == {"hello-world#0", "hello-world#1"}

        again = await client.post("/api/admin/backup/restore", json=snap2, headers=auth_headers)
        assert again.status_code == 200, again.text
        counts = again.json()
        assert counts["comments_created"] == 0
        assert counts["comments_skipped"] == 2
        renamed_row = (
            (await db_session.execute(select(models.Post).where(models.Post.slug == "hello-renamed"))).scalars().one()
        )
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.Comment).where(models.Comment.post_id == renamed_row.id)
            )
        ).scalar() == 2

    async def test_restore_publishing_page_revokes_preview_links(self, client, db_session, auth_headers):
        page = models.Page(
            slug="restore-preview-page",
            title="Restore Preview",
            content="draft body",
            published=False,
        )
        db_session.add(page)
        await db_session.commit()
        await db_session.refresh(page)
        minted = await client.post(f"/api/admin/pages/{page.id}/preview-link", headers=auth_headers)
        assert minted.status_code == 200, minted.text
        token = minted.json()["token"]

        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        page_snap = next(item for item in snap["pages"] if item["slug"] == "restore-preview-page")
        page_snap["published"] = True
        restored = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert restored.status_code == 200, restored.text

        revoked_at = (
            await db_session.execute(
                select(models.PagePreviewLink.revoked_at).where(models.PagePreviewLink.id == minted.json()["id"])
            )
        ).scalar_one()
        assert revoked_at is not None

        unpublished = await client.patch(
            f"/api/admin/pages/{page.id}",
            json={"published": False},
            headers=auth_headers,
        )
        assert unpublished.status_code == 200, unpublished.text
        assert (await client.get(f"/api/preview/pages/{token}")).status_code == 404

    async def test_restore_clears_parent_when_snapshot_makes_comment_top_level(self, client, db_session, auth_headers):
        await _seed_blog(db_session)
        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        await _wipe_content(db_session)
        first = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert first.status_code == 200, first.text
        hello = next(p for p in snap["posts"] if p["slug"] == "hello-world")
        reply = next(c for c in hello["comments"] if c.get("parent_ordinal") is not None)
        reply_key = reply["import_key"]
        reply["parent_ordinal"] = None

        second = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert second.status_code == 200, second.text
        db_session.expunge_all()
        row = (
            await db_session.execute(select(models.Comment).where(models.Comment.import_key == reply_key))
        ).scalar_one()
        assert row.parent_id is None

    async def test_restore_trims_padded_post_taxonomy_refs(self, client, db_session, auth_headers):
        await _seed_blog(db_session)
        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        await _wipe_content(db_session)
        hello = next(p for p in snap["posts"] if p["slug"] == "hello-world")
        hello["category"] = " 技术 "
        hello["tags"] = [" python ", " nuxt "]
        hello["series"] = " series-one "
        restored = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        db_session.expunge_all()
        cat_name = (
            await db_session.execute(
                select(models.Category.name)
                .join(models.Post, models.Post.category_id == models.Category.id)
                .where(models.Post.slug == "hello-world")
            )
        ).scalar_one()
        tag_names = set(
            (
                await db_session.execute(
                    select(models.Tag.name)
                    .join(models.post_tags, models.post_tags.c.tag_id == models.Tag.id)
                    .join(models.Post, models.Post.id == models.post_tags.c.post_id)
                    .where(models.Post.slug == "hello-world")
                )
            ).scalars()
        )
        series_slug = (
            await db_session.execute(
                select(models.Series.slug)
                .join(models.Post, models.Post.series_id == models.Series.id)
                .where(models.Post.slug == "hello-world")
            )
        ).scalar_one()
        assert cat_name == "技术"
        assert tag_names == {"python", "nuxt"}
        assert series_slug == "series-one"

    async def test_restore_rejects_redirect_to_missing_target(self, client, db_session, auth_headers):
        snap = {
            "format": "x-blog-backup",
            "version": 2,
            "posts": [],
            "pages": [],
            "slug_redirects": [
                {
                    "kind": "post",
                    "old_slug": "stale-old",
                    "new_slug": "missing-target",
                    "is_manual": True,
                    "enabled": True,
                }
            ],
        }
        preview = await client.post("/api/admin/backup/preview", json=snap, headers=auth_headers)
        assert preview.status_code == 422, preview.text
        restored = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert restored.status_code == 422, restored.text
        assert (await db_session.execute(select(func.count()).select_from(models.SlugRedirect))).scalar() == 0

    async def test_restore_live_snapshot_does_not_duplicate_ordinary_comments(self, client, db_session, auth_headers):
        await _seed_blog(db_session)
        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()

        preview = await client.post("/api/admin/backup/preview", json=snap, headers=auth_headers)
        assert preview.status_code == 200, preview.text
        preview_body = preview.json()
        assert preview_body["comments_skipped"] == 2
        assert preview_body["comments_created"] == 0

        restored = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        counts = restored.json()
        assert counts["comments_skipped"] == 2
        assert counts["comments_created"] == 0
        total = (
            await db_session.execute(
                select(func.count())
                .select_from(models.Comment)
                .join(models.Post, models.Post.id == models.Comment.post_id)
                .where(models.Post.slug == "hello-world")
            )
        ).scalar()
        assert total == 2
        keys = set(
            (
                await db_session.execute(
                    select(models.Comment.import_key)
                    .join(models.Post, models.Post.id == models.Comment.post_id)
                    .where(models.Post.slug == "hello-world")
                )
            ).scalars()
        )
        assert keys == {"hello-world#0", "hello-world#1"}

    async def test_restore_accepts_disabled_redirect_removing_existing_cycle(self, client, db_session, auth_headers):
        db_session.add(models.Page(slug="live-b", title="Live B", content="x", published=True))
        db_session.add_all(
            [
                models.SlugRedirect(kind="page", old_slug="old-a", new_slug="live-b", is_manual=True, enabled=True),
                models.SlugRedirect(kind="page", old_slug="live-b", new_slug="old-a", is_manual=True, enabled=True),
            ]
        )
        await db_session.commit()
        snap = {
            "format": "x-blog-backup",
            "version": 2,
            "posts": [],
            "pages": [],
            "slug_redirects": [
                {
                    "kind": "page",
                    "old_slug": "old-a",
                    "new_slug": "live-b",
                    "is_manual": True,
                    "enabled": False,
                }
            ],
        }
        preview = await client.post("/api/admin/backup/preview", json=snap, headers=auth_headers)
        assert preview.status_code == 200, preview.text

    async def test_restore_same_snapshot_twice_is_idempotent(self, client, db_session, auth_headers):
        await _seed_blog(db_session)
        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        await _wipe_content(db_session)

        first = (await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)).json()
        assert first["comments_created"] == 2
        second = (await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)).json()
        assert second["posts_created"] == 0
        assert second["comments_created"] == 0
        assert second["comments_skipped"] == 2
        assert (await db_session.execute(select(func.count()).select_from(models.Post))).scalar() == 2
        assert (await db_session.execute(select(func.count()).select_from(models.Comment))).scalar() == 2

    async def test_restore_reconciles_daily_views_against_restored_counter(self, client, db_session, auth_headers):
        """Restoring rewinds the published counter to the snapshot but a backup
        carries no per-day breakdown — the pre-restore post_views_daily rows must
        be dropped so the admin trend chart agrees with the restored counter
        instead of permanently disagreeing."""
        from app.repositories._base import utc_now_naive

        await _seed_blog(db_session)
        # Live instance has accumulated daily view rows, and the snapshot was
        # taken EARLIER (its counter, 123, is below the live accumulated total).
        post = (await db_session.execute(select(models.Post).where(models.Post.slug == "hello-world"))).scalars().one()
        db_session.add(models.PostViewsDaily(post_id=post.id, day=utc_now_naive().date(), views=500))
        db_session.add(
            models.PostViewsDaily(post_id=post.id, day=utc_now_naive().date() - timedelta(days=1), views=400)
        )
        await db_session.commit()

        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        response = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert response.status_code == 200, response.text

        restored = (
            (await db_session.execute(select(models.Post).where(models.Post.slug == "hello-world"))).scalars().one()
        )
        assert restored.views == 123  # restored counter survives
        # The trend chart must not keep summing the 400/500 pre-restore rows.
        assert (
            await db_session.execute(
                select(func.count())
                .select_from(models.PostViewsDaily)
                .where(models.PostViewsDaily.post_id == restored.id)
            )
        ).scalar() == 0

    async def test_restore_invalidates_public_caches(self, client, db_session, auth_headers):
        """Restoring must invalidate the public categories/posts caches:
        an imported category + published post become visible immediately, not
        after the 30-min categories / 5-min posts-list TTL."""
        # Warm the public list caches with the (empty) blog, so stale data would
        # otherwise be served for the whole TTL.
        assert (await client.get("/api/categories")).json() == []
        assert (await client.get("/api/posts?limit=10")).json()["items"] == []

        snap = {
            "format": "x-blog-backup",
            "version": 2,
            "categories": [{"name": "Restored Cat"}],
            "tags": [],
            "series": [],
            "posts": [
                {
                    "slug": "restored-post",
                    "title": "Restored Post",
                    "content": "imported",
                    "published": True,
                    # Wire the post to the restored category so the category's
                    # post_count reflects it (restore assigns by name).
                    "category": "Restored Cat",
                }
            ],
        }
        response = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert response.status_code == 200, response.text
        counts = response.json()
        assert counts["categories"] == 1
        assert counts["posts_created"] == 1

        cats = (await client.get("/api/categories")).json()
        assert [c["name"] for c in cats] == ["Restored Cat"]
        assert cats[0]["post_count"] == 1
        posts = (await client.get("/api/posts?limit=10")).json()
        assert posts["items"][0]["slug"] == "restored-post"

    @pytest.mark.parametrize(
        ("post_ref", "expected_error"),
        [
            ({"category": "Ghost Category"}, "unknown category"),
            ({"tags": ["Ghost Tag"]}, "unknown tag"),
            ({"series": "ghost-series"}, "unknown series"),
        ],
    )
    async def test_restore_rejects_post_referencing_missing_taxonomy(
        self, client, auth_headers, post_ref, expected_error
    ):
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            "categories": [],
            "tags": [],
            "series": [],
            "posts": [
                {
                    "slug": "orphan-taxonomy-post",
                    "title": "Orphan Taxonomy",
                    "content": "body",
                    "published": False,
                    **post_ref,
                }
            ],
        }
        for path in ("/api/admin/backup/preview", "/api/admin/backup/restore"):
            response = await client.post(path, json=payload, headers=auth_headers)
            assert response.status_code == 422, response.text
            assert expected_error in response.text

    async def test_restore_rejects_unknown_format(self, client, auth_headers):
        response = await client.post(
            "/api/admin/backup/restore",
            json={"format": "nope", "version": 2, "posts": []},
            headers=auth_headers,
        )
        assert response.status_code == 422

    async def test_restore_rejects_too_many_posts(self, client, auth_headers):
        response = await client.post(
            "/api/admin/backup/restore",
            json={"format": "x-blog-backup", "version": 2, "posts": [{"slug": f"p{i}"} for i in range(21_000)]},
            headers=auth_headers,
        )
        assert response.status_code == 422


async def test_restore_rejects_unbounded_comment_arrays(client, auth_headers, monkeypatch):
    """a post's ``comments`` array must be bounded — one crafted post
    used to be able to smuggle an arbitrary number of comment rows into a single
    import. Cap at MAX_RESTORE_COMMENTS (422 before any write)."""
    from app.routers import backup as backup_router

    monkeypatch.setattr(backup_router, "MAX_RESTORE_COMMENTS", 2)
    payload = {
        "format": "x-blog-backup",
        "version": 2,
        "posts": [
            {
                "title": "Crafted",
                "slug": "crafted",
                "pub_status": "published",
                "comments": [
                    {"nickname": "a", "content": "x"},
                    {"nickname": "b", "content": "y"},
                    {"nickname": "c", "content": "z"},
                ],
            }
        ],
    }
    response = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
    assert response.status_code == 422
    # FastAPI's HTTPException is mapped to the app's error envelope.
    assert "Too many comments" in response.json()["error"]["message"]


class TestBackupV2:
    async def test_v2_export_includes_pages_redirects_settings_and_exclusions(self, client, db_session, auth_headers):
        await _seed_blog(db_session)
        db_session.add_all(
            [
                models.Page(
                    slug="privacy",
                    title="Privacy",
                    content="# Privacy",
                    published=True,
                    created_at=datetime(2026, 1, 2, 3, 4, 5),
                    updated_at=datetime(2026, 2, 3, 4, 5, 6),
                ),
                models.Page(slug="terms", title="Terms", content="Terms body", published=False),
                models.SlugRedirect(
                    kind="page",
                    old_slug="privacy-old",
                    new_slug="privacy",
                    created_at=datetime(2026, 1, 3, 0, 0, 0),
                ),
                models.SlugRedirect(
                    kind="post",
                    old_slug="old-post",
                    new_slug="hello-world",
                    created_at=datetime(2026, 1, 4, 0, 0, 0),
                ),
                models.SiteSetting(key="auto_approve_reader_comments", value="true"),
            ]
        )
        await db_session.flush()

        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        assert set(snap) == {
            "format",
            "version",
            "exported_at",
            "categories",
            "tags",
            "series",
            "pages",
            "slug_redirects",
            "site_settings",
            "media_metadata",
            "comment_block_rules",
            "post_templates",
            "webmentions",
            "webmention_outbox",
            "post_manifests",
            "publication_ledger",
            "posts",
        }
        assert snap["version"] == 2
        assert [p["slug"] for p in snap["pages"]] == ["privacy", "terms"]
        privacy = snap["pages"][0]
        assert privacy == {
            "slug": "privacy",
            "title": "Privacy",
            "language": "zh",
            "translation_group_key": None,
            "content": "# Privacy",
            "published": True,
            "created_at": "2026-01-02T03:04:05",
            "updated_at": "2026-02-03T04:05:06",
        }
        assert [(r["kind"], r["old_slug"], r["new_slug"]) for r in snap["slug_redirects"]] == [
            ("page", "privacy-old", "privacy"),
            ("post", "old-post", "hello-world"),
        ]
        assert snap["site_settings"] == [{"key": "auto_approve_reader_comments", "value": "true"}]
        assert snap["comment_block_rules"] == []
        # Deterministic ordering: a second export has no drift apart from time.
        second = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        first_stable = {**snap, "exported_at": None}
        second_stable = {**second, "exported_at": None}
        assert first_stable == second_stable

    async def test_v2_round_trip_and_idempotent_reimport(self, client, db_session, auth_headers):
        await _seed_blog(db_session)
        group_key = translations_service.new_translation_group_key()
        zh = await _create_post(db_session, "v2-zh")
        en = await _create_post(db_session, "v2-en")
        post_updated = datetime(2026, 3, 5, 6, 7, 8)
        zh.comments_enabled = False
        zh.updated_at = post_updated
        zh.language = "zh"
        en.language = "en"
        zh.translation_group_key = group_key
        en.translation_group_key = group_key
        page_created = datetime(2026, 3, 1, 1, 2, 3)
        page_updated = datetime(2026, 3, 2, 4, 5, 6)
        db_session.add_all(
            [
                models.Page(
                    slug="privacy",
                    title="Privacy",
                    content="# Privacy",
                    published=True,
                    created_at=page_created,
                    updated_at=page_updated,
                ),
                models.Page(slug="terms", title="Terms", content="Terms body", published=False),
                models.SlugRedirect(kind="page", old_slug="privacy-old", new_slug="privacy"),
                models.SlugRedirect(kind="post", old_slug="old-hello", new_slug="hello-world"),
                models.SiteSetting(key="auto_approve_reader_comments", value="true"),
            ]
        )
        await db_session.flush()

        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        await _wipe_content(db_session)
        # Warm the sitemap feed cache with the now-empty page set so restore
        # must invalidate feeds (not serve the cached empty sitemap).
        assert "/pages/privacy" not in (await client.get("/sitemap.xml")).text

        restored = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        counts = restored.json()
        assert counts["pages_created"] == 2
        assert counts["pages_updated"] == 0
        assert counts["redirects_created"] == 2
        assert counts["redirects_updated"] == 0
        assert counts["settings_restored"] == 1
        assert counts["posts_created"] == 4

        page = (await client.get("/api/pages/privacy")).json()
        assert page["title"] == "Privacy"
        assert page["content"] == "# Privacy"
        assert (await client.get("/api/pages/terms")).status_code == 404
        redirect = await client.get("/api/pages/privacy-old")
        assert redirect.status_code == 404
        assert redirect.headers.get("x-redirect-to") == "/pages/privacy"
        assert "/pages/privacy" in (await client.get("/sitemap.xml")).text

        setting = await client.get("/api/admin/settings/auto_approve_reader_comments", headers=auth_headers)
        assert setting.json() == {"key": "auto_approve_reader_comments", "value": "true"}

        zh_public = (await client.get("/api/posts/v2-zh")).json()
        en_public = (await client.get("/api/posts/v2-en")).json()
        assert zh_public["language"] == "zh"
        assert zh_public["translations"][0]["slug"] == "v2-en"
        assert en_public["translations"][0]["slug"] == "v2-zh"
        restored_page = (
            (await db_session.execute(select(models.Page).where(models.Page.slug == "privacy"))).scalars().one()
        )
        assert restored_page.created_at == page_created
        assert restored_page.updated_at == page_updated
        zh_row = (await db_session.execute(select(models.Post).where(models.Post.slug == "v2-zh"))).scalars().one()
        assert zh_row.translation_group_key == group_key
        assert zh_row.comments_enabled is False
        assert zh_row.updated_at == post_updated

        # Re-importing the exact snapshot is idempotent: no duplicate pages,
        # redirects, settings, posts, or comments.
        again = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert again.status_code == 200, again.text
        counts2 = again.json()
        assert counts2["pages_created"] == 0
        assert counts2["pages_updated"] == 2
        assert counts2["redirects_created"] == 0
        assert counts2["redirects_updated"] == 2
        assert counts2["settings_restored"] == 1
        assert counts2["posts_created"] == 0
        assert counts2["posts_updated"] == 4
        assert counts2["comments_created"] == 0
        assert counts2["comments_skipped"] == 2
        assert (await db_session.execute(select(func.count()).select_from(models.Page))).scalar() == 2
        assert (await db_session.execute(select(func.count()).select_from(models.SlugRedirect))).scalar() == 2
        assert (await db_session.execute(select(func.count()).select_from(models.SiteSetting))).scalar() == 1

    @pytest.mark.parametrize(
        "patch",
        [
            {"version": 3},
            {
                "pages": [
                    {"slug": "valid-page", "title": "Valid", "content": "body", "published": True},
                    {"slug": "valid-page", "title": "Duplicate", "content": "body", "published": True},
                ]
            },
            {"pages": [{"slug": "Bad Slug", "title": "Bad", "content": "body", "published": True}]},
            {"pages": [{"slug": "blank-title", "title": "   ", "content": "body", "published": True}]},
            {"pages": [{"slug": "incomplete-page", "title": "Only title"}]},
            {
                "pages": [
                    {
                        "slug": "nul-page",
                        "title": "NUL",
                        "content": "a\u0000b",
                        "published": True,
                    }
                ]
            },
            {
                "pages": [
                    {
                        "slug": "bad-timestamp",
                        "title": "Bad TS",
                        "content": "body",
                        "published": True,
                        "created_at": "not-a-date",
                    }
                ]
            },
            {
                "slug_redirects": [
                    {"kind": "page", "old_slug": "old", "new_slug": "new"},
                    {"kind": "page", "old_slug": "old", "new_slug": "other"},
                ]
            },
            {"slug_redirects": [{"kind": "page", "old_slug": "same", "new_slug": "same"}]},
            {
                "slug_redirects": [
                    {"kind": "page", "old_slug": "a", "new_slug": "b"},
                    {"kind": "page", "old_slug": "b", "new_slug": "a"},
                ]
            },
            {"slug_redirects": [{"kind": "tag", "old_slug": "old", "new_slug": "new"}]},
            {"slug_redirects": [{"kind": "page", "old_slug": "Bad Slug", "new_slug": "new"}]},
            {"slug_redirects": [{"kind": "page", "old_slug": "old", "new_slug": "../admin"}]},
            {"slug_redirects": [{"kind": "page", "old_slug": "old", "new_slug": "line\nbreak"}]},
            {
                "slug_redirects": [
                    {"kind": "page", "old_slug": "a", "new_slug": "b"},
                    {"kind": "page", "old_slug": "b", "new_slug": "c"},
                ]
            },
            {"slug_redirects": [{"kind": "page", "old_slug": "valid-page", "new_slug": "terms"}]},
            {"site_settings": [{"key": "unknown_setting", "value": "true"}]},
            {"site_settings": [{"key": "auto_approve_reader_comments", "value": "banana"}]},
            {
                "site_settings": [
                    {"key": "auto_approve_reader_comments", "value": "true"},
                    {"key": "auto_approve_reader_comments", "value": "false"},
                ]
            },
            {"comment_block_rules": [{"kind": "keyword", "value": "   "}]},
            {"comment_block_rules": [{"kind": "domain", "value": "http://spam.example.com"}]},
            {
                "comment_block_rules": [
                    {"kind": "keyword", "value": "Spam"},
                    {"kind": "keyword", "value": "spam"},
                ]
            },
        ],
    )
    async def test_v2_restore_validation_fails_before_partial_writes(self, client, db_session, auth_headers, patch):
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            "pages": [{"slug": "valid-page", "title": "Valid", "content": "body", "published": True}],
            "slug_redirects": [
                {"kind": "page", "old_slug": "old-page", "new_slug": "valid-page", "is_manual": True, "enabled": True}
            ],
            "site_settings": [{"key": "auto_approve_reader_comments", "value": "true"}],
            "posts": [],
        }
        payload.update(patch)
        response = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
        assert response.status_code == 422, response.text
        assert (await db_session.execute(select(func.count()).select_from(models.Page))).scalar() == 0
        assert (await db_session.execute(select(func.count()).select_from(models.SlugRedirect))).scalar() == 0
        assert (await db_session.execute(select(func.count()).select_from(models.SiteSetting))).scalar() == 0
        assert (await db_session.execute(select(func.count()).select_from(models.CommentBlockRule))).scalar() == 0

    @pytest.mark.parametrize(
        ("kind", "limit_attr", "entries"),
        [
            (
                "pages",
                "MAX_RESTORE_PAGES",
                [
                    {"slug": "page-one", "title": "One", "content": "a"},
                    {"slug": "page-two", "title": "Two", "content": "b"},
                ],
            ),
            (
                "slug_redirects",
                "MAX_RESTORE_REDIRECTS",
                [
                    {"kind": "page", "old_slug": "old-one", "new_slug": "new-one"},
                    {"kind": "page", "old_slug": "old-two", "new_slug": "new-two"},
                ],
            ),
            (
                "site_settings",
                "MAX_RESTORE_SETTINGS",
                [
                    {"key": "auto_approve_reader_comments", "value": "true"},
                    {"key": "auto_approve_reader_comments", "value": "false"},
                ],
            ),
            (
                "comment_block_rules",
                "MAX_RESTORE_BLOCK_RULES",
                [
                    {"kind": "keyword", "value": "one"},
                    {"kind": "keyword", "value": "two"},
                ],
            ),
            (
                "webmentions",
                "MAX_RESTORE_WEBMENTIONS",
                [{"post": "one"}, {"post": "two"}],
            ),
            (
                "webmention_outbox",
                "MAX_RESTORE_WEBMENTION_OUTBOX",
                [{"post": "one"}, {"post": "two"}],
            ),
        ],
    )
    async def test_v2_restore_enforces_collection_caps(
        self, client, auth_headers, monkeypatch, kind, limit_attr, entries
    ):
        from app.routers import backup as backup_router

        monkeypatch.setattr(backup_router, limit_attr, 1)
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            kind: entries,
        }
        response = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
        assert response.status_code == 422, response.text
        assert "Too many" in response.json()["error"]["message"]

    async def test_v2_restore_rejects_existing_stale_redirect_colliding_with_restored_page(
        self, client, db_session, auth_headers
    ):
        db_session.add(models.SlugRedirect(kind="page", old_slug="privacy", new_slug="terms"))
        await db_session.flush()
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            "pages": [
                {
                    "slug": "privacy",
                    "title": "Privacy",
                    "content": "body",
                    "published": True,
                }
            ],
        }
        response = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
        assert response.status_code == 422, response.text
        assert "conflicts with a restored page slug" in response.json()["error"]["message"]
        assert (await db_session.execute(select(func.count()).select_from(models.Page))).scalar() == 0
        redirects = list((await db_session.execute(select(models.SlugRedirect))).scalars())
        assert [(row.kind, row.old_slug, row.new_slug) for row in redirects] == [("page", "privacy", "terms")]

    async def test_v1_snapshot_is_rejected(self, client, auth_headers):
        response = await client.post(
            "/api/admin/backup/restore",
            json={"format": "x-blog-backup", "version": 1, "posts": []},
            headers=auth_headers,
        )
        assert response.status_code == 422
        assert "v2" in response.json()["error"]["message"]

    async def test_v2_round_trips_page_language_and_translation_group(self, client, db_session, auth_headers):
        zh = await client.post(
            "/api/admin/pages",
            json={
                "slug": "page-pair-zh",
                "title": "Page Pair",
                "content": "zh body",
                "language": "zh",
                "published": True,
            },
            headers=auth_headers,
        )
        en = await client.post(
            "/api/admin/pages",
            json={
                "slug": "page-pair-en",
                "title": "Page Pair EN",
                "content": "en body",
                "language": "en",
                "published": True,
            },
            headers=auth_headers,
        )
        assert zh.status_code == en.status_code == 201, (zh.text, en.text)
        linked = await client.post(
            f"/api/admin/pages/{zh.json()['id']}/translations",
            json={"target_page_id": en.json()["id"]},
            headers=auth_headers,
        )
        assert linked.status_code == 200, linked.text
        group_key = linked.json()["translation_group_key"]

        snap = (await client.get("/api/admin/backup", headers=auth_headers)).json()
        by_slug = {page["slug"]: page for page in snap["pages"]}
        assert by_slug["page-pair-zh"]["language"] == "zh"
        assert by_slug["page-pair-en"]["language"] == "en"
        assert by_slug["page-pair-zh"]["translation_group_key"] == group_key
        assert by_slug["page-pair-en"]["translation_group_key"] == group_key

        await _wipe_content(db_session)
        restored = await client.post("/api/admin/backup/restore", json=snap, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        assert restored.json()["pages_created"] == 2

        public_zh = (await client.get("/api/pages/page-pair-zh")).json()
        public_en = (await client.get("/api/pages/page-pair-en")).json()
        assert public_zh["language"] == "zh"
        assert public_en["language"] == "en"
        assert public_zh["translations"] == [
            {"language": "en", "slug": "page-pair-en", "title": "Page Pair EN", "ai_assisted": False}
        ]
        assert public_en["translations"] == [
            {"language": "zh", "slug": "page-pair-zh", "title": "Page Pair", "ai_assisted": False}
        ]
        db_session.expire_all()
        rows = {row.slug: row for row in (await db_session.execute(select(models.Page))).scalars().all()}
        assert rows["page-pair-zh"].language == "zh"
        assert rows["page-pair-en"].language == "en"
        assert rows["page-pair-zh"].translation_group_key == group_key
        assert rows["page-pair-en"].translation_group_key == group_key

    async def test_v2_restore_rejects_page_translation_conflicts_atomically(self, client, db_session, auth_headers):
        group_key = translations_service.new_translation_group_key()
        db_session.add_all(
            [
                models.Page(
                    slug="conflict-page-zh",
                    title="Conflict ZH",
                    language="zh",
                    translation_group_key=group_key,
                    content="zh",
                    published=True,
                ),
                models.Page(
                    slug="conflict-page-en",
                    title="Conflict EN",
                    language="en",
                    translation_group_key=group_key,
                    content="en",
                    published=True,
                ),
            ]
        )
        await db_session.flush()

        conflict = await client.post(
            "/api/admin/backup/restore",
            json={
                "format": "x-blog-backup",
                "version": 2,
                "pages": [
                    {
                        "slug": "conflict-page-en",
                        "title": "Should Not Persist",
                        "language": "zh",
                        "translation_group_key": group_key,
                        "content": "changed",
                        "published": True,
                    }
                ],
            },
            headers=auth_headers,
        )
        assert conflict.status_code == 422, conflict.text
        db_session.expire_all()
        en_row = (
            (await db_session.execute(select(models.Page).where(models.Page.slug == "conflict-page-en")))
            .scalars()
            .one()
        )
        assert en_row.title == "Conflict EN"
        assert en_row.language == "en"

        # Invalid group key fails validation before earlier valid entries write.
        invalid = await client.post(
            "/api/admin/backup/restore",
            json={
                "format": "x-blog-backup",
                "version": 2,
                "pages": [
                    {
                        "slug": "would-have-been-created",
                        "title": "Valid",
                        "content": "body",
                        "published": True,
                    },
                    {
                        "slug": "bad-group-page",
                        "title": "Bad",
                        "language": "en",
                        "translation_group_key": "not-a-key",
                        "content": "body",
                        "published": True,
                    },
                ],
            },
            headers=auth_headers,
        )
        assert invalid.status_code == 422
        assert (
            await db_session.execute(
                select(func.count()).select_from(models.Page).where(models.Page.slug == "would-have-been-created")
            )
        ).scalar() == 0

    async def test_v2_restore_cleans_orphan_page_group_keys(self, client, db_session, auth_headers):
        group_key = translations_service.new_translation_group_key()
        db_session.add_all(
            [
                models.Page(
                    slug="orphan-restore-zh",
                    title="Orphan ZH",
                    language="zh",
                    translation_group_key=group_key,
                    content="zh",
                    published=True,
                ),
                models.Page(
                    slug="orphan-restore-en",
                    title="Orphan EN",
                    language="en",
                    translation_group_key=group_key,
                    content="en",
                    published=True,
                ),
            ]
        )
        await db_session.flush()

        response = await client.post(
            "/api/admin/backup/restore",
            json={
                "format": "x-blog-backup",
                "version": 2,
                "pages": [
                    {
                        "slug": "orphan-restore-zh",
                        "title": "Orphan ZH",
                        "language": "zh",
                        "translation_group_key": None,
                        "content": "zh",
                        "published": True,
                    }
                ],
            },
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        db_session.expire_all()
        rows = {row.slug: row for row in (await db_session.execute(select(models.Page))).scalars().all()}
        assert rows["orphan-restore-zh"].translation_group_key is None
        assert rows["orphan-restore-en"].translation_group_key is None

        new_key = translations_service.new_translation_group_key()
        singleton = await client.post(
            "/api/admin/backup/restore",
            json={
                "format": "x-blog-backup",
                "version": 2,
                "pages": [
                    {
                        "slug": "singleton-restore-page",
                        "title": "Singleton",
                        "language": "en",
                        "translation_group_key": new_key,
                        "content": "body",
                        "published": True,
                    }
                ],
            },
            headers=auth_headers,
        )
        assert singleton.status_code == 200, singleton.text
        db_session.expire_all()
        singleton_row = (
            (await db_session.execute(select(models.Page).where(models.Page.slug == "singleton-restore-page")))
            .scalars()
            .one()
        )
        assert singleton_row.language == "en"
        assert singleton_row.translation_group_key is None

    async def test_v2_restore_preserves_unrelated_singleton_translation_group(self, client, db_session, auth_headers):
        group_key = translations_service.new_translation_group_key()
        post = await _create_post(db_session, "waiting-for-translation")
        post.translation_group_key = group_key
        await db_session.commit()

        response = await client.post(
            "/api/admin/backup/restore",
            json={
                "format": "x-blog-backup",
                "version": 2,
                "pages": [
                    {
                        "slug": "singleton-restore-page",
                        "title": "Page",
                        "content": "body",
                        "published": True,
                    }
                ],
            },
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text
        db_session.expire_all()
        restored = (
            (await db_session.execute(select(models.Post).where(models.Post.slug == "waiting-for-translation")))
            .scalars()
            .one()
        )
        assert restored.translation_group_key == group_key

    async def test_backup_roundtrip_after_slug_reuse_succeeds(self, client, auth_headers):
        content_type = {**auth_headers, "Content-Type": "application/json"}
        first = await client.post(
            "/api/admin/posts",
            json={"title": "First", "slug": "reuse-old", "content": "x", "published": True},
            headers=content_type,
        )
        assert first.status_code == 201, first.text
        post_id = first.json()["id"]
        renamed = await client.put(
            f"/api/admin/posts/{post_id}",
            json={"slug": "reuse-new"},
            headers=content_type,
        )
        assert renamed.status_code == 200, renamed.text
        second = await client.post(
            "/api/admin/posts",
            json={"title": "Second", "slug": "reuse-old", "content": "y", "published": True},
            headers=content_type,
        )
        assert second.status_code == 201, second.text

        snapshot_response = await client.get("/api/admin/backup", headers=auth_headers)
        assert snapshot_response.status_code == 200
        snapshot = snapshot_response.json()
        assert snapshot["slug_redirects"] == []
        restored = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
        assert restored.status_code == 200, restored.text

    @pytest.mark.parametrize(
        "patch",
        [
            {"posts": [{"slug": "comments-not-list", "title": "X", "comments": 1}]},
            {"posts": [{"slug": 123, "title": "X"}]},
            {"posts": [{"slug": "bad-title", "title": 123}]},
            {"posts": [{"slug": "bad-nul", "title": "X", "content": "a\u0000b"}]},
            {"posts": [{"slug": "long-title", "title": "x" * 201}]},
            {"posts": [{"slug": "bad-bool", "title": "X", "published": "false"}]},
            {"categories": [{"name": 123}]},
            {"tags": [{"name": 123}]},
            {"series": [{"slug": "no-title"}]},
            {
                "posts": [
                    {
                        "slug": "bad-parent",
                        "title": "X",
                        "published": True,
                        "comments": [{"nickname": "a", "content": "x", "parent_ordinal": []}],
                    }
                ]
            },
            {
                "posts": [
                    {
                        "slug": "self-parent",
                        "title": "X",
                        "published": True,
                        "comments": [{"nickname": "a", "content": "x", "parent_ordinal": 0}],
                    }
                ]
            },
            {
                "posts": [
                    {
                        "slug": "cycle-parent",
                        "title": "X",
                        "published": True,
                        "comments": [
                            {"nickname": "a", "content": "x", "parent_ordinal": 1},
                            {"nickname": "b", "content": "y", "parent_ordinal": 0},
                        ],
                    }
                ]
            },
            {
                "posts": [
                    {
                        "slug": "bad-nickname",
                        "title": "X",
                        "published": True,
                        "comments": [{"nickname": 42, "content": "x"}],
                    }
                ]
            },
            {
                "posts": [
                    {
                        "slug": "long-import-key",
                        "title": "X",
                        "published": True,
                        "comments": [{"nickname": "a", "content": "x", "import_key": "k" * 101}],
                    }
                ]
            },
        ],
    )
    async def test_restore_rejects_malformed_content_entries(self, client, db_session, auth_headers, patch):
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            "pages": [
                {
                    "slug": "should-not-write",
                    "title": "No write",
                    "content": "body",
                    "published": True,
                }
            ],
            **patch,
        }
        response = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
        assert response.status_code == 422, response.text
        assert (await db_session.execute(select(func.count()).select_from(models.Page))).scalar() == 0
        assert (await db_session.execute(select(func.count()).select_from(models.Post))).scalar() == 0


async def _db_fingerprint(db_session) -> dict[str, list[tuple]]:
    fingerprint: dict[str, list[tuple]] = {}
    for model in (
        models.Category,
        models.Tag,
        models.Series,
        models.Page,
        models.SlugRedirect,
        models.SiteSetting,
        models.Post,
        models.Comment,
        models.PostPreviewLink,
        models.ReaderNotification,
    ):
        table = model.__table__
        order = list(table.primary_key.columns)
        rows = (await db_session.execute(select(model).order_by(*order))).scalars().all()
        fingerprint[table.name] = [tuple(getattr(row, column.name) for column in table.columns) for row in rows]
    return fingerprint


class TestBackupPreview:
    async def test_preview_counts_match_restore_and_warn_about_preserved_content(
        self, client, db_session, auth_headers
    ):
        post = await _seed_blog(db_session)
        group_key = translations_service.new_translation_group_key()
        db_session.add_all(
            [
                models.Comment(
                    post_id=post.id,
                    nickname="Kept",
                    content="already imported",
                    import_key="hello-world#keep",
                    is_approved=True,
                ),
                models.Page(slug="existing-page", title="Old page", content="old", published=True),
                models.SlugRedirect(kind="page", old_slug="old-existing", new_slug="existing-page"),
                models.SiteSetting(key="auto_approve_reader_comments", value="false"),
                models.Page(
                    slug="paired-zh",
                    title="ZH",
                    language="zh",
                    translation_group_key=group_key,
                    content="zh",
                    published=True,
                ),
            ]
        )
        await db_session.flush()
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            "categories": [{"name": "技术"}, {"name": "Preview Cat"}],
            "tags": [{"name": "python"}, {"name": "preview-tag"}],
            "series": [
                {"slug": "series-one", "title": "Series Updated", "description": "d"},
                {"slug": "preview-series", "title": "Preview Series", "description": None},
            ],
            "pages": [
                {
                    "slug": "existing-page",
                    "title": "Updated page",
                    "content": "new",
                    "published": True,
                },
                {"slug": "new-page", "title": "New page", "content": "body", "published": False},
            ],
            "slug_redirects": [
                {
                    "kind": "page",
                    "old_slug": "old-existing",
                    "new_slug": "new-page",
                    "is_manual": True,
                    "enabled": True,
                },
                {"kind": "page", "old_slug": "old-new", "new_slug": "new-page", "is_manual": True, "enabled": True},
            ],
            "site_settings": [{"key": "auto_approve_reader_comments", "value": "true"}],
            "posts": [
                {
                    "slug": "hello-world",
                    "title": "Updated hello",
                    "content": "updated",
                    "published": True,
                    "comments": [
                        {"import_key": "hello-world#keep", "nickname": "Kept", "content": "dup"},
                        {"nickname": "Fresh", "content": "new comment"},
                    ],
                },
                {
                    "slug": "preview-new-post",
                    "title": "Preview post",
                    "content": "body",
                    "published": True,
                    "comments": [{"import_key": "preview-new-post#0", "nickname": "A", "content": "hi"}],
                },
            ],
        }
        preview = await client.post("/api/admin/backup/preview", json=payload, headers=auth_headers)
        assert preview.status_code == 200, preview.text
        preview_body = preview.json()
        assert preview_body["warnings"] == ["Existing content that is not present in the snapshot is preserved."]
        expected = {
            "categories": 1,
            "tags": 1,
            "series": 1,
            "pages_created": 1,
            "pages_updated": 1,
            "redirects_created": 1,
            "redirects_updated": 1,
            "settings_restored": 1,
            "media_metadata_restored": 0,
            "block_rules_restored": 0,
            "templates_created": 0,
            "templates_updated": 0,
            "posts_created": 1,
            "posts_updated": 1,
            "comments_created": 2,
            "comments_skipped": 1,
            "webmentions_restored": 0,
            "webmention_outbox_restored": 0,
            "manifests_restored": 0,
            "ledger_entries_restored": 0,
        }
        assert {key: preview_body[key] for key in expected} == expected

        restored = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        assert restored.json() == expected

        # A second preview reflects the now-applied snapshot exactly like a
        # second restore's counts.
        preview_again = await client.post("/api/admin/backup/preview", json=payload, headers=auth_headers)
        assert preview_again.status_code == 200, preview_again.text
        restored_again = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
        assert restored_again.status_code == 200, restored_again.text
        again = preview_again.json()
        assert {key: again[key] for key in expected} == restored_again.json()
        assert again["posts_created"] == 0 and again["posts_updated"] == 2
        assert again["pages_created"] == 0 and again["pages_updated"] == 2
        assert again["redirects_created"] == 0 and again["redirects_updated"] == 2
        # The comment without an import_key is always created again; the two
        # keyed comments dedupe.
        assert again["comments_created"] == 1 and again["comments_skipped"] == 2

    async def test_preview_matches_restore_and_preserves_omitted_entities(self, client, db_session, auth_headers):
        await _seed_blog(db_session)
        db_session.add_all(
            [
                models.Page(slug="kept-page", title="Kept", content="body", published=True),
                models.SlugRedirect(kind="page", old_slug="kept-old", new_slug="kept-page"),
                models.SiteSetting(key="auto_approve_reader_comments", value="true"),
            ]
        )
        await db_session.flush()
        snapshot = {
            "format": "x-blog-backup",
            "version": 2,
            "categories": [{"name": "V2 Cat"}],
            "posts": [
                {
                    "slug": "v2-post",
                    "title": "V2 Post",
                    "content": "body",
                    "published": True,
                    "comments": [{"import_key": "v2-post#0", "nickname": "A", "content": "x"}],
                }
            ],
        }
        preview = await client.post("/api/admin/backup/preview", json=snapshot, headers=auth_headers)
        assert preview.status_code == 200, preview.text
        restored = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        body = preview.json()
        assert {k: v for k, v in body.items() if k != "warnings"} == restored.json()
        assert body["categories"] == 1
        assert body["posts_created"] == 1
        assert body["comments_created"] == 1
        assert body["pages_created"] == body["pages_updated"] == 0
        assert body["redirects_created"] == body["redirects_updated"] == 0
        assert body["settings_restored"] == 0
        assert (await db_session.execute(select(func.count()).select_from(models.Page))).scalar() == 1
        assert (await db_session.execute(select(func.count()).select_from(models.SlugRedirect))).scalar() == 1
        assert (await db_session.execute(select(func.count()).select_from(models.SiteSetting))).scalar() == 1

    async def test_preview_has_no_db_cache_notification_or_preview_link_side_effects(
        self, client, db_session, auth_headers, monkeypatch
    ):
        from app.services import backup as backup_service
        from app.services import post_lifecycle

        await _seed_blog(db_session)
        draft = (await db_session.execute(select(models.Post).where(models.Post.slug == "draft-post"))).scalars().one()
        draft_id = draft.id
        expires = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1)
        db_session.add_all(
            [
                models.PostPreviewLink(
                    post_id=draft.id,
                    jti="preview-side-effect-jti",
                    status="draft",
                    language=draft.language,
                    slug=draft.slug,
                    created_by_id=1,
                    creator_token_version=0,
                    expires_at=expires,
                ),
                models.ReaderNotification(
                    reader_id=1,
                    kind="new_post",
                    title="Existing notification",
                    body="kept",
                    url="/posts/hello-world",
                ),
                models.Page(slug="existing-page", title="Old", content="old", published=True),
                models.SlugRedirect(kind="page", old_slug="old-page", new_slug="existing-page"),
                models.SiteSetting(key="auto_approve_reader_comments", value="false"),
            ]
        )
        await db_session.flush()

        def fail_sync(*_args, **_kwargs):
            raise AssertionError("preview must not invalidate caches or mutate lifecycle")

        async def fail_async(*_args, **_kwargs):
            raise AssertionError("preview must not revoke preview links or notify")

        monkeypatch.setattr(post_lifecycle, "invalidate_post_caches", fail_sync)
        monkeypatch.setattr(post_lifecycle, "announce_published_posts", fail_async)
        monkeypatch.setattr(post_lifecycle, "revoke_stale_preview_links", fail_async)
        monkeypatch.setattr(backup_service, "clear_counter_caches", fail_sync)

        sentinels = {
            "posts_list_cache": (("preview",), {"items": []}),
            "categories_cache": ("preview", []),
            "tags_cache": ("preview", []),
            "feed_cache": ("preview-feed", "<rss/>"),
            "series_cache": ("preview-series", {"slug": "x"}),
            "search_cache": (("preview",), {"items": []}),
            "upload_refs_cache": ("preview", {}),
        }
        try:
            for name, (key, value) in sentinels.items():
                getattr(cache_module, name)[key] = value
            versions_before = dict(shared_cache._VERSIONS)
            before = await _db_fingerprint(db_session)

            payload = {
                "format": "x-blog-backup",
                "version": 2,
                "categories": [{"name": "Preview Only Category"}],
                "tags": [{"name": "preview-only-tag"}],
                "series": [{"slug": "preview-only-series", "title": "Preview Only"}],
                "pages": [
                    {"slug": "existing-page", "title": "Changed", "content": "new", "published": True},
                    {"slug": "preview-page", "title": "New", "content": "body", "published": True},
                ],
                "slug_redirects": [
                    {
                        "kind": "page",
                        "old_slug": "preview-old",
                        "new_slug": "preview-page",
                        "is_manual": True,
                        "enabled": True,
                    }
                ],
                "site_settings": [{"key": "auto_approve_reader_comments", "value": "true"}],
                "posts": [
                    {
                        "slug": draft.slug,
                        "title": "Would publish",
                        "language": "en",
                        "content": "changed",
                        "published": True,
                    },
                    {
                        "slug": "preview-new-post",
                        "title": "Would notify",
                        "content": "new",
                        "published": True,
                    },
                ],
            }
            response = await client.post("/api/admin/backup/preview", json=payload, headers=auth_headers)
            assert response.status_code == 200, response.text
            assert response.json()["posts_created"] == 1
            assert response.json()["posts_updated"] == 1

            assert await _db_fingerprint(db_session) == before
            assert dict(shared_cache._VERSIONS) == versions_before
            for name, (key, value) in sentinels.items():
                assert getattr(cache_module, name)[key] == value
            link = (
                (
                    await db_session.execute(
                        select(models.PostPreviewLink).where(models.PostPreviewLink.jti == "preview-side-effect-jti")
                    )
                )
                .scalars()
                .one()
            )
            assert link.post_id == draft_id
            assert (await db_session.execute(select(func.count()).select_from(models.ReaderNotification))).scalar() == 1
            db_session.expire_all()
            draft_after = (
                (await db_session.execute(select(models.Post).where(models.Post.id == draft_id))).scalars().one()
            )
            assert draft_after.published is False
            assert draft_after.title == "Title draft-post"
            assert draft_after.new_post_notified_at is None
        finally:
            for name, (key, _value) in sentinels.items():
                getattr(cache_module, name).pop(key, None)

    @pytest.mark.parametrize(
        "payload",
        [
            {"format": "nope", "version": 2, "posts": []},
            {"format": "x-blog-backup", "version": 3, "posts": []},
            {
                "format": "x-blog-backup",
                "version": 2,
                "pages": [{"slug": "Bad Slug", "title": "X", "content": "x", "published": True}],
            },
            {
                "format": "x-blog-backup",
                "version": 2,
                "slug_redirects": [
                    {"kind": "page", "old_slug": "a", "new_slug": "b"},
                    {"kind": "page", "old_slug": "b", "new_slug": "a"},
                ],
            },
            {
                "format": "x-blog-backup",
                "version": 2,
                "site_settings": [{"key": "unknown_setting", "value": "true"}],
            },
            {"format": "x-blog-backup", "version": 2, "series": [{"slug": "no-title"}]},
            {
                "format": "x-blog-backup",
                "version": 2,
                "posts": [
                    {
                        "slug": "bad",
                        "title": "X",
                        "comments": "not-a-list",
                    }
                ],
            },
        ],
    )
    async def test_preview_returns_same_errors_as_restore(self, client, db_session, auth_headers, payload):
        before = await _db_fingerprint(db_session)
        preview = await client.post("/api/admin/backup/preview", json=payload, headers=auth_headers)
        assert preview.status_code == 422, preview.text
        assert await _db_fingerprint(db_session) == before
        restored = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
        assert restored.status_code == preview.status_code
        assert restored.json() == preview.json()

    async def test_preview_returns_restore_conflict_error_and_enforces_caps(
        self, client, db_session, auth_headers, monkeypatch
    ):
        group_key = translations_service.new_translation_group_key()
        db_session.add_all(
            [
                models.Page(
                    slug="conflict-zh",
                    title="ZH",
                    language="zh",
                    translation_group_key=group_key,
                    content="zh",
                    published=True,
                ),
                models.Page(
                    slug="conflict-en",
                    title="EN",
                    language="en",
                    translation_group_key=group_key,
                    content="en",
                    published=True,
                ),
            ]
        )
        await db_session.flush()
        conflict_payload = {
            "format": "x-blog-backup",
            "version": 2,
            "pages": [
                {
                    "slug": "conflict-en",
                    "title": "Changed",
                    "language": "zh",
                    "translation_group_key": group_key,
                    "content": "changed",
                    "published": True,
                }
            ],
        }
        preview = await client.post("/api/admin/backup/preview", json=conflict_payload, headers=auth_headers)
        restored = await client.post("/api/admin/backup/restore", json=conflict_payload, headers=auth_headers)
        assert preview.status_code == restored.status_code == 422
        assert preview.json() == restored.json()

        from app.routers import backup as backup_router

        monkeypatch.setattr(backup_router, "MAX_RESTORE_COMMENTS", 1)
        capped = {
            "format": "x-blog-backup",
            "version": 2,
            "posts": [
                {
                    "slug": "capped",
                    "title": "X",
                    "comments": [{"content": "a"}, {"content": "b"}],
                }
            ],
        }
        preview_cap = await client.post("/api/admin/backup/preview", json=capped, headers=auth_headers)
        restore_cap = await client.post("/api/admin/backup/restore", json=capped, headers=auth_headers)
        assert preview_cap.status_code == restore_cap.status_code == 422
        assert preview_cap.json() == restore_cap.json()
        assert "Too many comments" in preview_cap.json()["error"]["message"]

    async def test_webmentions_and_outbox_round_trip_upsert_and_preserve_omitted(
        self, client, db_session, auth_headers
    ):
        post = await _seed_blog(db_session)
        created = datetime(2026, 1, 2, 3, 4, 5)
        reviewed = datetime(2026, 1, 2, 4, 0, 0)
        attempted = datetime(2026, 1, 3, 5, 6, 7)
        updated = datetime(2026, 1, 3, 5, 6, 8)
        db_session.add_all(
            [
                models.Webmention(
                    post_id=post.id,
                    source_url="https://ref.example/a",
                    target_url="https://blog.example/posts/hello-world",
                    source_title="Ref A",
                    source_ip="203.0.113.5",
                    status="approved",
                    reject_reason=None,
                    created_at=created,
                    reviewed_at=reviewed,
                ),
                models.Webmention(
                    post_id=post.id,
                    source_url="https://ref.example/b",
                    target_url="https://blog.example/posts/hello-world",
                    source_title=None,
                    source_ip=None,
                    status="rejected",
                    reject_reason="spam",
                    created_at=created,
                    reviewed_at=reviewed,
                ),
                models.WebmentionOutbox(
                    post_id=post.id,
                    source_url="https://blog.example/posts/hello-world",
                    target_url="https://target.example/a",
                    endpoint_url="https://target.example/wm",
                    status="sent",
                    attempts=2,
                    response_status=202,
                    last_error=None,
                    last_attempt_at=attempted,
                    created_at=created,
                    updated_at=updated,
                ),
                models.WebmentionOutbox(
                    post_id=post.id,
                    source_url="https://blog.example/posts/hello-world",
                    target_url="https://target.example/b",
                    endpoint_url=None,
                    status="failed",
                    attempts=1,
                    response_status=None,
                    last_error="endpoint_rejected_410",
                    last_attempt_at=attempted,
                    created_at=created,
                    updated_at=updated,
                ),
            ]
        )
        await db_session.flush()

        snapshot_response = await client.get("/api/admin/backup", headers=auth_headers)
        assert snapshot_response.status_code == 200
        snapshot = snapshot_response.json()
        assert snapshot["webmentions"] == [
            {
                "post": "hello-world",
                "source_url": "https://ref.example/a",
                "target_url": "https://blog.example/posts/hello-world",
                "source_title": "Ref A",
                "source_ip": "203.0.113.5",
                "status": "approved",
                "reject_reason": None,
                "created_at": "2026-01-02T03:04:05",
                "reviewed_at": "2026-01-02T04:00:00",
            },
            {
                "post": "hello-world",
                "source_url": "https://ref.example/b",
                "target_url": "https://blog.example/posts/hello-world",
                "source_title": None,
                "source_ip": None,
                "status": "rejected",
                "reject_reason": "spam",
                "created_at": "2026-01-02T03:04:05",
                "reviewed_at": "2026-01-02T04:00:00",
            },
        ]
        assert snapshot["webmention_outbox"] == [
            {
                "post": "hello-world",
                "source_url": "https://blog.example/posts/hello-world",
                "target_url": "https://target.example/a",
                "endpoint_url": "https://target.example/wm",
                "status": "sent",
                "attempts": 2,
                "response_status": 202,
                "last_error": None,
                "last_attempt_at": "2026-01-03T05:06:07",
                "created_at": "2026-01-02T03:04:05",
                "updated_at": "2026-01-03T05:06:08",
            },
            {
                "post": "hello-world",
                "source_url": "https://blog.example/posts/hello-world",
                "target_url": "https://target.example/b",
                "endpoint_url": None,
                "status": "failed",
                "attempts": 1,
                "response_status": None,
                "last_error": "endpoint_rejected_410",
                "last_attempt_at": "2026-01-03T05:06:07",
                "created_at": "2026-01-02T03:04:05",
                "updated_at": "2026-01-03T05:06:08",
            },
        ]

        await _wipe_content(db_session)
        preview = await client.post("/api/admin/backup/preview", json=snapshot, headers=auth_headers)
        assert preview.status_code == 200, preview.text
        assert preview.json()["webmentions_restored"] == 2
        assert preview.json()["webmention_outbox_restored"] == 2
        assert (await db_session.execute(select(func.count()).select_from(models.Webmention))).scalar() == 0
        assert (await db_session.execute(select(func.count()).select_from(models.WebmentionOutbox))).scalar() == 0

        restored = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        assert restored.json()["webmentions_restored"] == 2
        assert restored.json()["webmention_outbox_restored"] == 2
        restored_post = (
            (await db_session.execute(select(models.Post).where(models.Post.slug == "hello-world"))).scalars().one()
        )
        rows = list(
            (await db_session.execute(select(models.Webmention).order_by(models.Webmention.source_url))).scalars().all()
        )
        assert [row.post_id for row in rows] == [restored_post.id, restored_post.id]
        assert [row.status for row in rows] == ["approved", "rejected"]
        assert rows[0].source_title == "Ref A"
        assert rows[0].source_ip == "203.0.113.5"
        assert rows[0].created_at == created
        assert rows[0].reviewed_at == reviewed
        assert rows[1].reject_reason == "spam"

        outbox_rows = list(
            (await db_session.execute(select(models.WebmentionOutbox).order_by(models.WebmentionOutbox.target_url)))
            .scalars()
            .all()
        )
        assert [row.target_url for row in outbox_rows] == [
            "https://target.example/a",
            "https://target.example/b",
        ]
        assert outbox_rows[0].post_id == restored_post.id
        assert outbox_rows[0].endpoint_url == "https://target.example/wm"
        assert outbox_rows[0].attempts == 2
        assert outbox_rows[0].response_status == 202
        assert outbox_rows[0].last_attempt_at == attempted
        assert outbox_rows[1].last_error == "endpoint_rejected_410"

        # Re-importing updates the listed entry in place; an omitted entry is preserved.
        updated_snapshot = {
            **snapshot,
            "webmentions": [
                {
                    **snapshot["webmentions"][0],
                    "status": "rejected",
                    "reject_reason": "updated",
                }
            ],
            "webmention_outbox": [
                {
                    **snapshot["webmention_outbox"][0],
                    "status": "failed",
                    "attempts": 3,
                    "response_status": None,
                    "last_error": "endpoint_rejected_500",
                }
            ],
        }
        again = await client.post("/api/admin/backup/restore", json=updated_snapshot, headers=auth_headers)
        assert again.status_code == 200, again.text
        assert again.json()["webmentions_restored"] == 1
        assert again.json()["webmention_outbox_restored"] == 1
        assert (await db_session.execute(select(func.count()).select_from(models.Webmention))).scalar() == 2
        assert (await db_session.execute(select(func.count()).select_from(models.WebmentionOutbox))).scalar() == 2
        updated_row = (
            (
                await db_session.execute(
                    select(models.Webmention).where(models.Webmention.source_url == "https://ref.example/a")
                )
            )
            .scalars()
            .one()
        )
        assert updated_row.status == "rejected"
        assert updated_row.reject_reason == "updated"
        assert (
            await db_session.execute(
                select(models.Webmention).where(models.Webmention.source_url == "https://ref.example/b")
            )
        ).scalars().one().reject_reason == "spam"
        updated_outbox = (
            (
                await db_session.execute(
                    select(models.WebmentionOutbox).where(
                        models.WebmentionOutbox.target_url == "https://target.example/a"
                    )
                )
            )
            .scalars()
            .one()
        )
        assert updated_outbox.status == "failed"
        assert updated_outbox.attempts == 3
        assert updated_outbox.last_error == "endpoint_rejected_500"

    @pytest.mark.parametrize(
        "section,entries,message",
        [
            (
                "webmentions",
                [
                    {
                        "post": "missing-post",
                        "source_url": "https://ref.example/a",
                        "target_url": "https://blog.example/posts/hello-world",
                        "status": "pending",
                    }
                ],
                "unknown post slug",
            ),
            (
                "webmentions",
                [
                    {
                        "post": "hello-world",
                        "source_url": "https://ref.example/a",
                        "target_url": "https://blog.example/posts/hello-world",
                        "status": "approved",
                    },
                    {
                        "post": "hello-world",
                        "source_url": "https://ref.example/a",
                        "target_url": "https://blog.example/posts/hello-world",
                        "status": "rejected",
                    },
                ],
                "Duplicate webmention",
            ),
            (
                "webmentions",
                [
                    {
                        "post": "hello-world",
                        "source_url": "javascript:alert(1)",
                        "target_url": "https://blog.example/posts/hello-world",
                        "status": "pending",
                    }
                ],
                "valid http(s) URL",
            ),
            (
                "webmentions",
                [
                    {
                        "post": "hello-world",
                        "source_url": "https://ref.example/a",
                        "target_url": "https://blog.example/posts/hello-world",
                        "status": "published",
                    }
                ],
                "status is invalid",
            ),
            (
                "webmention_outbox",
                [
                    {
                        "post": "hello-world",
                        "source_url": "https://blog.example/posts/hello-world",
                        "target_url": "https://target.example/a",
                        "status": "done",
                    }
                ],
                "status is invalid",
            ),
            (
                "webmention_outbox",
                [
                    {
                        "post": "hello-world",
                        "source_url": "https://blog.example/posts/hello-world",
                        "target_url": "https://target.example/a",
                        "status": "sent",
                        "attempts": -1,
                    }
                ],
                "attempts must be a non-negative integer",
            ),
            (
                "webmention_outbox",
                [
                    {
                        "post": "hello-world",
                        "source_url": "https://blog.example/posts/hello-world",
                        "target_url": "https://target.example/a",
                        "status": "sent",
                        "response_status": 99,
                    }
                ],
                "response_status must be an HTTP status code",
            ),
        ],
    )
    async def test_webmention_backup_entries_validate_before_preview_and_restore(
        self, client, db_session, auth_headers, section, entries, message
    ):
        await _seed_blog(db_session)
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            section: entries,
        }
        preview = await client.post("/api/admin/backup/preview", json=payload, headers=auth_headers)
        restored = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
        assert preview.status_code == restored.status_code == 422
        assert preview.json() == restored.json()
        assert message in preview.json()["error"]["message"]
        assert (await db_session.execute(select(func.count()).select_from(models.Webmention))).scalar() == 0
        assert (await db_session.execute(select(func.count()).select_from(models.WebmentionOutbox))).scalar() == 0

    async def test_publication_manifests_round_trip_and_validate(self, client, db_session, auth_headers, monkeypatch):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

        from app.core.config import settings
        from app.services import publication_manifest as manifest_service

        private_raw = Ed25519PrivateKey.generate().private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
        private_b64 = base64.urlsafe_b64encode(private_raw).rstrip(b"=").decode("ascii")
        monkeypatch.setattr(settings, "publication_manifest_enabled", True)
        monkeypatch.setattr(settings, "publication_manifest_private_key", private_b64)
        monkeypatch.setattr(settings, "site_url", "https://blog.example")

        post = await _seed_blog(db_session)
        first, reused = await manifest_service.issue_manifest(db_session, post.id)
        assert reused is False
        post = (await db_session.execute(select(models.Post).where(models.Post.id == post.id))).scalars().one()
        post.content = "# hello-world updated"
        await db_session.commit()
        second, reused = await manifest_service.issue_manifest(db_session, post.id)
        assert reused is False
        assert second["manifest"]["version"] == 2

        snapshot_response = await client.get("/api/admin/backup", headers=auth_headers)
        assert snapshot_response.status_code == 200
        assert private_b64 not in snapshot_response.text
        snapshot = snapshot_response.json()
        manifests = snapshot["post_manifests"]
        assert [item["post"] for item in manifests] == ["hello-world", "hello-world"]
        assert [item["version"] for item in manifests] == [1, 2]
        assert manifests[0]["manifest_sha256"] == first["canonical_sha256"]
        assert manifests[1]["manifest_sha256"] == second["canonical_sha256"]
        assert json.loads(manifests[1]["canonical_json"])["previous_manifest_sha256"] == first["canonical_sha256"]
        ledger_entries = snapshot["publication_ledger"]
        assert [entry["sequence"] for entry in ledger_entries] == [1, 2]
        assert json.loads(ledger_entries[0]["canonical_json"])["previous_entry_hash"] is None
        assert json.loads(ledger_entries[1]["canonical_json"])["previous_entry_hash"] == ledger_entries[0]["entry_hash"]

        await _wipe_content(db_session)
        preview = await client.post("/api/admin/backup/preview", json=snapshot, headers=auth_headers)
        assert preview.status_code == 200, preview.text
        assert preview.json()["manifests_restored"] == 2
        assert preview.json()["ledger_entries_restored"] == 2
        assert (await db_session.execute(select(func.count()).select_from(models.PostManifest))).scalar() == 0
        assert (await db_session.execute(select(func.count()).select_from(models.PublicationLedgerEntry))).scalar() == 0

        restored = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
        assert restored.status_code == 200, restored.text
        assert restored.json()["manifests_restored"] == 2
        assert restored.json()["ledger_entries_restored"] == 2
        restored_ledger = list(
            (
                await db_session.execute(
                    select(models.PublicationLedgerEntry).order_by(models.PublicationLedgerEntry.sequence)
                )
            )
            .scalars()
            .all()
        )
        assert [row.sequence for row in restored_ledger] == [1, 2]
        assert [row.entry_hash for row in restored_ledger] == [entry["entry_hash"] for entry in ledger_entries]
        rows = list(
            (await db_session.execute(select(models.PostManifest).order_by(models.PostManifest.version)))
            .scalars()
            .all()
        )
        assert [row.manifest_sha256 for row in rows] == [
            first["canonical_sha256"],
            second["canonical_sha256"],
        ]
        for row in rows:
            assert manifest_service.verify_signature(row.canonical_json.encode("utf-8"), row.signature, row.public_key)

        listed = await client.get("/api/posts/hello-world/manifests")
        assert listed.status_code == 200, listed.text
        assert [item["canonical_sha256"] for item in listed.json()["manifests"]] == [
            second["canonical_sha256"],
            first["canonical_sha256"],
        ]
        keyring = await client.get("/api/publication-manifests/keyring")
        assert keyring.status_code == 200
        assert any(item["public_key"] == rows[0].public_key for item in keyring.json()["keys"])

        again = await client.post("/api/admin/backup/restore", json=snapshot, headers=auth_headers)
        assert again.status_code == 200, again.text
        assert again.json()["manifests_restored"] == 2
        assert again.json()["ledger_entries_restored"] == 2
        assert (await db_session.execute(select(func.count()).select_from(models.PostManifest))).scalar() == 2
        assert (await db_session.execute(select(func.count()).select_from(models.PublicationLedgerEntry))).scalar() == 2

        tampered_ledger_entry = {
            **ledger_entries[1],
            "signature": ("A" if ledger_entries[1]["signature"][0] != "A" else "B")
            + ledger_entries[1]["signature"][1:],
        }
        tampered_ledger = {**snapshot, "publication_ledger": [ledger_entries[0], tampered_ledger_entry]}
        tampered_ledger_preview = await client.post(
            "/api/admin/backup/preview", json=tampered_ledger, headers=auth_headers
        )
        tampered_ledger_restore = await client.post(
            "/api/admin/backup/restore", json=tampered_ledger, headers=auth_headers
        )
        assert tampered_ledger_preview.status_code == tampered_ledger_restore.status_code == 422
        assert tampered_ledger_preview.json() == tampered_ledger_restore.json()
        assert "publication_ledger[1].signature is invalid" in tampered_ledger_preview.json()["error"]["message"]

        tampered = {
            **snapshot,
            "post_manifests": [
                {
                    **snapshot["post_manifests"][1],
                    "signature": ("A" if snapshot["post_manifests"][1]["signature"][0] != "A" else "B")
                    + snapshot["post_manifests"][1]["signature"][1:],
                }
            ],
        }
        tampered_preview = await client.post("/api/admin/backup/preview", json=tampered, headers=auth_headers)
        tampered_restore = await client.post("/api/admin/backup/restore", json=tampered, headers=auth_headers)
        assert tampered_preview.status_code == tampered_restore.status_code == 422
        assert tampered_preview.json() == tampered_restore.json()
        assert "signature is invalid" in tampered_preview.json()["error"]["message"]

        key = manifest_service.load_signing_key()
        alternate_payload = json.loads(snapshot["post_manifests"][0]["canonical_json"])
        alternate_payload["signed_at"] = "2026-01-01T00:00:01Z"
        alternate_canonical = manifest_service.canonical_json_bytes(alternate_payload)
        alternate = {
            **snapshot["post_manifests"][0],
            "manifest_sha256": hashlib.sha256(alternate_canonical).hexdigest(),
            "canonical_json": alternate_canonical.decode("utf-8"),
            "signature": manifest_service.b64url_encode(key.private_key.sign(alternate_canonical)),
            "signed_at": "2026-01-01T00:00:01",
        }
        conflict = {
            "format": "x-blog-backup",
            "version": 2,
            "post_manifests": [alternate],
        }
        conflict_preview = await client.post("/api/admin/backup/preview", json=conflict, headers=auth_headers)
        conflict_restore = await client.post("/api/admin/backup/restore", json=conflict, headers=auth_headers)
        assert conflict_preview.status_code == conflict_restore.status_code == 422
        assert conflict_preview.json() == conflict_restore.json()
        assert "conflicts with existing immutable manifest" in conflict_preview.json()["error"]["message"]
        assert (await db_session.execute(select(func.count()).select_from(models.PostManifest))).scalar() == 2

        await db_session.execute(delete(models.PostManifest))
        await db_session.flush()
        chain_missing = {
            "format": "x-blog-backup",
            "version": 2,
            "post_manifests": [snapshot["post_manifests"][1]],
        }
        chain_preview = await client.post("/api/admin/backup/preview", json=chain_missing, headers=auth_headers)
        chain_restore = await client.post("/api/admin/backup/restore", json=chain_missing, headers=auth_headers)
        assert chain_preview.status_code == chain_restore.status_code == 422
        assert chain_preview.json() == chain_restore.json()
        assert "missing previous version" in chain_preview.json()["error"]["message"]
        assert (await db_session.execute(select(func.count()).select_from(models.PostManifest))).scalar() == 0

    async def test_preview_and_restore_only_load_touched_post_and_page_content(
        self, client, db_session, auth_headers, test_engine
    ):
        """Plan validation uses scalar keys; apply loads full ORM rows only for
        slugs the snapshot actually touches, never unrelated content or whole
        manifest/ledger/template tables."""
        from sqlalchemy import event as sqlalchemy_event

        db_session.add_all(
            [
                models.Post(
                    slug="touched-post",
                    title="Touched",
                    content="small touched body",
                    published=False,
                ),
                models.Post(
                    slug="unrelated-large-post",
                    title="Unrelated",
                    content="UNRELATED LARGE POST CONTENT " * 5000,
                    published=True,
                ),
                models.Page(
                    slug="touched-page",
                    title="Touched Page",
                    content="small touched page",
                    published=False,
                ),
                models.Page(
                    slug="unrelated-large-page",
                    title="Unrelated Page",
                    content="UNRELATED LARGE PAGE CONTENT " * 5000,
                    published=True,
                ),
            ]
        )
        await db_session.flush()
        payload = {
            "format": "x-blog-backup",
            "version": 2,
            "pages": [
                {
                    "slug": "touched-page",
                    "title": "Touched Page Updated",
                    "content": "new page",
                    "published": False,
                }
            ],
            "posts": [
                {
                    "slug": "touched-post",
                    "title": "Touched Updated",
                    "content": "new body",
                    "published": False,
                }
            ],
        }
        statements: list[tuple[str, object]] = []

        def capture(_conn, _cursor, statement, parameters, _context, _executemany):
            if str(statement).lstrip().upper().startswith("SELECT"):
                statements.append((str(statement), parameters))

        sqlalchemy_event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
        try:
            statements.clear()
            preview = await client.post("/api/admin/backup/preview", json=payload, headers=auth_headers)
            preview_statements = list(statements)
            statements.clear()
            restored = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
            restore_statements = list(statements)
        finally:
            sqlalchemy_event.remove(test_engine.sync_engine, "before_cursor_execute", capture)
        assert preview.status_code == 200, preview.text
        assert restored.status_code == 200, restored.text

        def content_selects(captured: list[tuple[str, object]], table: str) -> list[tuple[str, object]]:
            return [
                (statement, parameters) for statement, parameters in captured if f"{table}.content" in statement.lower()
            ]

        assert content_selects(preview_statements, "posts") == []
        assert content_selects(preview_statements, "pages") == []
        restored_post_content = content_selects(restore_statements, "posts")
        assert restored_post_content
        for statement, parameters in restored_post_content:
            assert "unrelated-large-post" not in str(parameters)
            assert "where" in statement.lower()
        restored_page_content = content_selects(restore_statements, "pages")
        assert restored_page_content
        for statement, parameters in restored_page_content:
            assert "unrelated-large-page" not in str(parameters)
            assert "where" in statement.lower()

        for captured in (preview_statements, restore_statements):
            selects = " ".join(statement for statement, _ in captured if "select" in statement.lower())
            assert "from post_templates" not in selects
            assert "from post_manifests" not in selects
            assert "from publication_ledger_entries" not in selects
