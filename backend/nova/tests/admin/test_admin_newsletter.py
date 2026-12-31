"""Admin newsletter-subscriber management contract tests.

 shipped the guest newsletter (subscribe / confirm / unsubscribe +
new-post fan-out) but with no operator surface: an admin cannot see who is on
the list, how many are confirmed vs pending, or remove an address. That is a
real gap — a newsletter with no management is operationally broken (an address
subscribed by someone else, a dead mailbox, a subscriber asking to be removed
who lost their token). adds the admin surface.

Key properties:
- GET /api/admin/newsletter/subscribers requires an admin tier (401 anonymous,
  403 for an authenticated non-admin role); returns a paginated list (email,
  confirmed status, timestamps) with a confirmed/pending filter + literal
  case-insensitive email search (LIKE wildcards escaped) in a deterministic
  (created_at, id) descending order;
- DELETE /api/admin/newsletter/subscribers/{id} removes the row entirely
  (204); a missing id is 404; requires admin;
- the public endpoint surface (subscribe/confirm/unsubscribe) is untouched —
  admin operations are separate and additive.
"""

import pytest
from sqlalchemy import select

from app import models
from tests.support import FakeSMTP, configure_smtp_sink


@pytest.fixture()
def smtp_sink(monkeypatch: pytest.MonkeyPatch) -> type[FakeSMTP]:
    """Configure SMTP against the fake sink and reset its capture per test."""
    return configure_smtp_sink(monkeypatch)


async def _subscribe(client, email: str) -> None:
    r = await client.post("/api/newsletter/subscribe", json={"email": email})
    assert r.status_code == 202


async def test_requires_admin(client):
    """Anonymous / non-admin calls are 401 (the list and the delete)."""
    assert (await client.get("/api/admin/newsletter/subscribers")).status_code == 401
    assert (await client.delete("/api/admin/newsletter/subscribers/1")).status_code == 401


async def test_non_admin_role_rejected(client, db_session):
    """An authenticated account outside the admin tiers is 403 on list + delete.

    Mirrors the push-moderation guard test: a User whose role is not an admin
    tier gets 403 from get_current_admin (not 401 — they carried a valid token).
    """
    from app.auth import User, create_access_token, get_password_hash

    viewer = User(
        username="vieweronly",
        password=get_password_hash("pass12345"),
        role="viewer",
        is_superuser=False,
    )
    db_session.add(viewer)
    await db_session.flush()
    token = create_access_token({"sub": viewer.id}, token_version=viewer.token_version or 0)
    headers = {"Authorization": f"Bearer {token}"}

    assert (await client.get("/api/admin/newsletter/subscribers", headers=headers)).status_code == 403
    assert (await client.delete("/api/admin/newsletter/subscribers/1", headers=headers)).status_code == 403


