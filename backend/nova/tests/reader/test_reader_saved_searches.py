"""Reader saved-search CRUD and new-post alert contract tests."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select

from app import models
from app.repositories._base import utc_now_naive
from app.repositories.saved_searches import (
    MAX_SAVED_SEARCHES_PER_READER,
    create_reader_saved_search,
    saved_search_matches_post,
)
from tests.support import auth_header as _auth
from tests.support import configure_smtp_sink

SAVED = "/api/reader/me/saved-searches"
PREFS = "/api/reader/me/notification-preferences"
NOTIFS = "/api/reader/me/notifications"
EXPORT = "/api/reader/me/export"

_EMAIL_COUNTER = 0
_SLUG_COUNTER = 0


async def _register(client, display_name=None):
    global _EMAIL_COUNTER
    _EMAIL_COUNTER += 1
    payload = {
        "email": f"saved-search-{_EMAIL_COUNTER}@example.com",
        "password": "readerpass123",
    }
    if display_name:
        payload["display_name"] = display_name
    resp = await client.post("/api/reader/register", json=payload)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["access_token"], body["reader"]["id"]


async def _create_saved(client, token, **overrides):
    payload = {
        "name": "Quantum posts",
        "q": "quantum",
        "category": None,
        "tag": None,
        "series": None,
        "author_id": None,
        "language": None,
        "sort": "relevance",
        "date_from": None,
        "date_to": None,
        "notify": True,
        **overrides,
    }
    return await client.post(SAVED, json=payload, headers=_auth(token))


async def _create_post(db_session, **overrides):
    from app.schemas import PostCreate
    from app.services.posts import create_post

    global _SLUG_COUNTER
    _SLUG_COUNTER += 1
    author_id = overrides.pop("author_id", None)
    payload = {
        "title": "Quantum Notes",
        "slug": f"saved-search-post-{_SLUG_COUNTER}",
        "content": "quantum deep dive",
        "excerpt": None,
        "published": True,
        **overrides,
    }
    return await create_post(db_session, PostCreate(**payload), author_id=author_id)


async def test_non_ascii_category_and_tag_saved_search_matches(db_session):
    from app import auth as auth_module
    from app.repositories.saved_searches import matching_saved_search_reader_ids

    reader = auth_module.ReaderAccount(
        email="cjk-saved@example.com",
        password="x",
        token_version=auth_module.new_token_version(),
    )
    category = models.Category(name="技术")
    tag = models.Tag(name="缓存")
    db_session.add_all([reader, category, tag])
    await db_session.flush()
    post = models.Post(
        title="CJK",
        slug="cjk-saved-post",
        content="内容",
        published=True,
        category_id=category.id,
        author_id=None,
    )
    post.tags = [tag]
    search = models.ReaderSavedSearch(
        reader_id=reader.id,
        name="cjk match",
        q="",
        category="技术",
        tag="缓存",
        notify=True,
    )
    db_session.add_all([post, search])
    await db_session.commit()
    assert await matching_saved_search_reader_ids(db_session, post) == {reader.id}


async def test_rejects_malformed_date_bounds(client):
    token, _reader_id = await _register(client)
    for field in ("date_from", "date_to"):
        resp = await _create_saved(client, token, name=f"bad-{field}", **{field: "not-a-date"})
        assert resp.status_code == 422, resp.text


def test_malformed_persisted_date_bound_never_matches():
    from datetime import datetime

    search = models.ReaderSavedSearch(
        reader_id=1,
        name="damaged",
        q="",
        date_from="not-a-date",
    )
    post = models.Post(title="Post", slug="post", content="body", published=True, created_at=datetime(2026, 1, 1))
    assert saved_search_matches_post(search, post) is False


class TestSavedSearchCrud:
    async def test_requires_reader_auth(self, client, admin_token):
        assert (await client.get(SAVED)).status_code == 401
        assert (await client.post(SAVED, json={"name": "x", "q": "x"})).status_code == 401
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        assert (await client.get(SAVED, headers=admin_headers)).status_code == 401
        assert (await client.post(SAVED, json={"name": "x", "q": "x"}, headers=admin_headers)).status_code == 401

    async def test_create_list_toggle_and_delete(self, client):
        token, _reader_id = await _register(client)
        headers = _auth(token)
        created = await _create_saved(
            client,
            token,
            name="  Core searches  ",
            q="  quantum  ",
            category=" Physics ",
            tag=" ai ",
            series=" foundations ",
            author_id=7,
            language="en",
            sort="newest",
            date_from="2026-01-01",
            date_to="2026-12-31",
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["name"] == "Core searches"
        assert body["q"] == "quantum"
        assert body["category"] == "Physics"
        assert body["tag"] == "ai"
        assert body["series"] == "foundations"
        assert body["author_id"] == 7
        assert body["language"] == "en"
        assert body["sort"] == "newest"
        assert body["date_from"] == "2026-01-01"
        assert body["date_to"] == "2026-12-31"
        assert body["notify"] is True
        search_id = body["id"]

        listed = (await client.get(SAVED, headers=headers)).json()
        assert listed["total"] == 1
        assert listed["items"][0]["id"] == search_id

        duplicate = await _create_saved(client, token, name="Core searches", q="other")
        assert duplicate.status_code == 409

        toggled = await client.patch(f"{SAVED}/{search_id}", json={"notify": False}, headers=headers)
        assert toggled.status_code == 200, toggled.text
        assert toggled.json()["notify"] is False
        assert (await client.get(SAVED, headers=headers)).json()["items"][0]["notify"] is False

        assert (await client.delete(f"{SAVED}/{search_id}", headers=headers)).status_code == 204
        assert (await client.get(SAVED, headers=headers)).json() == {"items": [], "total": 0}
        # Repeat delete is idempotent.
        assert (await client.delete(f"{SAVED}/{search_id}", headers=headers)).status_code == 204
        assert (await client.delete(f"{SAVED}/999999", headers=headers)).status_code == 204

    async def test_reader_isolation(self, client):
        owner_token, _rid = await _register(client)
        other_token, _other_rid = await _register(client)
        search_id = (await _create_saved(client, owner_token, name="Owner only")).json()["id"]

        assert (await client.get(SAVED, headers=_auth(other_token))).json() == {
            "items": [],
            "total": 0,
        }
        assert (
            await client.patch(f"{SAVED}/{search_id}", json={"notify": False}, headers=_auth(other_token))
        ).status_code == 404
        assert (await client.delete(f"{SAVED}/{search_id}", headers=_auth(other_token))).status_code == 204
        assert (await client.get(SAVED, headers=_auth(owner_token))).json()["total"] == 1

    async def test_validation_and_blank_optionals(self, client):
        token, _rid = await _register(client)
        headers = _auth(token)
        for payload in (
            {"name": "blank q", "q": "   "},
            {"name": "missing q"},
            {"name": "   ", "q": "x"},
            {"name": "bad sort", "q": "x", "sort": "random"},
            {"name": "bad language", "q": "x", "language": "fr"},
            {"name": "bad author", "q": "x", "author_id": 0},
        ):
            assert (await client.post(SAVED, json=payload, headers=headers)).status_code == 422, payload

        cleaned = await _create_saved(client, token, name="Clean", q="x", category="   ", tag="", series="  ")
        assert cleaned.status_code == 201
        assert cleaned.json()["category"] is None
        assert cleaned.json()["tag"] is None
        assert cleaned.json()["series"] is None

    async def test_cap_and_export(self, client, db_session):
        token, reader_id = await _register(client)
        fields = {"name": "one", "q": "x", "sort": "relevance", "notify": True}
        for index in range(MAX_SAVED_SEARCHES_PER_READER):
            row, created = await create_reader_saved_search(db_session, reader_id, {**fields, "name": f"saved-{index}"})
            assert created and row is not None
        row, created = await create_reader_saved_search(db_session, reader_id, {**fields, "name": "over-cap"})
        assert row is None and created is False
        assert (await _create_saved(client, token, name="over-cap")).status_code == 409

        bundle = (await client.get(EXPORT, headers=_auth(token))).json()
        assert len(bundle["saved_searches"]) == MAX_SAVED_SEARCHES_PER_READER
        assert bundle["saved_searches"][0]["q"] == "x"
        assert "notify" in bundle["saved_searches"][0]


class TestSavedSearchAlerts:
    async def test_matching_post_fans_out_inbox_and_email(self, client, db_session, monkeypatch):
        configure_smtp_sink(monkeypatch)
        token, _rid = await _register(client)
        headers = _auth(token)
        await client.patch(PREFS, json={"kind": "email_new_post", "enabled": True}, headers=headers)
        created = await _create_saved(client, token, name="Quantum", q="quantum", language="en")
        assert created.status_code == 201

        await _create_post(db_session, title="Quantum Notes", language="en")
        from tests.support import FakeSMTP

        assert len(FakeSMTP.sent) == 1
        assert FakeSMTP.sent[0]["To"].startswith("saved-search-")
        notifications = (await client.get(NOTIFS, headers=headers)).json()
        assert notifications["total"] == 1
        assert notifications["items"][0]["kind"] == "new_post"
        assert notifications["items"][0]["url"].startswith("/posts/saved-search-post-")

        # Non-matching publishes do not notify again.
        await _create_post(db_session, title="Gardening", content="soil", language="en")
        await _create_post(db_session, title="Quantum but Chinese", content="quantum", language="zh")
        assert (await client.get(NOTIFS, headers=headers)).json()["total"] == 1
        assert len(FakeSMTP.sent) == 1

    async def test_notify_toggle_and_inbox_opt_out_gate_alerts(self, client, db_session):
        token, _rid = await _register(client)
        headers = _auth(token)
        search_id = (await _create_saved(client, token, name="Muted", q="dualmute", notify=False)).json()["id"]
        await _create_post(db_session, title="Dualmute one", content="dualmute")
        assert (await client.get(NOTIFS, headers=headers)).json()["total"] == 0

        await client.patch(f"{SAVED}/{search_id}", json={"notify": True}, headers=headers)
        await _create_post(db_session, title="Dualmute two", content="dualmute")
        assert (await client.get(NOTIFS, headers=headers)).json()["total"] == 1

        await client.patch(PREFS, json={"kind": "new_post", "enabled": False}, headers=headers)
        await _create_post(db_session, title="Dualmute three", content="dualmute")
        assert (await client.get(NOTIFS, headers=headers)).json()["total"] == 1

    async def test_all_filter_dimensions_must_match(self, client, db_session, admin_user):
        token, _rid = await _register(client)
        category = models.Category(name="SavedCat")
        tag = models.Tag(name="SavedTag")
        series = models.Series(title="Saved Series", slug="saved-series")
        db_session.add_all([category, tag, series])
        await db_session.commit()
        created = await _create_saved(
            client,
            token,
            name="Tight filter",
            q="needle",
            category="SavedCat",
            tag="SavedTag",
            series="saved-series",
            author_id=admin_user.id,
            language="en",
        )
        assert created.status_code == 201

        match = await _create_post(
            db_session,
            title="Needle",
            content="needle",
            category_id=category.id,
            tags=["SavedTag"],
            series_id=series.id,
            author_id=admin_user.id,
            language="en",
        )
        assert match.id is not None
        assert (await client.get(NOTIFS, headers=_auth(token))).json()["total"] == 1

        # Missing tag fails the tag filter even though query/taxonomy match.
        await _create_post(
            db_session,
            title="Needle no tag",
            content="needle",
            category_id=category.id,
            tags=[],
            series_id=series.id,
            author_id=admin_user.id,
            language="en",
        )
        # Wrong series fails the series filter.
        await _create_post(
            db_session,
            title="Needle no series",
            content="needle",
            category_id=category.id,
            tags=["SavedTag"],
            author_id=admin_user.id,
            language="en",
        )
        assert (await client.get(NOTIFS, headers=_auth(token))).json()["total"] == 1

    async def test_date_bounds_are_respected(self, client, db_session):
        token, _rid = await _register(client)
        future_from = (utc_now_naive() + timedelta(days=1)).isoformat()
        await _create_saved(client, token, name="Future only", q="datebound", date_from=future_from)
        await _create_post(db_session, title="Datebound", content="datebound")
        assert (await client.get(NOTIFS, headers=_auth(token))).json()["total"] == 0

        # Direct matcher sanity: a post inside the range matches, one outside does not.
        search = models.ReaderSavedSearch(
            reader_id=1,
            name="Now",
            q="datebound",
            sort="relevance",
            notify=True,
            date_from=(utc_now_naive() - timedelta(days=1)).isoformat(),
            date_to=(utc_now_naive() + timedelta(days=1)).isoformat(),
        )
        post = await _create_post(db_session, title="Datebound inside", content="datebound")
        assert saved_search_matches_post(search, post) is True
        search.date_to = (utc_now_naive() - timedelta(days=2)).isoformat()
        assert saved_search_matches_post(search, post) is False

    async def test_alert_notification_uses_existing_prefs_shape(self, client):
        token, _rid = await _register(client)
        await _create_saved(client, token, name="Pref check", q="x", notify=True)
        prefs = (await client.get(PREFS, headers=_auth(token))).json()
        assert prefs["new_post"] is True
        assert prefs["email_new_post"] is False
        assert "saved_search" not in prefs

    async def test_saved_search_cleaned_up_on_account_delete(self, client, db_session):
        token, reader_id = await _register(client)
        await _create_saved(client, token, name="Delete me")
        resp = await client.request(
            "DELETE",
            "/api/reader/me/account",
            json={"password": "readerpass123"},
            headers=_auth(token),
        )
        assert resp.status_code == 204, resp.text
        remaining = (
            await db_session.execute(
                select(func.count())
                .select_from(models.ReaderSavedSearch)
                .where(models.ReaderSavedSearch.reader_id == reader_id)
            )
        ).scalar_one()
        assert remaining == 0
