"""Post series contract tests.

Cover the series surface end to end: admin CRUD, slug uniqueness, public
list/detail with ordered visible posts, draft/scheduled exclusion, series
assignment + reorder + clear via post create/update, cache invalidation on
series and post writes, and unlink-on-delete semantics.
"""


async def _create_series(client, auth_headers, title="Tutorial Series", slug="tutorial-series"):
    return await client.post(
        "/api/series",
        json={"title": title, "slug": slug, "description": "An ordered tutorial set"},
        headers=auth_headers,
    )


async def _create_post(
    client,
    auth_headers,
    title,
    slug,
    series_id=None,
    series_order=0,
    published=True,
    publish_at=None,
):
    payload = {
        "title": title,
        "slug": slug,
        "content": "# Hello",
        "published": published,
        "series_id": series_id,
        "series_order": series_order,
    }
    if publish_at is not None:
        payload["publish_at"] = publish_at
    return await client.post("/api/posts", json=payload, headers=auth_headers)


# --- Admin CRUD ----------------------------------------------------------


async def test_create_series(client, auth_headers):
    resp = await _create_series(client, auth_headers)
    assert resp.status_code == 201
    data = resp.json()
    assert data["title"] == "Tutorial Series"
    assert data["slug"] == "tutorial-series"
    assert data["description"] == "An ordered tutorial set"
    assert "id" in data


async def test_create_series_requires_auth(client):
    resp = await client.post("/api/series", json={"title": "X", "slug": "x", "description": None})
    assert resp.status_code == 401


async def test_create_series_whitespace_title_rejected_422(client, auth_headers):
    """SeriesCreate.title passed min_length=1 without stripping, so '   '
    stored a blank series that rendered as an empty card — same
    gap as PostBase.title/tag/category names class."""
    resp = await client.post(
        "/api/series",
        json={"title": "   ", "slug": "blank-series-title", "description": None},
        headers=auth_headers,
    )
    assert resp.status_code == 422, resp.text


async def test_create_series_duplicate_slug(client, auth_headers):
    await _create_series(client, auth_headers)
    resp = await _create_series(client, auth_headers)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "CONFLICT"


async def test_create_series_invalid_slug(client, auth_headers):
    resp = await client.post(
        "/api/series",
        json={"title": "Bad", "slug": "Bad Slug!", "description": None},
        headers=auth_headers,
    )
    assert resp.status_code == 422


