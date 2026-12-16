"""Manual slug-redirect admin management.

Covers CRUD, public resolution (including disabled/deleted behavior), filter
and pagination, validation failures (slug, target, duplicate, live old slug,
self-redirect, loops/chains), automatic/manual coexistence, cache
invalidation, audit logging, authorization, and backup v2 flag compatibility.
The shared test client runs this module on SQLite and PostgreSQL via the
conftest engine.
"""

from __future__ import annotations

from sqlalchemy import select

from app import cache, models, shared_cache
from app.services import audit as audit_service

REDIRECTS = "/api/admin/redirects"


async def _seed_entities(db_session):
    post = models.Post(title="Live Post", slug="live-post", content="x", published=True)
    page = models.Page(slug="live-page", title="Live Page", content="x", published=True)
    series = models.Series(title="Live Series", slug="live-series")
    db_session.add_all([post, page, series])
    await db_session.commit()
    return post, page, series


def _audit_events(action: str):
    return select(models.AuditLog).where(models.AuditLog.action == action).order_by(models.AuditLog.id)


async def test_redirect_admin_auth_and_editor_access(client, auth_headers, editor_headers):
    assert (await client.get(REDIRECTS)).status_code == 401
    assert (
        await client.post(
            REDIRECTS,
            json={"kind": "post", "old_slug": "old", "new_slug": "new"},
        )
    ).status_code == 401

    registration = await client.post(
        "/api/reader/register",
        json={"email": "redirect-reader@example.com", "password": "readerpass123"},
    )
    reader_headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    assert (await client.get(REDIRECTS, headers=reader_headers)).status_code == 401

    # Editors are admins for content-management surfaces.
    assert (await client.get(REDIRECTS, headers=auth_headers)).status_code == 200
    assert (await client.get(REDIRECTS, headers=editor_headers)).status_code == 200