async def test_list_subscribers_filters_and_paginates(client, db_session, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    for email in ("a@example.com", "b@example.com", "c@example.com"):
        await _subscribe(client, email)
    # Confirm two of the three so the status filter has something to split.
    subs = (
        (await db_session.execute(select(models.NewsletterSubscriber).order_by(models.NewsletterSubscriber.email)))
        .scalars()
        .all()
    )
    for sub in subs[:2]:
        sub.is_confirmed = True
    await db_session.commit()

    # Unfiltered list shows all three, newest... email order for determinism.
    r = await client.get("/api/admin/newsletter/subscribers", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["pagination"]["total"] == 3
    assert body["pagination"]["total_pages"] == 1
    assert {item["email"] for item in body["items"]} == {
        "a@example.com",
        "b@example.com",
        "c@example.com",
    }
    # Each row carries the confirmed flag + timestamps.
    item = next(i for i in body["items"] if i["email"] == "a@example.com")
    assert item["is_confirmed"] is True
    assert item["created_at"] is not None

    # Pagination ceil: limit=2 over 3 rows -> two pages, two rows on page 1.
    r = await client.get(
        "/api/admin/newsletter/subscribers",
        headers=headers,
        params={"limit": 2},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["pagination"]["total"] == 3
    assert body["pagination"]["limit"] == 2
    assert body["pagination"]["total_pages"] == 2
    assert len(body["items"]) == 2

    # Status filter narrows.
    r = await client.get(
        "/api/admin/newsletter/subscribers",
        headers=headers,
        params={"status": "pending"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["pagination"]["total"] == 1
    assert [i["email"] for i in body["items"]] == ["c@example.com"]

    r = await client.get(
        "/api/admin/newsletter/subscribers",
        headers=headers,
        params={"status": "confirmed"},
    )
    assert r.status_code == 200
    assert r.json()["pagination"]["total"] == 2

    # Email search narrows case-insensitively.
    r = await client.get(
        "/api/admin/newsletter/subscribers",
        headers=headers,
        params={"q": "B@EXAMPLE"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["pagination"]["total"] == 1
    assert body["items"][0]["email"] == "b@example.com"


async def test_email_search_escapes_like_wildcards(client, admin_token):
    """Search terms match the literal substring — `%`/`_` in the term are
    escaped (readers-list convention, crud.escape_like_pattern). A raw `_`
    would also match `trickyxdup`; the escaped one finds only the address
    with a real underscore."""
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _subscribe(client, "tricky_dup@example.com")
    await _subscribe(client, "trickyxdup@example.com")

    r = await client.get(
        "/api/admin/newsletter/subscribers",
        headers=headers,
        params={"q": "tricky_dup"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["pagination"]["total"] == 1
    assert body["items"][0]["email"] == "tricky_dup@example.com"


async def test_unsubscribed_addresses_are_not_pending_and_expose_state(client, db_session, admin_token):
    from datetime import datetime

    headers = {"Authorization": f"Bearer {admin_token}"}
    db_session.add_all(
        [
            models.NewsletterSubscriber(
                email="cancelled@example.com",
                token="cancelled-token",
                is_confirmed=False,
                unsubscribed_at=datetime(2026, 1, 2),
            ),
            models.NewsletterSubscriber(
                email="pending@example.com",
                token="pending-token",
                is_confirmed=False,
            ),
        ]
    )
    await db_session.commit()

    pending = await client.get(
        "/api/admin/newsletter/subscribers",
        headers=headers,
        params={"status": "pending"},
    )
    assert pending.status_code == 200
    assert [item["email"] for item in pending.json()["items"]] == ["pending@example.com"]

    all_rows = (await client.get("/api/admin/newsletter/subscribers", headers=headers)).json()
    cancelled = next(item for item in all_rows["items"] if item["email"] == "cancelled@example.com")
    assert cancelled["unsubscribed_at"] is not None


async def test_admin_list_exposes_cadence(client, admin_token):
    """The admin list reports each subscriber's cadence so an operator can see
    why a confirmed address is NOT in the per-post fan-out (it opted into the
    weekly digest)."""
    await client.post(
        "/api/newsletter/subscribe",
        json={"email": "weekly@example.com", "digest_weekly": True},
    )
    headers = {"Authorization": f"Bearer {admin_token}"}
    r = await client.get("/api/admin/newsletter/subscribers", headers=headers)
    assert r.status_code == 200
    item = next(i for i in r.json()["items"] if i["email"] == "weekly@example.com")
    assert item["digest_weekly"] is True


async def test_list_rejects_invalid_query_params(client, admin_token):
    """Boundary-refusing query params are 422 (status pattern, q length/NUL,
    page/limit bounds)."""
    headers = {"Authorization": f"Bearer {admin_token}"}
    cases = [
        {"status": "spam"},  # not confirmed|pending
        {"q": "x" * 300},  # longer than the 254-char cap
        {"limit": 101},  # above the page-size cap
        {"page": 0},  # pages are 1-based
        {"q": "ab\x00c"},  # NUL byte refused everywhere
    ]
    for params in cases:
        r = await client.get("/api/admin/newsletter/subscribers", headers=headers, params=params)
        assert r.status_code == 422, f"{params!r} -> {r.status_code}"


async def test_delete_removes_subscriber(client, db_session, admin_token):
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _subscribe(client, "gone@example.com")
    sub = (
        (
            await db_session.execute(
                select(models.NewsletterSubscriber).where(models.NewsletterSubscriber.email == "gone@example.com")
            )
        )
        .scalars()
        .one()
    )

    assert (await client.delete(f"/api/admin/newsletter/subscribers/{sub.id}", headers=headers)).status_code == 204
    assert (
        await db_session.execute(
            select(models.NewsletterSubscriber).where(models.NewsletterSubscriber.email == "gone@example.com")
        )
    ).scalars().first() is None
    # A deleted / unknown id is 404 (idempotent removal can't be claimed twice).
    assert (await client.delete(f"/api/admin/newsletter/subscribers/{sub.id}", headers=headers)).status_code == 404


async def test_admin_delete_does_not_touch_public_surface(client, db_session, admin_token):
    """Admin delete is separate from the public unsubscribe: removing a row via
    admin removes the token too, so the public confirm/unsubscribe then answer
    404 for that token (indistinguishable from never-existed, no oracle)."""
    headers = {"Authorization": f"Bearer {admin_token}"}
    await client.post("/api/newsletter/subscribe", json={"email": "admin-delete@example.com"})
    sub = (
        (
            await db_session.execute(
                select(models.NewsletterSubscriber).where(
                    models.NewsletterSubscriber.email == "admin-delete@example.com"
                )
            )
        )
        .scalars()
        .one()
    )
    token = sub.token

    assert (await client.delete(f"/api/admin/newsletter/subscribers/{sub.id}", headers=headers)).status_code == 204

    # Public confirm/unsubscribe against the now-removed row are 404.
    assert (await client.post("/api/newsletter/confirm", json={"token": token})).status_code == 404
    assert (await client.post("/api/newsletter/unsubscribe", json={"token": token})).status_code == 404
