"""Slug-change redirects.

When a post / series / static page is re-slugged in the admin, the old URL
must keep resolving: the public routes answer 404 (contract unchanged) with an
``X-Redirect-To`` header the web layer turns into a permanent 301. This file
covers capture at re-slug time, resolution (with chain collapse when a slug
moves more than once), and that an unknown slug carries no redirect.
"""

from sqlalchemy import select

from app import models
from app.repositories.posts import record_slug_redirect, resolve_slug_redirect


async def test_post_reeslug_redirects_old_slug(client, auth_headers, db_session):
    post = models.Post(title="Rename Me", slug="old-slug", content="x", published=True)
    db_session.add(post)
    await db_session.commit()

    resp = await client.get("/api/posts/old-slug")
    assert resp.status_code == 200
    assert "x-redirect-to" not in resp.headers

    # Re-slug via the admin editor path.
    update = await client.put(
        f"/api/admin/posts/{post.id}",
        headers={**auth_headers, "Content-Type": "application/json"},
        json={"slug": "new-slug"},
    )
    assert update.status_code == 200

    # Old URL: 404 contract preserved, but with the canonical target header.
    old = await client.get("/api/posts/old-slug")
    assert old.status_code == 404
    assert old.headers.get("x-redirect-to") == "/posts/new-slug"
    # New URL serves the post.
    fresh = await client.get("/api/posts/new-slug")
    assert fresh.status_code == 200
    assert fresh.json()["slug"] == "new-slug"


async def test_series_reeslug_redirects_old_slug(client, auth_headers, db_session):
    series = models.Series(title="Old Series", slug="old-series")
    db_session.add(series)
    await db_session.commit()

    update = await client.put(
        f"/api/series/{series.id}",
        headers={**auth_headers, "Content-Type": "application/json"},
        json={"slug": "new-series"},
    )
    assert update.status_code == 200

    old = await client.get("/api/series/old-series")
    assert old.status_code == 404
    assert old.headers.get("x-redirect-to") == "/series/new-series"


async def test_page_reeslug_redirects_old_slug(client, auth_headers):
    created = await client.post(
        "/api/admin/pages",
        json={"slug": "old-page", "title": "Privacy", "content": "x", "published": True},
        headers=auth_headers,
    )
    assert created.status_code == 201
    pid = created.json()["id"]

    update = await client.patch(f"/api/admin/pages/{pid}", json={"slug": "new-page"}, headers=auth_headers)
    assert update.status_code == 200

    old = await client.get("/api/pages/old-page")
    assert old.status_code == 404
    assert old.headers.get("x-redirect-to") == "/pages/new-page"
    assert (await client.get("/api/pages/new-page")).status_code == 200


async def test_unknown_slug_has_no_redirect_header(client):
    resp = await client.get("/api/posts/never-existed")
    assert resp.status_code == 404
    assert "x-redirect-to" not in resp.headers


async def test_draft_post_redirect_target_does_not_leak_slug(client, auth_headers, db_session):
    post = models.Post(title="Draft Rename", slug="draft-old", content="x", published=False)
    db_session.add(post)
    await db_session.commit()

    update = await client.put(
        f"/api/admin/posts/{post.id}",
        headers={**auth_headers, "Content-Type": "application/json"},
        json={"slug": "draft-new"},
    )
    assert update.status_code == 200

    old = await client.get("/api/posts/draft-old")
    assert old.status_code == 404
    assert "x-redirect-to" not in old.headers
    assert (await client.get("/api/posts/draft-new")).status_code == 404


async def test_unpublished_page_redirect_target_does_not_leak_slug(client, auth_headers):
    created = await client.post(
        "/api/admin/pages",
        json={"slug": "hidden-page-old", "title": "Privacy", "content": "x", "published": True},
        headers=auth_headers,
    )
    pid = created.json()["id"]
    assert (
        await client.patch(
            f"/api/admin/pages/{pid}",
            json={"slug": "hidden-page-new"},
            headers=auth_headers,
        )
    ).status_code == 200
    assert (
        await client.patch(
            f"/api/admin/pages/{pid}",
            json={"published": False},
            headers=auth_headers,
        )
    ).status_code == 200

    old = await client.get("/api/pages/hidden-page-old")
    assert old.status_code == 404
    assert "x-redirect-to" not in old.headers
    assert (await client.get("/api/pages/hidden-page-new")).status_code == 404


async def test_chain_collapses_when_a_slug_moves_again(db_session):
    """A->B then B->C must resolve A->C in one hop — old links never chain."""
    await record_slug_redirect(db_session, "post", "a", "b")
    await db_session.commit()
    assert await resolve_slug_redirect(db_session, "post", "a") == "b"

    await record_slug_redirect(db_session, "post", "b", "c")
    await db_session.commit()
    assert await resolve_slug_redirect(db_session, "post", "a") == "c"
    assert await resolve_slug_redirect(db_session, "post", "b") == "c"


async def test_same_slug_is_noop(db_session):
    await record_slug_redirect(db_session, "post", "s", "s")
    await db_session.commit()
    assert await resolve_slug_redirect(db_session, "post", "s") is None


