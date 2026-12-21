"""Admin author-avatar contract tests.

The face half of the writer identity surface: a superuser uploads/removes a
public profile picture for an admin User (the same admin/users screen that
sets pen name + bio), stored in static/avatars with the reader-avatar
validation pipeline (image_validation shared), and the public author surface
(author brief, authors index, archive envelope) carries the /static URL so a
reader sees the writer's face on bylines, cards and the archive header.

No-oracle posture preserved: the login username never appears in any public
payload; a username-only admin still 404s with no avatar to leak; only
superusers can upload/remove (the same gate as PATCH /users/{id}).
"""

import json
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app.services import admin as admin_module

AVATAR_API = "/api/admin/users/{user_id}/avatar"
PASSWORD = "adminpass123"

pytestmark = pytest.mark.usefixtures("isolated_admin_avatar_dir")


@pytest.fixture()
def isolated_admin_avatar_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    # Redirect writer-avatar writes into the test's tmp dir so the real
    # static/avatars/ never accumulates test files (same isolation the
    # reader-avatar suite uses). Returned so tests can assert file cleanup.
    avatar_dir = tmp_path / "avatars"
    monkeypatch.setattr(admin_module, "AUTHOR_AVATAR_DIR", avatar_dir)
    return avatar_dir


def _image_bytes(image_format: str) -> bytes:
    """Return a tiny, genuinely decodable image of the given format (Pillow)."""
    buf = BytesIO()
    Image.new("RGB", (2, 2), (200, 30, 30)).save(buf, format=image_format)
    return buf.getvalue()


PNG_BYTES = _image_bytes("PNG")