async def test_update_series(client, auth_headers):
    series = (await _create_series(client, auth_headers)).json()
    resp = await client.put(
        f"/api/series/{series['id']}",
        json={"title": "Renamed", "slug": "renamed-series", "description": "new"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["title"] == "Renamed"
    assert data["slug"] == "renamed-series"
    # public list follows the rename
    resp = await client.get("/api/series")
    slogs = [s["slug"] for s in resp.json()]
    assert "renamed-series" in slogs and "tutorial-series" not in slogs


async def test_update_series_missing(client, auth_headers):
    resp = await client.put(
        "/api/series/9999",
        json={"title": "Nope", "slug": "nope", "description": None},
        headers=auth_headers,
    )
    assert resp.status_code == 404


# --- Public read paths ---------------------------------------------------


async def test_list_series(client, auth_headers):
    await _create_series(client, auth_headers)
    await _create_series(client, auth_headers, title="Another", slug="another-series")
    resp = await client.get("/api/series")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    for s in data:
        assert "post_count" in s
        assert isinstance(s["post_count"], int)
    assert {s["slug"] for s in data} == {"tutorial-series", "another-series"}


async def test_series_list_post_count_visible_only(client, auth_headers):
    series = (await _create_series(client, auth_headers)).json()
    await _create_post(client, auth_headers, "Pub", "pub", series["id"], 0)
    await _create_post(client, auth_headers, "Draft", "draft", series["id"], 1, published=False)
    data = (await client.get("/api/series")).json()
    match = next(s for s in data if s["slug"] == series["slug"])
    assert match["post_count"] == 1


async def test_get_series_not_found(client):
    assert (await client.get("/api/series/does-not-exist")).status_code == 404


async def test_series_detail_orders_published_posts(client, auth_headers):
    series = (await _create_series(client, auth_headers)).json()
    await _create_post(client, auth_headers, "Part 1", "part-1", series["id"], 0)
    await _create_post(client, auth_headers, "Part 3", "part-3", series["id"], 2)
    await _create_post(client, auth_headers, "Part 2", "part-2", series["id"], 1)
    data = (await client.get(f"/api/series/{series['slug']}")).json()
    assert [p["slug"] for p in data["posts"]] == ["part-1", "part-2", "part-3"]
    assert data["post_count"] == 3


async def test_series_detail_excludes_drafts_and_scheduled(client, auth_headers):
    series = (await _create_series(client, auth_headers)).json()
    await _create_post(client, auth_headers, "Pub", "pub", series["id"], 0)
    await _create_post(client, auth_headers, "Draft", "draft", series["id"], 1, published=False)
    await _create_post(
        client,
        auth_headers,
        "Future",
        "future",
        series["id"],
        2,
        publish_at="2099-01-01T00:00:00",
    )
    data = (await client.get(f"/api/series/{series['slug']}")).json()
    assert [p["slug"] for p in data["posts"]] == ["pub"]
    assert data["post_count"] == 1


# --- Series <-> Post wiring ----------------------------------------------


async def test_post_detail_includes_series(client, auth_headers):
    series = (await _create_series(client, auth_headers)).json()
    post = (await _create_post(client, auth_headers, "Part 1", "part-1", series["id"], 0)).json()
    detail = (await client.get(f"/api/posts/{post['slug']}")).json()
    assert detail["series"] == {
        "id": series["id"],
        "title": "Tutorial Series",
        "slug": "tutorial-series",
    }
    assert detail["series_order"] == 0


async def test_create_post_with_unknown_series_rejected(client, auth_headers):
    resp = await client.post(
        "/api/posts",
        json={
            "title": "X",
            "slug": "x",
            "content": "c",
            "published": True,
            "series_id": 9999,
            "series_order": 0,
        },
        headers=auth_headers,
    )
    assert resp.status_code == 400


async def test_clear_series_assignment_via_null(client, auth_headers):
    series = (await _create_series(client, auth_headers)).json()
    post = (await _create_post(client, auth_headers, "Part 1", "part-1", series["id"], 0)).json()
    resp = await client.put(
        f"/api/posts/{post['id']}",
        json={"series_id": None, "series_order": 0},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    detail = (await client.get(f"/api/posts/{post['slug']}")).json()
    assert detail["series"] is None
    # removing the only post empties the series detail
    assert (await client.get(f"/api/series/{series['slug']}")).status_code == 200


async def test_delete_series_unlinks_posts(client, auth_headers):
    series = (await _create_series(client, auth_headers)).json()
    post = (await _create_post(client, auth_headers, "Part 1", "part-1", series["id"], 0)).json()
    resp = await client.delete(f"/api/series/{series['id']}", headers=auth_headers)
    assert resp.status_code == 204
    detail = (await client.get(f"/api/posts/{post['slug']}")).json()
    assert detail["series"] is None


# --- Cache invalidation --------------------------------------------------


async def test_series_cache_invalidated_on_post_write(client, auth_headers):
    series = (await _create_series(client, auth_headers)).json()
    await _create_post(client, auth_headers, "Part 1", "part-1", series["id"], 0)
    first = (await client.get(f"/api/series/{series['slug']}")).json()
    assert [p["slug"] for p in first["posts"]] == ["part-1"]
    # add a post — the cached detail must drop
    await _create_post(client, auth_headers, "Part 2", "part-2", series["id"], 1)
    second = (await client.get(f"/api/series/{series['slug']}")).json()
    assert [p["slug"] for p in second["posts"]] == ["part-1", "part-2"]


async def test_series_cache_invalidated_on_series_update(client, auth_headers):
    series = (await _create_series(client, auth_headers)).json()
    await client.get(f"/api/series/{series['slug']}")  # warm cache
    await client.put(
        f"/api/series/{series['id']}",
        json={"title": "Renamed", "slug": "renamed-series", "description": "new"},
        headers=auth_headers,
    )
    resp = await client.get("/api/series/renamed-series")
    assert resp.status_code == 200
    assert resp.json()["title"] == "Renamed"
    # old slug is gone from both cache and DB
    assert (await client.get("/api/series/tutorial-series")).status_code == 404


async def test_series_cache_stays_warm_until_ttl_or_explicit_clear(client, auth_headers):
    """Counter bumps keep the short-TTL series cache warm (eventual counters).

    Pageviews used to invalidate the whole series cache on every bump, making
    the cache cold under normal traffic. The detail response is live; cached
    list/series projections may lag within TTL and refresh explicitly when the
    series cache is cleared (the TTL safety net does the same automatically).
    """
    from app.infra.cache import clear_series_cache

    series = (await _create_series(client, auth_headers)).json()
    post = (await _create_post(client, auth_headers, "Part 1", "part-1", series["id"], 0)).json()

    # Warm the series-detail cache with the pre-bump counters.
    first = (await client.get(f"/api/series/{series['slug']}")).json()
    assert first["posts"][0]["views"] == 0

    # Bump the post's view counter (public pageview endpoint).
    bumped = (await client.post(f"/api/posts/{post['id']}/view")).json()
    assert bumped["views"] == 1

    # Counter-only writes leave the cache warm.
    cached = (await client.get(f"/api/series/{series['slug']}")).json()
    assert cached["posts"][0]["views"] == 0

    # An explicit clear (or TTL expiry) recomputes the fresh counters.
    clear_series_cache()
    refreshed = (await client.get(f"/api/series/{series['slug']}")).json()
    assert refreshed["posts"][0]["views"] == 1


async def test_posts_list_has_no_series_n_plus_1(client, auth_headers, test_engine):
    """PostList serializes Post.series, but the list endpoints used to eager-load
    only category+tags — a plain lazy="select" (default) fired one
    ``SELECT ... FROM series WHERE series.id = ?`` per row, i.e. up to `limit`
    extra round-trips on every uncached list render (deep-dive N+1 finding)."""
    from sqlalchemy import event

    series = (await _create_series(client, auth_headers, "NplusOne Series", "nplusone-series")).json()
    for i in range(4):
        await _create_post(client, auth_headers, f"Series post {i}", f"npo-series-post-{i}", series["id"], i)
    await _create_post(client, auth_headers, "Standalone", "npo-standalone", published=True)

    statements = []

    def capture_statement(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(test_engine.sync_engine, "before_cursor_execute", capture_statement)
    try:
        response = await client.get("/api/posts")
    finally:
        event.remove(test_engine.sync_engine, "before_cursor_execute", capture_statement)

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 5
    # Every row carried a serialized `series` key, proving PostList.series was
    # read for each post — so any per-row lazy SELECT would have appeared.
    assert all("series" in item for item in items)

    # A lazy per-post load renders as a standalone `FROM series ... WHERE
    # series.id = ?`; the eager fix folds it into the main query as a LEFT
    # OUTER JOIN instead, so no such statement may be issued.
    lazy_series = [s for s in statements if "from series" in s.lower() and "where series.id" in s.lower()]
    assert lazy_series == []
