"""Reader self-service account deletion.

A signed-in reader can permanently delete their own account from the API
(``DELETE /api/reader/me/account``) after confirming their current password. The
deletion must be total — every reader-scoped row disappears (follows across
all three kinds, bookmarks + folders, reading history, notification rows and
prefs, push subscriptions, comment subscriptions, avatar file) — while the
reader's *comments* are anonymized rather than deleted: a signed-in reader's
name/identity is unlinked (reader_id → NULL, an additive nullable column) but
the discussion itself stays on the post, exactly like an
anonymous comment. Old tokens stop working (the account row is gone).
"""

from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.auth import ReaderAccount
from app.models import (
    AuthorFollow,
    BookmarkFolder,
    CategoryFollow,
    Comment,
    CommentSubscription,
    Post,
    PushSubscription,
    ReaderBlock,
    ReaderBookmark,
    ReaderFollow,
    ReaderHighlight,
    ReaderNotification,
    ReaderNotificationPref,
    ReaderPostLike,
    ReadingHistory,
    SeriesFollow,
    TagFollow,
)

DELETE_URL = "/api/reader/me/account"
REGISTER_URL = "/api/reader/register"
PASSWORD = "readerpass123"

pytestmark = pytest.mark.usefixtures("isolated_avatar_dir")


@pytest.fixture()
def isolated_avatar_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from app.routers import reader_account as reader_module

    monkeypatch.setattr(reader_module, "AVATAR_DIR", tmp_path / "avatars")


async def _register(client, tag="delete"):
    email = f"delete-{tag}@example.com"
    reg = await client.post(
        REGISTER_URL,
        json={"email": email, "password": PASSWORD, "display_name": "Delete Me"},
    )
    assert reg.status_code == 201, reg.text
    token = reg.json()["access_token"]
    return email, {"Authorization": f"Bearer {token}"}, token


async def _seed_side_data(db, reader_id: int, post_id: int):
    """Populate one row in every reader-scoped table (and a comment + avatar)."""
    db.add(CategoryFollow(reader_id=reader_id, category_id=1))
    db.add(TagFollow(reader_id=reader_id, tag_id=1))
    db.add(SeriesFollow(reader_id=reader_id, series_id=1))
    db.add(AuthorFollow(reader_id=reader_id, author_id=1))
    folder = BookmarkFolder(reader_id=reader_id, name="Saved")
    db.add(folder)
    await db.flush()
    db.add(ReaderBookmark(reader_id=reader_id, post_id=post_id, folder_id=folder.id))
    db.add(ReaderPostLike(reader_id=reader_id, post_id=post_id))
    db.add(ReaderHighlight(reader_id=reader_id, post_id=post_id, text="saved passage"))
    db.add(ReaderFollow(reader_id=reader_id, followed_id=99))
    # A row where ANOTHER reader follows the deleted one (the followed_id
    # direction): must also be reaped, else a recycled id (SQLite no
    # AUTOINCREMENT) would graft a stranger onto another reader's follow list.
    db.add(ReaderFollow(reader_id=99, followed_id=reader_id))
    db.add(ReaderBlock(blocker_id=reader_id, blocked_id=99))
    db.add(ReaderBlock(blocker_id=99, blocked_id=reader_id))
    db.add(ReadingHistory(reader_id=reader_id, post_id=post_id))
    db.add(CommentSubscription(reader_id=reader_id, post_id=post_id))
    db.add(
        ReaderNotification(
            reader_id=reader_id,
            kind="new_post",
            title="A new post",
            body="body",
            url=f"/posts/{post_id}",
        )
    )
    db.add(ReaderNotificationPref(reader_id=reader_id, new_post=True, reply=True, thread_comment=True))
    db.add(
        PushSubscription(
            endpoint="https://push.example/delete-test",
            p256dh="p256",
            auth="auth",
            reader_id=reader_id,
        )
    )
    db.add(Comment(post_id=post_id, nickname="Delete Me", content="keep me", reader_id=reader_id))
    await db.flush()


async def _reader_comment(db, reader_id: int, post_id: int) -> int:
    comment = Comment(post_id=post_id, nickname="Delete Me", content="keep me too", reader_id=reader_id)
    db.add(comment)
    await db.flush()
    return comment.id


async def _count(db, model):
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _delete(client, headers, password=PASSWORD):
    """DELETE /api/reader/me with the current-password body (TestClient.delete
    has no `json` — httpx only bodies POST/PUT/PATCH — so use request())."""
    return await client.request("DELETE", DELETE_URL, json={"password": password}, headers=headers)


async def test_delete_requires_auth(client):
    resp = await _delete(client, {})
    assert resp.status_code == 401