def _admin_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _login(client, username: str, password: str) -> str:
    r = await client.post("/api/admin/login", data={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


async def test_upload_sets_avatar_url_and_public_brief(client, admin_token, admin_user):
    token = _admin_headers(admin_token)
    # Pen name first: the avatar is the face OF a public pen-named writer.
    r = await client.patch(f"/api/admin/users/{admin_user.id}", headers=token, json={"display_name": "Avatar Writer"})
    assert r.status_code == 200, r.text

    resp = await client.post(
        AVATAR_API.format(user_id=admin_user.id),
        headers=token,
        files={"file": ("avatar.png", PNG_BYTES, "image/png")},
    )
    assert resp.status_code == 200, resp.text
    avatar_url = resp.json()["avatar_url"]
    assert avatar_url.startswith("/static/avatars/")

    # The public author brief carries the face: on the index row and the
    # archive envelope — the username still never leaks.
    row = (await client.get("/api/authors")).json()
    by_name = {r["display_name"]: r for r in row}
    assert by_name["Avatar Writer"]["avatar_url"] == avatar_url
    envelope = (await client.get(f"/api/authors/{admin_user.id}/posts")).json()
    assert envelope["author"]["avatar_url"] == avatar_url
    assert "username" not in json.dumps([row, envelope])


async def test_upload_rejects_fake_and_wrong_type(client, admin_token, admin_user):
    token = _admin_headers(admin_token)
    # Not an image at all.
    r = await client.post(
        AVATAR_API.format(user_id=admin_user.id),
        headers=token,
        files={"file": ("fake.png", b"not-really-an-image", "image/png")},
    )
    assert r.status_code == 400
    # A valid image declared as text.
    r = await client.post(
        AVATAR_API.format(user_id=admin_user.id),
        headers=token,
        files={"file": ("a.png", PNG_BYTES, "text/plain")},
    )
    assert r.status_code == 400


async def test_upload_removes_replaced_file(client, admin_token, admin_user, isolated_admin_avatar_dir: Path):
    token = _admin_headers(admin_token)
    first = (
        await client.post(
            AVATAR_API.format(user_id=admin_user.id),
            headers=token,
            files={"file": ("a.png", PNG_BYTES, "image/png")},
        )
    ).json()["avatar_url"]
    assert (isolated_admin_avatar_dir / first.rsplit("/", 1)[-1]).exists()

    second = (
        await client.post(
            AVATAR_API.format(user_id=admin_user.id),
            headers=token,
            files={"file": ("b.png", PNG_BYTES, "image/png")},
        )
    ).json()["avatar_url"]
    # The replaced file is cleaned up; only the new one remains on disk.
    assert not (isolated_admin_avatar_dir / first.rsplit("/", 1)[-1]).exists()
    assert (isolated_admin_avatar_dir / second.rsplit("/", 1)[-1]).exists()


async def test_remove_clears_avatar_and_deletes_file(client, admin_token, admin_user, isolated_admin_avatar_dir):
    token = _admin_headers(admin_token)
    upload = (
        await client.post(
            AVATAR_API.format(user_id=admin_user.id),
            headers=token,
            files={"file": ("a.png", PNG_BYTES, "image/png")},
        )
    ).json()
    name = upload["avatar_url"].rsplit("/", 1)[-1]
    assert (isolated_admin_avatar_dir / name).exists()

    r = await client.delete(AVATAR_API.format(user_id=admin_user.id), headers=token)
    assert r.status_code == 200
    assert r.json()["avatar_url"] is None
    assert not (isolated_admin_avatar_dir / name).exists()

    # Removing again is a no-op, not an error.
    r = await client.delete(AVATAR_API.format(user_id=admin_user.id), headers=token)
    assert r.status_code == 200


async def test_avatar_writes_invalidate_public_caches(client, admin_token, admin_user, monkeypatch):
    """Avatar upload/remove changes AuthorBrief.avatar_url rendered from cached
    objects (post bylines, series detail, feeds) — both writes must clear the
    public caches, not wait out the TTL."""
    from app.infra.cache import posts_list_cache

    calls = []
    monkeypatch.setattr(admin_module, "clear_posts_list_cache", lambda: calls.append(1))
    token = _admin_headers(admin_token)
    posts_list_cache[("seed",)] = {"items": []}

    r = await client.post(
        AVATAR_API.format(user_id=admin_user.id),
        headers=token,
        files={"file": ("a.png", PNG_BYTES, "image/png")},
    )
    assert r.status_code == 200, r.text
    assert calls, "avatar upload must clear the posts-list/feeds caches"

    r = await client.delete(AVATAR_API.format(user_id=admin_user.id), headers=token)
    assert r.status_code == 200, r.text
    assert len(calls) >= 2, "avatar remove must clear the public caches too"


async def test_avatar_endpoints_superuser_only_and_404_unknown(
    client, db_session, admin_token, isolated_admin_avatar_dir: Path
):
    from uuid import uuid4

    editor = admin_module.auth.User(
        username=f"u{uuid4().hex[:6]}",
        password=admin_module.auth.get_password_hash("editorpass123"),
        role="editor",
        is_superuser=False,
    )
    db_session.add(editor)
    await db_session.flush()
    editor_token = await _login(client, editor.username, "editorpass123")

    # Editors cannot manage users: avatar upload is superuser-only.
    r = await client.post(
        AVATAR_API.format(user_id=editor.id),
        headers=_admin_headers(editor_token),
        files={"file": ("a.png", PNG_BYTES, "image/png")},
    )
    assert r.status_code == 403
    # Unknown user -> 404, and no file is orphaned in the avatar dir (the
    # target is resolved before anything is written to disk).
    r = await client.post(
        AVATAR_API.format(user_id=999999),
        headers=_admin_headers(admin_token),
        files={"file": ("a.png", PNG_BYTES, "image/png")},
    )
    assert r.status_code == 404
    # No file was written: the dir either doesn't exist yet (no upload ever
    # created it) or is empty — either way no orphaned avatar.
    assert not isolated_admin_avatar_dir.exists() or list(isolated_admin_avatar_dir.iterdir()) == []


async def test_deleting_user_removes_author_avatar_file(
    client, db_session, admin_token, isolated_admin_avatar_dir: Path
):
    from app.auth import User, get_password_hash

    target = User(
        username="avatar_delete",
        password=get_password_hash("pass"),
        display_name="Avatar Delete",
    )
    db_session.add(target)
    await db_session.flush()
    avatar_name = "aabbccdd-1122-3344-5566-778899aabbcc.png"
    isolated_admin_avatar_dir.mkdir(parents=True, exist_ok=True)
    avatar_file = isolated_admin_avatar_dir / avatar_name
    avatar_file.write_bytes(PNG_BYTES)
    target.avatar_url = f"/static/avatars/{avatar_name}"
    await db_session.commit()

    response = await client.delete(
        f"/api/admin/users/{target.id}",
        headers=_admin_headers(admin_token),
    )
    assert response.status_code == 204
    assert not avatar_file.exists()


async def test_avatar_writer_needs_pen_name_absent_from_public_surface(client, admin_token, admin_user):
    # An admin with a pen name gets a public face; the avatar_url never leaks
    # the username, and the admin listing (superuser view) still carries it.
    token = _admin_headers(admin_token)
    await client.patch(f"/api/admin/users/{admin_user.id}", headers=token, json={"display_name": "Face Writer"})
    await client.post(
        AVATAR_API.format(user_id=admin_user.id),
        headers=token,
        files={"file": ("a.png", PNG_BYTES, "image/png")},
    )
    me = next(u for u in (await client.get("/api/admin/users", headers=token)).json() if u["id"] == admin_user.id)
    assert me["avatar_url"] is not None
