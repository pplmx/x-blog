"""Personalized 'Recommended for you' contract tests.

GET /api/reader/me/recommendations returns public posts scored by the signed-in
reader's category/tag affinity (from reading history + bookmarks), excluding
posts they have already read or bookmarked, capped and stably ordered. Cold
start (no interests) yields an empty list; results are isolated per reader.
"""

from sqlalchemy import select

RECOMMEND = "/api/reader/me/recommendations"
HISTORY = "/api/reader/me/history"
BOOKMARKS = "/api/reader/me/bookmarks"


async def _register(client, email="rec@example.com", password="readerpass123"):
    return await client.post("/api/reader/register", json={"email": email, "password": password})


async def _token(client, email="rec@example.com"):
    return (await _register(client, email=email)).json()["access_token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


_slug_counter = 0


async def _category(db, name):
    from app.models import Category

    c = (await db.execute(select(Category).where(Category.name == name))).scalars().first()
    if not c:
        c = Category(name=name)
        db.add(c)
        await db.commit()
        await db.refresh(c)
    return c


async def _post(db, title, category=None, tags=(), published=True):
    from app.schemas import PostCreate
    from app.services.posts import create_post

    global _slug_counter
    _slug_counter += 1
    return await create_post(
        db,
        PostCreate(
            title=title,
            slug=f"rec-post-{_slug_counter}",
            content="# Hello\n\nWorld",
            category_id=category.id if category else None,
            tags=list(tags),
            published=published,
        ),
    )


async def _read(client, token, post_id):
    return await client.post(f"{HISTORY}/{post_id}", headers=_auth(token))


async def _bookmark(client, token, post_id):
    return await client.put(f"{BOOKMARKS}/{post_id}", headers=_auth(token))


async def _recs(client, token, **params):
    resp = await client.get(RECOMMEND, params=params, headers=_auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestAuthRequired:
    async def test_recommendations_require_reader_token(self, client):
        assert (await client.get(RECOMMEND)).status_code == 401

    async def test_admin_token_rejected(self, client, admin_token):
        resp = await client.get(RECOMMEND, headers={"Authorization": f"Bearer {admin_token}"})
        assert resp.status_code == 401


class TestRecommendations:
    async def test_cold_start_empty(self, client, db_session):
        token = await _token(client)
        await _post(db_session, "Any", category=await _category(db_session, "AI"))
        assert await _recs(client, token) == []

    async def test_category_affinity_excludes_read(self, client, db_session):
        token = await _token(client)
        ai = await _category(db_session, "AI")
        dev = await _category(db_session, "DevOps")
        a1 = await _post(db_session, "A1", category=ai)
        a2 = await _post(db_session, "A2", category=ai)
        b1 = await _post(db_session, "B1", category=dev)
        b2 = await _post(db_session, "B2", category=dev)
        await _read(client, token, a1.id)

        recs = await _recs(client, token)
        slugs = [r["slug"] for r in recs]
        # Only the same-category unread post is recommended.
        assert slugs == [a2.slug]
        assert a1.slug not in slugs  # excluded: already read
        assert b1.slug not in slugs and b2.slug not in slugs  # no affinity

    async def test_excludes_bookmarked_posts(self, client, db_session):
        token = await _token(client)
        ai = await _category(db_session, "AI")
        source = await _post(db_session, "Source", category=ai)
        candidate = await _post(db_session, "Candidate", category=ai)
        bookmarked = await _post(db_session, "Bookmarked", category=ai)
        await _read(client, token, source.id)
        await _bookmark(client, token, bookmarked.id)

        slugs = [r["slug"] for r in await _recs(client, token)]
        assert candidate.slug in slugs
        assert bookmarked.slug not in slugs  # excluded: already bookmarked

    async def test_tag_affinity(self, client, db_session):
        token = await _token(client)
        source = await _post(db_session, "Source", tags=["python"])
        other = await _post(db_session, "Other", tags=["python"])
        unrelated = await _post(db_session, "Unrelated", tags=["go"])
        await _read(client, token, source.id)

        slugs = [r["slug"] for r in await _recs(client, token)]
        assert other.slug in slugs
        assert unrelated.slug not in slugs
        assert source.slug not in slugs

    async def test_cap_and_order(self, client, db_session):
        token = await _token(client)
        ai = await _category(db_session, "AI")
        source = await _post(db_session, "Source", category=ai)
        posts = [await _post(db_session, f"C{i}", category=ai) for i in range(4)]
        await _read(client, token, source.id)

        recs = await _recs(client, token, limit=2)
        assert len(recs) == 2

        all_recs = await _recs(client, token)
        assert len(all_recs) == 4
        # Recency ordering (newest first), all same affinity.
        rev = [p.slug for p in reversed(posts)]
        assert [r["slug"] for r in all_recs] == rev

    async def test_candidate_scan_is_bounded(self, client, db_session):
        """The Python-side candidate pool is capped: an
        unbounded retrieve would materialize every public post per request.
        Shrinking the cap to 2 must limit recommendations to the two newest
        candidates even when older same-affinity posts exist."""
        from datetime import datetime, timedelta

        from app import repositories

        original = repositories.reading_history.CANDIDATE_SCAN_LIMIT
        repositories.reading_history.CANDIDATE_SCAN_LIMIT = 2
        try:
            token = await _token(client)
            ai = await _category(db_session, "AI")
            source = await _post(db_session, "Source", category=ai)
            posts = [await _post(db_session, f"Cap{i}", category=ai) for i in range(5)]
            await _read(client, token, source.id)

            # Make the created_at order explicit (recency is the cap's axis):
            # posts[0] oldest … posts[4] newest.
            base = datetime(2024, 9, 1)
            for i, p in enumerate(posts):
                p.created_at = base + timedelta(minutes=i)
            await db_session.commit()

            recs = await _recs(client, token)
            # Only the two most-recent candidates survive the capped scan — the
            # older same-affinity posts are beyond the window, proving the cap
            # binds rather than scanning the whole table.
            assert [r["slug"] for r in recs] == [posts[4].slug, posts[3].slug]
        finally:
            repositories.reading_history.CANDIDATE_SCAN_LIMIT = original

    async def test_candidate_scan_does_not_select_post_bodies(self, client, db_session, test_engine):
        from sqlalchemy import event

        token = await _token(client)
        ai = await _category(db_session, "AI")
        source = await _post(db_session, "Source", category=ai)
        for index in range(4):
            await _post(db_session, f"Cand{index}", category=ai)
        await _read(client, token, source.id)

        statements: list[str] = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            if statement.lstrip().lower().startswith("select"):
                statements.append(statement)

        event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
        try:
            recs = await _recs(client, token)
        finally:
            event.remove(test_engine.sync_engine, "before_cursor_execute", capture)

        assert recs
        full_post_selects = [
            statement
            for statement in statements
            if "from posts" in statement.lower() and "posts.content" in statement.lower()
        ]
        # Only the final top-N eager load may read content; the capped
        # candidate scan must stay on lightweight scoring columns.
        assert len(full_post_selects) == 1
        assert " limit " not in full_post_selects[0].lower()
        assert any(
            "from posts" in statement.lower()
            and "posts.content" not in statement.lower()
            and "posts.category_id" in statement.lower()
            for statement in statements
        )

    async def test_isolated_between_readers(self, client, db_session):
        ai = await _category(db_session, "AI")
        dev = await _category(db_session, "DevOps")
        a1 = await _post(db_session, "AI1", category=ai)
        a2 = await _post(db_session, "AI2", category=ai)
        d1 = await _post(db_session, "DEV1", category=dev)
        d2 = await _post(db_session, "DEV2", category=dev)

        t1 = await _token(client, email="rec1@example.com")
        t2 = await _token(client, email="rec2@example.com")
        await _read(client, t1, a1.id)
        await _read(client, t2, d1.id)

        assert [r["slug"] for r in await _recs(client, t1)] == [a2.slug]
        assert [r["slug"] for r in await _recs(client, t2)] == [d2.slug]