async def test_delete_rejects_wrong_password_and_keeps_account(client, db_session):
    email, headers, _ = await _register(client, tag="wrongpw")
    resp = await _delete(client, headers, password="not-the-password")
    assert resp.status_code == 401
    # The account survives a failed attempt.
    assert (await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == email))).scalar_one()


async def test_delete_totally_removes_the_reader_and_anonymizes_comments(client, db_session, monkeypatch):
    from app.repositories import reader as reader_repo
    from app.routers import reader_account as reader_module

    email, headers, _ = await _register(client, tag="happy")
    reader_id = (await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == email))).scalar_one().id
    post = Post(title="p", slug="slug-delete", content="c", published=True, likes=3)
    db_session.add(post)
    await db_session.flush()
    underflow_post = Post(title="underflow", slug="slug-delete-underflow", content="c", published=True, likes=0)
    db_session.add(underflow_post)
    await db_session.flush()
    # A second commenter ensures anonymization targets only this reader.
    other = Comment(post_id=post.id, nickname="Other", content="different", reader_id=99)
    db_session.add(other)
    await _seed_side_data(db_session, reader_id, post.id)
    db_session.add(ReaderPostLike(reader_id=reader_id, post_id=underflow_post.id))
    comment_id = await _reader_comment(db_session, reader_id, post.id)
    # Give the reader an avatar file that must be reaped. The name matches the
    # avatar shape ({uuid}.ext) so _delete_avatar_file's path guard lets it.
    avatar_name = "aabbccdd-1122-3344-5566-778899aabbcc.png"
    (reader_module.AVATAR_DIR / avatar_name).parent.mkdir(parents=True, exist_ok=True)
    avatar_file = reader_module.AVATAR_DIR / avatar_name
    avatar_file.write_bytes(b"fake-image")
    reader = (await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == email))).scalar_one()
    reader.avatar_url = f"/static/avatars/{avatar_name}"
    await db_session.commit()
    cache_clears: list[bool] = []
    monkeypatch.setattr(reader_repo, "clear_counter_caches", lambda: cache_clears.append(True))

    resp = await _delete(client, headers)
    assert resp.status_code == 204
    assert cache_clears == [True]
    await db_session.refresh(post)
    await db_session.refresh(underflow_post)
    assert post.likes == 2
    assert underflow_post.likes == 0

    # The account is gone; the token no longer works.
    assert (
        await db_session.execute(select(ReaderAccount).where(ReaderAccount.email == email))
    ).scalar_one_or_none() is None
    me = await client.get("/api/reader/me", headers=headers)
    assert me.status_code == 401

    # Every reader-scoped row is removed — including the tables the original
    # deletion deep-dive missed (post likes, author follows, reader follows and
    # blocks in both directions), so a recycled id can't leak data or graft a
    # relationship onto a future account (SQLite, no AUTOINCREMENT).
    for model in (
        CategoryFollow,
        TagFollow,
        SeriesFollow,
        AuthorFollow,
        BookmarkFolder,
        ReaderBookmark,
        ReaderPostLike,
        ReaderFollow,
        ReaderBlock,
        ReadingHistory,
        CommentSubscription,
        ReaderNotification,
        ReaderNotificationPref,
        ReaderHighlight,
        PushSubscription,
    ):
        assert await _count(db_session, model) == 0, f"leftover {model.__name__} rows"

    # Comments are anonymized, not deleted: the discussion stays, only the
    # reader linkage goes away — and unrelated commenters are untouched.
    deleted_comment = await db_session.get(Comment, comment_id)
    assert deleted_comment is not None
    assert deleted_comment.reader_id is None
    assert deleted_comment.content == "keep me too"
    assert await db_session.get(Comment, other.id) is not None
    assert (await db_session.get(Comment, other.id)).reader_id == 99

    # The avatar file was reaped.
    assert not avatar_file.exists()


async def test_deleted_reader_token_does_not_authenticate_as_new_recycled_id(client):
    """A hard-deleted account's JWT must not revive against a new account that
    reuses its row id (SQLite allocates a fresh rowid without AUTOINCREMENT)."""
    _, headers, _ = await _register(client, tag="reuse-old")
    assert (await _delete(client, headers)).status_code == 204
    await _register(client, tag="reuse-new")
    assert (await client.get("/api/reader/me", headers=headers)).status_code == 401


async def test_delete_is_idempotent_per_token_invalidation(client):
    """A second DELETE with the now-deleted account's JWT is rejected."""
    _, headers, _ = await _register(client, tag="twice")
    assert (await _delete(client, headers)).status_code == 204
    assert (await _delete(client, headers)).status_code == 401