async def test_rename_back_back_to_origin_does_not_self_loop(db_session):
    """A->B then B->A must not leave an A->A row that would loop a browser.

    The A->B row is retargeted to A->A when B is renamed back to A; the
    retarget is skipped, and even a surviving self-loop row resolves to None.
    """
    await record_slug_redirect(db_session, "post", "a", "b")
    await db_session.commit()
    await record_slug_redirect(db_session, "post", "b", "a")
    await db_session.commit()
    # Both resolve forward (or nowhere) — never back at themselves.
    assert await resolve_slug_redirect(db_session, "post", "b") == "a"
    assert await resolve_slug_redirect(db_session, "post", "a") is None


async def test_reusing_an_old_slug_drops_its_stale_redirect(db_session):
    """A reused slug must not keep redirecting to the entity that left it.

    ``a`` was renamed to ``b`` (a -> b), then a different entity was renamed to
    ``a``. The old a -> b row would chain c -> a -> b; because ``a`` is live
    again, the stale row is deleted and ``c`` resolves in one hop.
    """
    await record_slug_redirect(db_session, "post", "a", "b")
    await db_session.commit()
    await record_slug_redirect(db_session, "post", "c", "a")
    await db_session.commit()

    assert await resolve_slug_redirect(db_session, "post", "a") is None
    assert await resolve_slug_redirect(db_session, "post", "c") == "a"
    rows = list((await db_session.execute(select(models.SlugRedirect))).scalars())
    assert {(row.old_slug, row.new_slug) for row in rows} == {("c", "a")}


async def test_deleting_post_removes_redirects_targeting_its_slug(client, auth_headers, db_session):
    headers = {**auth_headers, "Content-Type": "application/json"}
    created = await client.post(
        "/api/admin/posts",
        json={"slug": "redirect-old", "title": "Post", "content": "x", "published": True},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    post_id = created.json()["id"]
    renamed = await client.put(f"/api/admin/posts/{post_id}", json={"slug": "redirect-target"}, headers=headers)
    assert renamed.status_code == 200, renamed.text
    assert await resolve_slug_redirect(db_session, "post", "redirect-old") == "redirect-target"

    deleted = await client.delete(f"/api/admin/posts/{post_id}", headers=auth_headers)
    assert deleted.status_code == 204, deleted.text
    old = await client.get("/api/posts/redirect-old")
    assert old.status_code == 404
    assert "x-redirect-to" not in old.headers

    recreated = await client.post(
        "/api/admin/posts",
        json={"slug": "redirect-target", "title": "New Post", "content": "y", "published": True},
        headers=headers,
    )
    assert recreated.status_code == 201, recreated.text
    old_after = await client.get("/api/posts/redirect-old")
    assert old_after.status_code == 404
    assert "x-redirect-to" not in old_after.headers


async def test_deleting_series_and_page_removes_redirects_targeting_slug(client, auth_headers, db_session):
    headers = {**auth_headers, "Content-Type": "application/json"}
    series = await client.post("/api/series", json={"slug": "series-old", "title": "Series"}, headers=headers)
    assert series.status_code == 201, series.text
    series_id = series.json()["id"]
    assert (
        await client.put(f"/api/series/{series_id}", json={"slug": "series-target"}, headers=headers)
    ).status_code == 200
    assert (await client.delete(f"/api/series/{series_id}", headers=auth_headers)).status_code == 204
    assert await resolve_slug_redirect(db_session, "series", "series-old") is None

    page = await client.post(
        "/api/admin/pages",
        json={"slug": "page-old", "title": "Page", "content": "x", "published": True},
        headers=headers,
    )
    assert page.status_code == 201, page.text
    page_id = page.json()["id"]
    assert (
        await client.patch(f"/api/admin/pages/{page_id}", json={"slug": "page-target"}, headers=headers)
    ).status_code == 200
    assert (await client.delete(f"/api/admin/pages/{page_id}", headers=auth_headers)).status_code == 204
    assert await resolve_slug_redirect(db_session, "page", "page-old") is None


async def test_creating_entities_drops_stale_redirect_old_slugs(client, auth_headers, db_session):
    headers = {**auth_headers, "Content-Type": "application/json"}
    await record_slug_redirect(db_session, "page", "reuse-page", "old-page-target")
    await record_slug_redirect(db_session, "post", "reuse-post", "old-post-target")
    await record_slug_redirect(db_session, "series", "reuse-series", "old-series-target")
    await db_session.commit()

    assert (
        await client.post(
            "/api/admin/pages",
            json={"slug": "reuse-page", "title": "Page", "content": "x", "published": True},
            headers=headers,
        )
    ).status_code == 201
    assert (
        await client.post(
            "/api/admin/posts",
            json={"slug": "reuse-post", "title": "Post", "content": "x", "published": True},
            headers=headers,
        )
    ).status_code == 201
    assert (
        await client.post(
            "/api/series",
            json={"slug": "reuse-series", "title": "Series"},
            headers=headers,
        )
    ).status_code == 201

    assert await resolve_slug_redirect(db_session, "page", "reuse-page") is None
    assert await resolve_slug_redirect(db_session, "post", "reuse-post") is None
    assert await resolve_slug_redirect(db_session, "series", "reuse-series") is None
