"""Public reader profile endpoint tests.

A reader's display name on a comment is a verified identity; the profile page
turns it into a linkable public homepage: GET /api/readers/{id} returns the
reader's display_name, join date and their approved comments on
publicly-visible posts. Covers 404 for unknown ids, no-email (PII), only
approved comments, only public posts (drafts/scheduled excluded), pagination,
and the idempotent profile shape even with zero comments.
"""

from sqlalchemy import select

from app.auth import ReaderAccount
from app.repositories.comments import approve_comment

PROFILE = "/api/readers/{rid}"
_n = 0


async def _register(client, email="profile@example.com", password="readerpass123"):
    return await client.post("/api/reader/register", json={"email": email, "password": password})


async def _token(client, email="profile@example.com"):
    return (await _register(client, email=email)).json()["access_token"]


async def _create_post(client, auth_headers, slug, published=True):
    global _n
    _n += 1
    body = {"title": f"Profile Post {slug}", "slug": f"{slug}-{_n}", "content": "content", "published": published}
    resp = await client.post("/api/posts", json=body, headers=auth_headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _approved_comment(client, db_session, post_id, token, content):
    c = await client.post(
        f"/api/comments/post/{post_id}",
        json={"nickname": "anonymous-placeholder", "email": "reader@example.com", "content": content},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert c.status_code == 201, c.text
    cid = c.json()["id"]
    await approve_comment(db_session, cid, approved=True)
    return c.json()


async def _reader_db(db_session, reader_id):
    return await db_session.get(ReaderAccount, reader_id)


class TestReaderProfile:
    async def test_unknown_reader_404(self, client):
        assert (await client.get(PROFILE.format(rid=999_999))).status_code == 404

    async def test_profile_has_no_email(self, client, auth_headers, db_session):
        await _register(client)
        reader = (
            await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == "profile@example.com"))
        ).scalar_one_or_none()
        resp = await client.get(PROFILE.format(rid=reader.id))
        assert resp.status_code == 200
        body = resp.json()["profile"]
        assert body["display_name"] is None or isinstance(body["display_name"], str)
        assert "email" not in body
        assert "last_login_at" not in body

    async def test_profile_query_never_selects_account_secrets(self, client, db_session, test_engine):
        from sqlalchemy import event as _event

        await _register(client, email="secrets@example.com")
        reader = (
            await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == "secrets@example.com"))
        ).scalar_one_or_none()
        statements: list[str] = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(str(statement))

        _event.listen(test_engine.sync_engine, "before_cursor_execute", capture)
        try:
            resp = await client.get(PROFILE.format(rid=reader.id))
        finally:
            _event.remove(test_engine.sync_engine, "before_cursor_execute", capture)

        assert resp.status_code == 200, resp.text
        account_selects = [s for s in statements if "FROM reader_accounts" in s]
        assert account_selects
        for forbidden in ("reader_accounts.email", "reader_accounts.password", "two_factor", "token_version"):
            assert all(forbidden not in s for s in account_selects), account_selects

    async def test_lists_approved_comments_on_public_posts(self, client, auth_headers, db_session):
        token = await _token(client, email="c1@example.com")
        reader = (
            await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == "c1@example.com"))
        ).scalar_one_or_none()
        post = await _create_post(client, auth_headers, "pub")
        await _approved_comment(client, db_session, post["id"], token, "hello from reader")
        await _approved_comment(client, db_session, post["id"], token, "second comment")

        resp = await client.get(PROFILE.format(rid=reader.id))
        assert resp.status_code == 200
        body = resp.json()
        assert body["profile"]["id"] == reader.id
        assert body["pagination"]["total"] == 2
        contents = [i["content"] for i in body["items"]]
        assert "second comment" in contents and "hello from reader" in contents
        # Serialized as CommentPublic (no email / no ip_address on public rows).
        assert "email" not in body["items"][0]
        assert "ip_address" not in body["items"][0]

    async def test_excludes_unapproved_comments(self, client, auth_headers, db_session):
        token = await _token(client, email="c2@example.com")
        reader = (
            await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == "c2@example.com"))
        ).scalar_one_or_none()
        post = await _create_post(client, auth_headers, "mod")
        await _approved_comment(client, db_session, post["id"], token, "ok")
        # A pending comment must not appear.
        pending = await client.post(
            f"/api/comments/post/{post['id']}",
            json={"nickname": "n", "email": "e@example.com", "content": "pending one"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert pending.status_code == 201
        # (not approved)

        body = (await client.get(PROFILE.format(rid=reader.id))).json()
        assert body["pagination"]["total"] == 1
        assert [i["content"] for i in body["items"]] == ["ok"]

    async def test_excludes_comments_on_drafts(self, client, auth_headers, db_session):
        await _register(client, email="c3@example.com")
        reader = (
            await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == "c3@example.com"))
        ).scalar_one_or_none()
        draft = await _create_post(client, auth_headers, "draft", published=False)
        # Comments on a draft are rejected at create (post not publicly visible) —
        # write directly to the DB to prove the profile gate also drops drafts.
        from app import schemas
        from app.repositories.comments import create_comment

        created = await create_comment(
            db_session,
            draft["id"],
            schemas.CommentCreate(nickname="n", email="e@example.com", content="on draft", parent_id=None),
            "127.0.0.1",
            reader=await _reader_db(db_session, reader.id),
        )
        await approve_comment(db_session, created.id, approved=True)
        await db_session.flush()

        body = (await client.get(PROFILE.format(rid=reader.id))).json()
        assert body["pagination"]["total"] == 0

    async def test_pagination_window(self, client, auth_headers, db_session):
        token = await _token(client, email="c4@example.com")
        reader = (
            await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == "c4@example.com"))
        ).scalar_one_or_none()
        post = await _create_post(client, auth_headers, "many")
        for i in range(5):
            await _approved_comment(client, db_session, post["id"], token, f"comment {i}")

        body = (await client.get(PROFILE.format(rid=reader.id), params={"limit": 2})).json()
        assert len(body["items"]) == 2
        assert body["pagination"] == {"total": 5, "page": 1, "limit": 2, "total_pages": 3}
        # page 2 must be disjoint from page 1
        page2 = (await client.get(PROFILE.format(rid=reader.id), params={"limit": 2, "page": 2})).json()
        ids1 = {i["id"] for i in body["items"]}
        ids2 = {i["id"] for i in page2["items"]}
        assert ids1.isdisjoint(ids2)

    async def test_empty_profile_is_a_valid_200(self, client, auth_headers, db_session):
        await _token(client, email="empty@example.com")
        reader = (
            await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == "empty@example.com"))
        ).scalar_one_or_none()
        resp = await client.get(PROFILE.format(rid=reader.id))
        assert resp.status_code == 200
        body = resp.json()
        assert body["profile"]["id"] == reader.id
        assert body["items"] == []
        assert body["pagination"]["total"] == 0