async def test_manual_redirect_crud_resolution_toggle_delete_cache_and_audit(client, auth_headers, db_session):
    _post, _page, _series = await _seed_entities(db_session)
    post2 = models.Post(title="Second", slug="second-post", content="x", published=True)
    db_session.add(post2)
    await db_session.commit()

    created = await client.post(
        REDIRECTS,
        json={
            "kind": "post",
            "old_slug": "old-post",
            "new_slug": "live-post",
            "enabled": True,
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["kind"] == "post"
    assert row["old_slug"] == "old-post"
    assert row["new_slug"] == "live-post"
    assert row["is_manual"] is True
    assert row["enabled"] is True
    redirect_id = row["id"]

    old = await client.get("/api/posts/old-post")
    assert old.status_code == 404
    assert old.headers.get("x-redirect-to") == "/posts/live-post"

    # List supports kind, search, target, origin, and status filters.
    filtered = await client.get(
        REDIRECTS,
        params={"kind": "post", "q": "OLD", "target": "live-post", "is_manual": True, "enabled": True},
        headers=auth_headers,
    )
    assert filtered.status_code == 200
    body = filtered.json()
    assert body["pagination"] == {"total": 1, "page": 1, "limit": 20, "total_pages": 1}
    assert [item["id"] for item in body["items"]] == [redirect_id]
    assert (await client.get(REDIRECTS, params={"kind": "page", "q": "old-post"}, headers=auth_headers)).json()[
        "items"
    ] == []
    paged = await client.get(REDIRECTS, params={"page": 2, "limit": 1}, headers=auth_headers)
    assert paged.json()["pagination"]["total_pages"] == 1
    assert paged.json()["items"] == []

    # Edit the target slug and confirm public resolution follows it.
    updated = await client.patch(
        f"{REDIRECTS}/{redirect_id}",
        json={"new_slug": "second-post"},
        headers=auth_headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["new_slug"] == "second-post"
    assert updated.json()["is_manual"] is True
    old = await client.get("/api/posts/old-post")
    assert old.headers.get("x-redirect-to") == "/posts/second-post"

    # Disabling restores the normal no-redirect 404 and clears public caches.
    cache.posts_list_cache[("sentinel",)] = {"items": []}
    cache.series_cache[("sentinel",)] = {"slug": "x"}
    cache.feed_cache[("sentinel",)] = "<rss/>"
    versions_before = dict(shared_cache._VERSIONS)
    disabled = await client.post(f"{REDIRECTS}/{redirect_id}/toggle", headers=auth_headers)
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["enabled"] is False
    assert not cache.posts_list_cache and not cache.series_cache and not cache.feed_cache
    assert dict(shared_cache._VERSIONS) != versions_before
    old = await client.get("/api/posts/old-post")
    assert old.status_code == 404
    assert "x-redirect-to" not in old.headers

    enabled = await client.post(f"{REDIRECTS}/{redirect_id}/toggle", headers=auth_headers)
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True
    old = await client.get("/api/posts/old-post")
    assert old.headers.get("x-redirect-to") == "/posts/second-post"

    deleted = await client.delete(f"{REDIRECTS}/{redirect_id}", headers=auth_headers)
    assert deleted.status_code == 204
    old = await client.get("/api/posts/old-post")
    assert old.status_code == 404
    assert "x-redirect-to" not in old.headers
    assert (await client.get(f"{REDIRECTS}/{redirect_id}", headers=auth_headers)).status_code == 404
    assert (await client.delete(f"{REDIRECTS}/{redirect_id}", headers=auth_headers)).status_code == 404

    create_events = list((await db_session.execute(_audit_events(audit_service.ACTION_SLUG_REDIRECT_CREATE))).scalars())
    update_events = list((await db_session.execute(_audit_events(audit_service.ACTION_SLUG_REDIRECT_UPDATE))).scalars())
    toggle_events = list((await db_session.execute(_audit_events(audit_service.ACTION_SLUG_REDIRECT_TOGGLE))).scalars())
    delete_events = list((await db_session.execute(_audit_events(audit_service.ACTION_SLUG_REDIRECT_DELETE))).scalars())
    assert len(create_events) == 1 and "old-post" in create_events[0].target_summary
    assert len(update_events) == 1 and "second-post" in update_events[0].target_summary
    assert len(toggle_events) == 2
    assert len(delete_events) == 1 and "old-post" in delete_events[0].target_summary
    assert '"old_slug": "old-post"' in delete_events[0].metadata_json


async def test_manual_redirects_work_for_pages_and_series(client, auth_headers, db_session):
    await _seed_entities(db_session)

    for kind, old_slug, target, url_prefix in (
        ("page", "old-page", "live-page", "/pages"),
        ("series", "old-series", "live-series", "/series"),
    ):
        created = await client.post(
            REDIRECTS,
            json={"kind": kind, "old_slug": old_slug, "new_slug": target},
            headers=auth_headers,
        )
        assert created.status_code == 201, created.text
        redirect_id = created.json()["id"]
        old = await client.get(f"/api/{kind}s/{old_slug}" if kind != "series" else f"/api/series/{old_slug}")
        assert old.status_code == 404
        assert old.headers.get("x-redirect-to") == f"{url_prefix}/{target}"

        assert (await client.delete(f"{REDIRECTS}/{redirect_id}", headers=auth_headers)).status_code == 204
        old = await client.get(f"/api/{kind}s/{old_slug}" if kind != "series" else f"/api/series/{old_slug}")
        assert old.status_code == 404
        assert "x-redirect-to" not in old.headers


async def test_manual_and_automatic_redirects_coexist_without_duplicates(client, auth_headers, db_session):
    post = models.Post(title="Auto", slug="auto-old", content="x", published=True)
    db_session.add(post)
    await db_session.commit()

    renamed = await client.put(
        f"/api/admin/posts/{post.id}",
        json={"slug": "auto-new"},
        headers=auth_headers,
    )
    assert renamed.status_code == 200, renamed.text
    listing = await client.get(REDIRECTS, params={"is_manual": False}, headers=auth_headers)
    assert listing.status_code == 200
    auto_items = listing.json()["items"]
    assert len(auto_items) == 1
    assert auto_items[0]["old_slug"] == "auto-old"
    assert auto_items[0]["is_manual"] is False
    assert auto_items[0]["enabled"] is True

    # A manual row for an existing automatic redirect is rejected as a duplicate.
    duplicate = await client.post(
        REDIRECTS,
        json={"kind": "post", "old_slug": "auto-old", "new_slug": "auto-new"},
        headers=auth_headers,
    )
    assert duplicate.status_code == 409
    assert "automatic redirect" in duplicate.json()["error"]["message"].lower()

    manual = await client.post(
        REDIRECTS,
        json={"kind": "post", "old_slug": "manual-old", "new_slug": "auto-new"},
        headers=auth_headers,
    )
    assert manual.status_code == 201, manual.text
    manual_id = manual.json()["id"]

    # Re-slugging the target retargets both the automatic and manual rows in
    # place (no extra duplicate rows per old slug) and keeps the manual marker.
    renamed_again = await client.put(
        f"/api/admin/posts/{post.id}",
        json={"slug": "auto-final"},
        headers=auth_headers,
    )
    assert renamed_again.status_code == 200, renamed_again.text
    rows = list(
        (await db_session.execute(select(models.SlugRedirect).where(models.SlugRedirect.kind == "post"))).scalars()
    )
    assert len(rows) == 3
    assert len({(row.kind, row.old_slug) for row in rows}) == 3
    manual_row = next(row for row in rows if row.id == manual_id)
    assert manual_row.is_manual is True
    assert manual_row.new_slug == "auto-final"
    auto_old = await client.get("/api/posts/auto-old")
    assert auto_old.headers.get("x-redirect-to") == "/posts/auto-final"
    manual_old = await client.get("/api/posts/manual-old")
    assert manual_old.headers.get("x-redirect-to") == "/posts/auto-final"


async def test_redirect_validation_errors_are_clear(client, auth_headers, db_session):
    await _seed_entities(db_session)
    extra = models.Post(title="Extra", slug="extra-post", content="x", published=True)
    db_session.add(extra)
    await db_session.commit()

    invalid = await client.post(
        REDIRECTS,
        json={"kind": "post", "old_slug": "Bad Slug", "new_slug": "live-post"},
        headers=auth_headers,
    )
    assert invalid.status_code == 422
    assert "old_slug" in invalid.json()["error"]["message"]

    numeric = await client.post(
        REDIRECTS,
        json={"kind": "post", "old_slug": "123", "new_slug": "live-post"},
        headers=auth_headers,
    )
    assert numeric.status_code == 422

    unknown = await client.post(
        REDIRECTS,
        json={"kind": "post", "old_slug": "ghost-old", "new_slug": "ghost-target"},
        headers=auth_headers,
    )
    assert unknown.status_code == 422
    assert "does not exist" in unknown.json()["error"]["message"]

    self_redirect = await client.post(
        REDIRECTS,
        json={"kind": "post", "old_slug": "same-slug", "new_slug": "same-slug"},
        headers=auth_headers,
    )
    assert self_redirect.status_code == 422
    assert "itself" in self_redirect.json()["error"]["message"]

    live_old = await client.post(
        REDIRECTS,
        json={"kind": "post", "old_slug": "live-post", "new_slug": "extra-post"},
        headers=auth_headers,
    )
    assert live_old.status_code == 409
    assert "live post" in live_old.json()["error"]["message"]

    first = await client.post(
        REDIRECTS,
        json={"kind": "post", "old_slug": "first-old", "new_slug": "live-post"},
        headers=auth_headers,
    )
    assert first.status_code == 201
    duplicate = await client.post(
        REDIRECTS,
        json={"kind": "post", "old_slug": "first-old", "new_slug": "extra-post"},
        headers=auth_headers,
    )
    assert duplicate.status_code == 409
    assert "already exists" in duplicate.json()["error"]["message"]

    chain = await client.post(
        REDIRECTS,
        json={"kind": "post", "old_slug": "second-old", "new_slug": "first-old"},
        headers=auth_headers,
    )
    assert chain.status_code == 422
    assert "chain" in chain.json()["error"]["message"].lower()

    # A previously seeded disabled loop edge can be stored, but re-enabling it
    # must fail with a clear loop error.
    db_session.add_all(
        [
            models.SlugRedirect(
                kind="page",
                old_slug="loop-old-a",
                new_slug="loop-old-b",
                is_manual=True,
                enabled=True,
            ),
            models.SlugRedirect(
                kind="page",
                old_slug="loop-old-b",
                new_slug="loop-old-a",
                is_manual=True,
                enabled=False,
            ),
        ]
    )
    await db_session.commit()
    loop_row = (
        await db_session.execute(select(models.SlugRedirect).where(models.SlugRedirect.old_slug == "loop-old-b"))
    ).scalar_one()
    toggled = await client.post(f"{REDIRECTS}/{loop_row.id}/toggle", headers=auth_headers)
    assert toggled.status_code == 422
    assert "loop" in toggled.json()["error"]["message"].lower()


async def test_backup_v2_preserves_redirect_flags_and_defaults_legacy_rows(client, auth_headers, db_session):
    await _seed_entities(db_session)
    payload = {
        "format": "x-blog-backup",
        "version": 2,
        "slug_redirects": [
            {
                "kind": "post",
                "old_slug": "manual-disabled",
                "new_slug": "live-post",
                "is_manual": True,
                "enabled": False,
            },
            {
                "kind": "page",
                "old_slug": "legacy-old",
                "new_slug": "live-page",
            },
        ],
        "posts": [],
    }
    preview = await client.post("/api/admin/backup/preview", json=payload, headers=auth_headers)
    assert preview.status_code == 200, preview.text
    restored = await client.post("/api/admin/backup/restore", json=payload, headers=auth_headers)
    assert restored.status_code == 200, restored.text
    assert restored.json()["redirects_created"] == 2

    rows = {row.old_slug: row for row in (await db_session.execute(select(models.SlugRedirect))).scalars()}
    assert rows["manual-disabled"].is_manual is True
    assert rows["manual-disabled"].enabled is False
    assert rows["legacy-old"].is_manual is False
    assert rows["legacy-old"].enabled is True

    # Disabled restored rows do not redirect publicly.
    old_manual = await client.get("/api/posts/manual-disabled")
    assert old_manual.status_code == 404
    assert "x-redirect-to" not in old_manual.headers

    snapshot = (await client.get("/api/admin/backup", headers=auth_headers)).json()
    by_old = {item["old_slug"]: item for item in snapshot["slug_redirects"]}
    assert by_old["manual-disabled"]["is_manual"] is True
    assert by_old["manual-disabled"]["enabled"] is False
    assert by_old["legacy-old"]["is_manual"] is False
    assert by_old["legacy-old"]["enabled"] is True

    bad_payload = {
        "format": "x-blog-backup",
        "version": 2,
        "slug_redirects": [
            {
                "kind": "post",
                "old_slug": "bad-flag",
                "new_slug": "live-post",
                "enabled": "false",
            }
        ],
        "posts": [],
    }
    assert (await client.post("/api/admin/backup/preview", json=bad_payload, headers=auth_headers)).status_code == 422
    assert (await client.post("/api/admin/backup/restore", json=bad_payload, headers=auth_headers)).status_code == 422
