"""Reader self-service account deletion tests.

Deleting an account requires the current password, removes the reader's
cloud bookmarks/thread subscriptions, anonymizes their past comments
(identity detached, discussion kept public) and makes the account unusable.
"""

from sqlalchemy import func, select

from app import models
from app.auth import ReaderAccount
from app.repositories.comments import approve_comment
from app.schemas import PostCreate
from app.services.posts import create_post

PASSWORD = "readerpass123"


async def _seed(client, db_session, tag):
    post = await create_post(
        db_session,
        PostCreate(title="Acct Post", slug=f"acct-{tag}", content="# Hi", published=True),
    )
    email = f"acct-{tag}@example.com"
    reg = await client.post(
        "/api/reader/register",
        json={"email": email, "password": PASSWORD, "display_name": "Acct User"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    reader_id = reg.json()["reader"]["id"]
    headers = {"Authorization": f"Bearer {token}"}

    created = await client.post(
        f"/api/comments/post/{post.id}",
        json={"nickname": "x", "email": "x@x.com", "content": "account comment"},
        headers=headers,
    )
    comment_id = created.json()["id"]
    await approve_comment(db_session, comment_id, approved=True)  # publicly visible

    # Seed private account data directly.
    db_session.add(models.ReaderBookmark(reader_id=reader_id, post_id=post.id))
    db_session.add(models.CommentSubscription(reader_id=reader_id, post_id=post.id))
    # Follows / folders / history / prefs — the rows the old delete leaked
    # (backend deep-dive: they lingered pointing at the deleted reader_id and
    # could be inherited by a recycled SQLite rowid).
    cat = models.Category(name=f"Cat{tag}")
    tg = models.Tag(name=f"Tag{tag}")
    series = models.Series(title=f"Series{tag}", slug=f"series-{tag}")
    db_session.add_all([cat, tg, series])
    await db_session.flush()
    db_session.add(models.CategoryFollow(reader_id=reader_id, category_id=cat.id))
    db_session.add(models.TagFollow(reader_id=reader_id, tag_id=tg.id))
    db_session.add(models.SeriesFollow(reader_id=reader_id, series_id=series.id))
    db_session.add(models.BookmarkFolder(reader_id=reader_id, name=f"Folder{tag}"))
    db_session.add(models.ReadingHistory(reader_id=reader_id, post_id=post.id))
    db_session.add(models.ReaderNotificationPref(reader_id=reader_id))
    await db_session.commit()
    return post, email, reader_id, comment_id, headers


class TestDeleteAccount:
    async def test_wrong_password_401(self, client, db_session):
        _post, _email, _rid, _cid, headers = await _seed(client, db_session, "wrongpw")
        resp = await client.request(
            "DELETE", "/api/reader/me/account", json={"password": "not-the-password"}, headers=headers
        )
        assert resp.status_code == 401

    async def test_requires_reader_token(self, client, db_session):
        resp = await client.request("DELETE", "/api/reader/me/account", json={"password": PASSWORD})
        assert resp.status_code == 401

    async def test_deletes_account_and_anonymizes_comments(self, client, db_session):
        post, email, reader_id, comment_id, headers = await _seed(client, db_session, "delete1")

        resp = await client.request("DELETE", "/api/reader/me/account", json={"password": PASSWORD}, headers=headers)
        assert resp.status_code == 204, resp.text

        # Account is gone; the reader can no longer log in.
        assert await db_session.get(ReaderAccount, reader_id) is None
        login = await client.post("/api/reader/login", json={"email": email, "password": PASSWORD})
        assert login.status_code == 401

        # The comment is still public/approved but its identity is detached.
        listed = (await client.get(f"/api/comments/post/{post.id}")).json()["items"]
        item = next(c for c in listed if c["id"] == comment_id)
        assert item["reader"] is None
        assert item["content"] == "account comment"
        row = await db_session.get(models.Comment, comment_id)
        assert row is not None
        assert row.reader_id is None
        assert row.nickname == "Acct User"

        # Cloud bookmarks + thread subscriptions are removed.
        assert (
            await db_session.execute(
                select(func.count())
                .select_from(models.ReaderBookmark)
                .where(models.ReaderBookmark.reader_id == reader_id)
            )
        ).scalar_one() == 0
        assert (
            await db_session.execute(
                select(func.count())
                .select_from(models.CommentSubscription)
                .where(models.CommentSubscription.reader_id == reader_id)
            )
        ).scalar_one() == 0
        # Follows / folders / history / notification-prefs are removed too —
        # the old delete leaked them (stale rows that data-leak to a future
        # account reusing the id on SQLite).
        for model in (
            models.CategoryFollow,
            models.TagFollow,
            models.SeriesFollow,
            models.BookmarkFolder,
            models.ReadingHistory,
            models.ReaderNotificationPref,
        ):
            remaining = (
                await db_session.execute(select(func.count()).select_from(model).where(model.reader_id == reader_id))
            ).scalar_one()
            assert remaining == 0, f"{model.__name__} left {remaining} orphan row(s)"