SUGGEST = "/api/readers/suggest"


async def _register_named(client, name, email):
    resp = await client.post(
        "/api/reader/register",
        json={"email": email, "password": "readerpass123", "display_name": name},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["reader"]["id"]


class TestMentionSuggest:
    """GET /api/readers/suggest — the '@'-mention picker's public reader
    suggestions."""

    async def test_empty_query_returns_named_active_readers_without_email(self, client, db_session):
        rid = await _register_named(client, "Riki", "suggest-a@example.com")
        await _register_named(client, "Bob", "suggest-b@example.com")
        body = (await client.get(SUGGEST)).json()
        names = {s["display_name"] for s in body}
        assert names == {"Riki", "Bob"}
        assert all("email" not in s for s in body)
        assert {s["id"] for s in body} >= {rid}

    async def test_query_filters_display_name_substring_case_insensitive(self, client):
        await _register_named(client, "Riki", "suggest-c@example.com")
        await _register_named(client, "Rikito", "suggest-d@example.com")
        await _register_named(client, "Bob", "suggest-e@example.com")
        body = (await client.get(SUGGEST, params={"query": "rik"})).json()
        names = {s["display_name"] for s in body}
        assert names == {"Riki", "Rikito"}
        assert "Bob" not in names

    async def test_prefix_matches_rank_first(self, client, auth_headers):
        await _register_named(client, "Naria", "suggest-prefix-1@example.com")
        await _register_named(client, "Aria", "suggest-prefix-2@example.com")
        body = (await client.get(SUGGEST, params={"query": "aria"})).json()
        # query 'aria' is a prefix of 'Aria' (rank 0) but only a substring of
        # 'Naria' (rank 1) — the picker must put the prefix match first.
        assert [s["display_name"] for s in body] == ["Aria", "Naria"]

    async def test_inactive_reader_excluded(self, client, db_session):
        rid = await _register_named(client, "Ghost", "suggest-ghost@example.com")
        reader = await db_session.get(ReaderAccount, rid)
        reader.is_active = False
        await db_session.commit()
        body = (await client.get(SUGGEST)).json()
        assert all(s["display_name"] != "Ghost" for s in body)

    async def test_reader_without_display_name_excluded(self, client, db_session):
        # register without display_name -> the reader account exists but is anonymous.
        token = await _token(client, email="suggest-nameless@example.com")
        assert token  # registration succeeded
        readers = (
            (
                await db_session.execute(
                    select(ReaderAccount).where(ReaderAccount.email == "suggest-nameless@example.com")
                )
            )
            .scalars()
            .all()
        )
        assert readers and readers[0].display_name is None
        body = (await client.get(SUGGEST)).json()
        assert all(s["display_name"] not in (None, "") for s in body)

    async def test_like_wildcards_are_escaped(self, client, auth_headers):
        await _register_named(client, "Percent", "suggest-p@example.com")
        # '%' must match no reader literally named '%' rather than everything.
        assert (await client.get(SUGGEST, params={"query": "%"})).json() == []
        assert (await client.get(SUGGEST, params={"query": "_"})).json() == []

    async def test_results_are_bounded(self, client, auth_headers):
        for i in range(12):
            await _register_named(client, f"ManyReader{i}", f"suggest-many-{i}@example.com")
        body = (await client.get(SUGGEST, params={"query": "Many"})).json()
        # 'i' single digit keeps the sweep bounded... 12 names match; assert a
        # hard ceiling so a broad picker query cannot dump the reader table.
        assert 1 <= len(body) <= 8
