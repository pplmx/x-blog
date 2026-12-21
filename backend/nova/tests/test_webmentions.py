"""Default-off Webmention receiver: verification, SSRF guards, moderation, audit."""

from __future__ import annotations

import ipaddress
import socket
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlalchemy import select

from app import models
from app.core.config import settings
from app.infra.limiter import limiter
from app.services import webmentions
from app.services.webmentions import (
    MAX_REDIRECTS,
    MAX_SOURCE_BYTES,
    WebmentionError,
    _is_public_ip,
    _parse_http_url,
    _request_once,
    _resolve_public_ip,
    extract_source_mention,
    fetch_source_page,
    parse_source_url,
    parse_target_url,
)

POST_URL = "https://blog.example/posts/hello"
SOURCE_URL = "https://friend.example/note"


@pytest.fixture
def webmention_enabled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "webmention_enabled", True)
    monkeypatch.setattr(settings, "site_url", "https://blog.example")


async def _add_post(
    db_session,
    slug: str = "hello",
    *,
    title: str = "Hello Post",
    published: bool = True,
    publish_at: datetime | None = None,
) -> models.Post:
    post = models.Post(
        title=title,
        slug=slug,
        language="zh",
        content="body",
        published=published,
        publish_at=publish_at,
    )
    db_session.add(post)
    await db_session.flush()
    return post


def _mock_source(
    monkeypatch: pytest.MonkeyPatch, html: str, *, final_url: str = SOURCE_URL, calls: list[str] | None = None
):
    def fake_fetch(url: str) -> webmentions.FetchedSource:
        if calls is not None:
            calls.append(url)
        return webmentions.FetchedSource(final_url=final_url, html=html)

    monkeypatch.setattr(webmentions, "fetch_source_page", fake_fetch)


async def test_disabled_by_default_returns_404_for_all_routes(client, db_session, auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "webmention_enabled", False)
    post = await _add_post(db_session)
    await db_session.commit()

    accepted = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    public = await client.get(f"/api/webmentions/post/{post.id}")
    admin = await client.get("/api/admin/webmentions", headers=auth_headers)
    moderate = await client.post(
        "/api/admin/webmentions/1/moderate",
        json={"action": "approve"},
        headers=auth_headers,
    )
    assert accepted.status_code == 404
    assert public.status_code == 404
    assert admin.status_code == 404
    assert moderate.status_code == 404


@pytest.mark.usefixtures("webmention_enabled")
async def test_receiver_accepts_verified_mention_into_pending_queue(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session, title="Hello Post")
    await db_session.commit()
    html = f'<html><head><title>  A   Friend\'s  Note </title></head><body><a href="{POST_URL}">read</a></body></html>'
    calls: list[str] = []
    _mock_source(monkeypatch, html, calls=calls)

    response = await client.post(
        "/api/webmentions",
        data={"source": SOURCE_URL + "?ref=1#section", "target": POST_URL + "/"},
    )
    assert response.status_code == 202, response.text
    payload = response.json()
    assert payload["status"] == "pending"
    assert payload["duplicate"] is False
    assert calls == [SOURCE_URL + "?ref=1"]

    rows = (await db_session.execute(select(models.Webmention))).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.post_id == post.id
    assert row.source_url == SOURCE_URL + "?ref=1"
    assert row.target_url == POST_URL
    assert row.source_title == "A Friend's Note"
    assert row.status == "pending"
    assert row.source_ip is not None
    assert row.reviewed_at is None

    # Pending mentions are not public until an admin approves them.
    assert (await client.get(f"/api/webmentions/post/{post.id}")).json() == {"items": [], "total": 0}

    admin_list = await client.get("/api/admin/webmentions", headers=auth_headers)
    assert admin_list.status_code == 200, admin_list.text
    listing = admin_list.json()
    assert listing["total"] == 1
    assert listing["total_pages"] == 1
    assert listing["items"][0]["post_slug"] == "hello"
    assert listing["items"][0]["post_title"] == "Hello Post"
    assert listing["items"][0]["source_title"] == "A Friend's Note"

    approved = await client.post(
        f"/api/admin/webmentions/{row.id}/moderate",
        json={"action": "approve"},
        headers=auth_headers,
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["reviewed_at"] is not None
    assert approved.json()["reject_reason"] is None

    public_list = await client.get(f"/api/webmentions/post/{post.id}")
    assert public_list.status_code == 200
    public_payload = public_list.json()
    assert public_payload["total"] == 1
    assert public_payload["items"][0]["source_url"] == SOURCE_URL + "?ref=1"
    assert public_payload["items"][0]["source_title"] == "A Friend's Note"
    assert "source_ip" not in public_payload["items"][0]

    audits = (
        (await db_session.execute(select(models.AuditLog).where(models.AuditLog.action == "webmention.approve")))
        .scalars()
        .all()
    )
    assert len(audits) == 1
    assert audits[0].actor_id is not None


@pytest.mark.usefixtures("webmention_enabled")
async def test_reject_duplicate_and_public_filtering(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session)
    await db_session.commit()
    _mock_source(monkeypatch, f'<a href="{POST_URL}">x</a>')
    first = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    assert first.status_code == 202
    first_id = first.json()["id"]

    approved = await client.post(
        f"/api/admin/webmentions/{first_id}/moderate",
        json={"action": "approve"},
        headers=auth_headers,
    )
    assert approved.status_code == 200

    second_source = "https://other.example/post"
    second = await client.post("/api/webmentions", data={"source": second_source, "target": POST_URL})
    assert second.status_code == 202
    second_id = second.json()["id"]
    rejected = await client.post(
        f"/api/admin/webmentions/{second_id}/moderate",
        json={"action": "reject", "reason": "  spam  "},
        headers=auth_headers,
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["reject_reason"] == "spam"

    calls: list[str] = []
    _mock_source(
        monkeypatch,
        f'<html><title>Still linked</title><a href="{POST_URL}">x</a></html>',
        calls=calls,
    )
    duplicate = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    assert duplicate.status_code == 202
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["status"] == "approved"
    assert calls == [SOURCE_URL]

    public_items = (await client.get(f"/api/webmentions/post/{post.id}")).json()
    assert public_items["total"] == 1
    assert public_items["items"][0]["source_url"] == SOURCE_URL

    pending_only = (await client.get("/api/admin/webmentions?status=pending", headers=auth_headers)).json()
    assert pending_only["total"] == 0
    assert pending_only["total_pages"] == 0
    rejected_only = (await client.get("/api/admin/webmentions?status=rejected", headers=auth_headers)).json()
    assert rejected_only["total"] == 1
    assert rejected_only["items"][0]["id"] == second_id

    audits = (await db_session.execute(select(models.AuditLog))).scalars().all()
    assert {row.action for row in audits} == {"webmention.approve", "webmention.reject"}


@pytest.mark.usefixtures("webmention_enabled")
async def test_duplicate_updates_title_and_keeps_state_on_transient_failure(
    client, db_session, auth_headers, monkeypatch
):
    post = await _add_post(db_session)
    await db_session.commit()
    _mock_source(monkeypatch, f'<title>Old title</title><a href="{POST_URL}">x</a>')
    first = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    row_id = first.json()["id"]
    assert (
        await client.post(
            f"/api/admin/webmentions/{row_id}/moderate",
            json={"action": "approve"},
            headers=auth_headers,
        )
    ).status_code == 200

    calls: list[str] = []
    _mock_source(
        monkeypatch,
        f'<title>Updated title</title><a href="{POST_URL}">x</a>',
        calls=calls,
    )
    updated = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    assert updated.status_code == 202
    assert updated.json()["duplicate"] is True
    assert updated.json()["status"] == "approved"
    assert calls == [SOURCE_URL]
    row = (await db_session.execute(select(models.Webmention).where(models.Webmention.id == row_id))).scalars().one()
    assert row.source_title == "Updated title"
    public_items = (await client.get(f"/api/webmentions/post/{post.id}")).json()
    assert public_items["items"][0]["source_title"] == "Updated title"

    def fail_fetch(_url: str):
        raise WebmentionError("source_unverifiable", 422)

    monkeypatch.setattr(webmentions, "fetch_source_page", fail_fetch)
    transient = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    assert transient.status_code == 202
    assert transient.json()["duplicate"] is True
    assert transient.json()["status"] == "approved"
    await db_session.refresh(row)
    assert row.source_title == "Updated title"


@pytest.mark.usefixtures("webmention_enabled")
async def test_duplicate_removes_mention_when_source_unlinks_or_is_gone(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session)
    await db_session.commit()
    _mock_source(monkeypatch, f'<title>Linked</title><a href="{POST_URL}">x</a>')
    row_id = (await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})).json()["id"]
    assert (
        await client.post(
            f"/api/admin/webmentions/{row_id}/moderate",
            json={"action": "approve"},
            headers=auth_headers,
        )
    ).status_code == 200
    assert (await client.get(f"/api/webmentions/post/{post.id}")).json()["total"] == 1

    _mock_source(monkeypatch, "<html><title>Link removed</title><body>no link</body></html>")
    unlinked = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    assert unlinked.status_code == 202
    assert unlinked.json()["duplicate"] is True
    assert unlinked.json()["status"] == "rejected"
    row = (await db_session.execute(select(models.Webmention).where(models.Webmention.id == row_id))).scalars().one()
    assert row.reject_reason == "source_link_removed"
    assert row.reviewed_at is not None
    assert (await client.get(f"/api/webmentions/post/{post.id}")).json()["total"] == 0
    rejected = (await client.get("/api/admin/webmentions?status=rejected", headers=auth_headers)).json()
    assert rejected["items"][0]["reject_reason"] == "source_link_removed"

    _mock_source(monkeypatch, f'<title>Back again</title><a href="{POST_URL}">x</a>')
    reappeared = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    assert reappeared.status_code == 202
    assert reappeared.json()["status"] == "pending"
    await db_session.refresh(row)
    assert row.reject_reason is None
    assert row.reviewed_at is None
    assert row.source_title == "Back again"
    assert (await client.get(f"/api/webmentions/post/{post.id}")).json()["total"] == 0

    assert (
        await client.post(
            f"/api/admin/webmentions/{row_id}/moderate",
            json={"action": "approve"},
            headers=auth_headers,
        )
    ).status_code == 200

    def gone_fetch(_url: str):
        raise webmentions.SourceGoneError()

    monkeypatch.setattr(webmentions, "fetch_source_page", gone_fetch)
    gone = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    assert gone.status_code == 202
    assert gone.json()["status"] == "rejected"
    await db_session.refresh(row)
    assert row.reject_reason == "source_gone"
    assert (await client.get(f"/api/webmentions/post/{post.id}")).json()["total"] == 0


@pytest.mark.usefixtures("webmention_enabled")
async def test_duplicate_preserves_admin_rejection_without_fetch(client, db_session, auth_headers, monkeypatch):
    await _add_post(db_session)
    await db_session.commit()
    _mock_source(monkeypatch, f'<a href="{POST_URL}">x</a>')
    row_id = (await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})).json()["id"]
    assert (
        await client.post(
            f"/api/admin/webmentions/{row_id}/moderate",
            json={"action": "reject", "reason": "spam"},
            headers=auth_headers,
        )
    ).status_code == 200

    calls: list[str] = []
    _mock_source(monkeypatch, "<html>never fetched</html>", calls=calls)
    duplicate = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    assert duplicate.status_code == 202
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["status"] == "rejected"
    assert calls == []
    row = (await db_session.execute(select(models.Webmention).where(models.Webmention.id == row_id))).scalars().one()
    assert row.reject_reason == "spam"


@pytest.mark.usefixtures("webmention_enabled")
async def test_moderation_requires_admin_and_valid_action(client, db_session, auth_headers, monkeypatch):
    await _add_post(db_session)
    await db_session.commit()
    _mock_source(monkeypatch, f'<a href="{POST_URL}">x</a>')
    row_id = (await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})).json()["id"]

    assert (await client.get("/api/admin/webmentions")).status_code == 401
    assert (
        await client.post(f"/api/admin/webmentions/{row_id}/moderate", json={"action": "approve"})
    ).status_code == 401
    assert (
        await client.post(f"/api/admin/webmentions/{row_id}/moderate", json={"action": "delete"}, headers=auth_headers)
    ).status_code == 422
    assert (
        await client.post(
            "/api/admin/webmentions/9999/moderate",
            json={"action": "approve"},
            headers=auth_headers,
        )
    ).status_code == 404


@pytest.mark.usefixtures("webmention_enabled")
async def test_target_and_source_validation_boundaries(client, db_session, monkeypatch):
    await _add_post(db_session, slug="hello")
    await _add_post(db_session, slug="draft", published=False)
    await _add_post(
        db_session,
        slug="future",
        publish_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1),
    )
    await db_session.commit()
    calls: list[str] = []
    _mock_source(monkeypatch, f'<a href="{POST_URL}">x</a>', calls=calls)

    cases = [
        ("https://friend.example/missing", "https://other.example/posts/hello", 400, "invalid_target"),
        ("https://friend.example/missing", "https://blog.example/about", 400, "invalid_target"),
        ("https://friend.example/missing", "https://blog.example/posts/missing", 404, "target_not_found"),
        ("https://friend.example/missing", "https://blog.example/posts/draft", 404, "target_not_found"),
        ("https://friend.example/missing", "https://blog.example/posts/future", 404, "target_not_found"),
        ("https://blog.example/own-post", POST_URL, 422, "source_must_be_external"),
        ("https://friend.example:8443/note", POST_URL, 400, "invalid_source"),
        ("https://user:pass@friend.example/note", POST_URL, 400, "invalid_source"),
        ("http://localhost/note", POST_URL, 422, "source_unverifiable"),
        ("http://internal.local/note", POST_URL, 422, "source_unverifiable"),
        ("https://friend.example/note", "https://blog.example/posts/" + "a" * 2100, 400, "invalid_target"),
    ]
    for source, target, expected_status, detail in cases:
        response = await client.post("/api/webmentions", data={"source": source, "target": target})
        assert response.status_code == expected_status, (source, target, response.text)
        assert response.json()["error"]["message"] == detail, (source, target, response.text)
    assert calls == []

    _mock_source(monkeypatch, "<html><body>no link to target</body></html>")
    response = await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})
    assert response.status_code == 422
    assert response.json()["error"]["message"] == "source_does_not_link_target"
    assert (await db_session.execute(select(models.Webmention))).scalars().all() == []

    # Missing form fields are a normal request validation failure.
    assert (await client.post("/api/webmentions", data={"source": SOURCE_URL})).status_code == 422


@pytest.mark.usefixtures("webmention_enabled")
async def test_public_list_hides_draft_post(client, db_session):
    draft = await _add_post(db_session, slug="draft", published=False)
    await db_session.commit()
    assert (await client.get(f"/api/webmentions/post/{draft.id}")).status_code == 404


@pytest.mark.usefixtures("webmention_enabled")
async def test_post_delete_purges_webmentions(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session)
    await db_session.commit()
    _mock_source(monkeypatch, f'<a href="{POST_URL}">x</a>')
    assert (await client.post("/api/webmentions", data={"source": SOURCE_URL, "target": POST_URL})).status_code == 202
    assert len((await db_session.execute(select(models.Webmention))).scalars().all()) == 1

    deleted = await client.delete(f"/api/admin/posts/{post.id}", headers=auth_headers)
    assert deleted.status_code == 204, deleted.text
    assert (await db_session.execute(select(models.Webmention))).scalars().all() == []


async def test_endpoints_are_rate_limited():
    registered = set(limiter._route_limits)
    for fn in (
        "receive_webmention",
        "list_post_webmentions",
        "list_admin_webmentions",
        "moderate_webmention",
    ):
        assert f"app.routers.webmentions.{fn}" in registered


def test_public_ip_classification():
    assert _is_public_ip(ipaddress.ip_address("93.184.216.34"))
    assert _is_public_ip(ipaddress.ip_address("2606:4700:4700::1111"))
    for blocked in (
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.10",
        "169.254.169.254",
        "100.64.0.1",
        "192.0.0.8",
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fc00::1",
        "fe80::1",
        "2001:db8::1",
        "::ffff:127.0.0.1",
    ):
        assert not _is_public_ip(ipaddress.ip_address(blocked)), blocked


def test_url_parsing_normalization_and_rejections():
    source = parse_source_url("HTTPS://Friend.Example:443/note?x=1#frag")
    assert source.canonical == "https://friend.example/note?x=1"
    assert source.origin == "https://friend.example"
    assert parse_source_url("http://friend.example/note").canonical == "http://friend.example/note"

    bad_sources = [
        "ftp://friend.example/note",
        "javascript:alert(1)",
        "https://friend.example:8443/note",
        "https://u:p@friend.example/note",
        "https://friend.example/a b",
        "https://friend.example/a\\b",
        "",
        "https://friend.example/" + "a" * 2048,
    ]
    for value in bad_sources:
        with pytest.raises(WebmentionError) as exc:
            parse_source_url(value)
        assert exc.value.status_code == 400, value
    for value in ("http://localhost/a", "https://x.local/a", "https://x.internal/a"):
        with pytest.raises(WebmentionError) as exc:
            parse_source_url(value)
        assert exc.value.detail == "source_unverifiable"

    settings_value = settings.site_url
    try:
        settings.site_url = "https://blog.example"
        parsed, slug = parse_target_url("https://blog.example/posts/hello-world/#part")
        assert parsed.origin == "https://blog.example"
        assert slug == "hello-world"
        parsed, slug = parse_target_url("https://blog.example/posts/caf%C3%A9")
        assert slug == "café"
        for value in (
            "https://blog.example/posts/",
            "https://blog.example/posts/a/b",
            "https://blog.example/pages/hello",
            "http://blog.example/posts/hello",
        ):
            with pytest.raises(WebmentionError) as exc:
                parse_target_url(value)
            assert exc.value.detail == "invalid_target"
    finally:
        settings.site_url = settings_value


def test_resolve_public_ip_accepts_public_and_rejects_private_mixed_empty_errors(monkeypatch):
    parsed = _parse_http_url("https://friend.example/note", field="source")

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.35", 443)),
        ],
    )
    assert _resolve_public_ip(parsed) == "93.184.216.34"

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ],
    )
    with pytest.raises(WebmentionError) as exc:
        _resolve_public_ip(parsed)
    assert exc.value.detail == "source_unverifiable"

    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [])
    with pytest.raises(WebmentionError):
        _resolve_public_ip(parsed)

    def fail_dns(*_args, **_kwargs):
        raise socket.gaierror("boom")

    monkeypatch.setattr(socket, "getaddrinfo", fail_dns)
    with pytest.raises(WebmentionError):
        _resolve_public_ip(parsed)


def test_extract_source_mention_relative_src_title_and_non_match():
    mention = extract_source_mention(
        "<html><head><title>  Hello\n   world  </title></head>"
        '<body><img src="/posts/hello-pic.png"><a href="../posts/hello#section">x</a></body></html>',
        "https://blog.example/2026/note",
        POST_URL,
    )
    assert mention is not None
    assert mention.title == "Hello world"

    assert (
        extract_source_mention(
            "<html><body><a href='/posts/other'>no</a></body></html>",
            "https://friend.example/note",
            POST_URL,
        )
        is None
    )
    long_title = extract_source_mention(
        "<html><title>" + "x" * 500 + "</title><img src='https://blog.example/posts/hello'></html>",
        "https://friend.example/note",
        POST_URL,
    )
    assert long_title is not None
    assert long_title.title == "x" * 300
    control_title = extract_source_mention(
        "<html><title>a\x00b\x01c</title><a href='https://blog.example/posts/hello'>x</a></html>",
        "https://friend.example/note",
        POST_URL,
    )
    assert control_title is not None
    assert control_title.title == "a b c"
    assert extract_source_mention("<html><body>none</body></html>", "https://friend.example/note", POST_URL) is None


def _fake_response(status: int, *, content_type: str = "text/html", location: str | None = None, body: bytes = b""):
    return webmentions._FetchResponse(status, content_type, location, body)


@pytest.mark.parametrize("status", [404, 410])
def test_fetch_source_page_marks_gone_statuses(monkeypatch, status):
    monkeypatch.setattr(webmentions, "_resolve_public_ip", lambda current: "93.184.216.34")
    monkeypatch.setattr(
        webmentions,
        "_request_once",
        lambda current, ip: _fake_response(status, body=b"gone"),
    )
    with pytest.raises(webmentions.SourceGoneError) as exc:
        fetch_source_page(SOURCE_URL)
    assert exc.value.status_code == 422
    assert exc.value.detail == "source_unverifiable"


def test_fetch_source_page_redirects_content_type_and_bounds(monkeypatch):
    parsed = parse_source_url("https://friend.example/note")
    monkeypatch.setattr(webmentions, "_resolve_public_ip", lambda current: "93.184.216.34")

    monkeypatch.setattr(
        webmentions,
        "_request_once",
        lambda current, ip: _fake_response(302, location="https://internal.example/secret"),
    )

    def resolve(current):
        if current.hostname == "internal.example":
            raise WebmentionError("source_unverifiable", 422)
        return "93.184.216.34"

    monkeypatch.setattr(webmentions, "_resolve_public_ip", resolve)
    with pytest.raises(WebmentionError) as exc:
        fetch_source_page(SOURCE_URL)
    assert exc.value.detail == "source_unverifiable"

    calls = []

    def redirecting(current, ip):
        calls.append((current.canonical, ip))
        return _fake_response(301, location="/next")

    monkeypatch.setattr(webmentions, "_resolve_public_ip", lambda current: "93.184.216.34")
    monkeypatch.setattr(webmentions, "_request_once", redirecting)
    with pytest.raises(WebmentionError):
        fetch_source_page(SOURCE_URL)
    assert len(calls) == MAX_REDIRECTS + 1

    monkeypatch.setattr(
        webmentions,
        "_request_once",
        lambda current, ip: _fake_response(200, content_type="application/json", body=b"{}"),
    )
    with pytest.raises(WebmentionError):
        fetch_source_page(SOURCE_URL)

    monkeypatch.setattr(
        webmentions,
        "_request_once",
        lambda current, ip: _fake_response(404, body=b"not found"),
    )
    with pytest.raises(WebmentionError):
        fetch_source_page(SOURCE_URL)

    monkeypatch.setattr(
        webmentions,
        "_request_once",
        lambda current, ip: _fake_response(200, body=b"<a href='x'>ok</a>"),
    )
    fetched = fetch_source_page(SOURCE_URL)
    assert fetched.html == "<a href='x'>ok</a>"
    assert parsed.canonical == SOURCE_URL

    calls.clear()

    def redirect_to_valid(current, _ip):
        calls.append(current.canonical)
        if len(calls) == 1:
            return _fake_response(302, location="https://friend.example/final")
        return _fake_response(200, body=b"<a href='https://blog.example/posts/hello'>ok</a>")

    monkeypatch.setattr(webmentions, "_request_once", redirect_to_valid)
    fetched = fetch_source_page(SOURCE_URL)
    assert fetched.final_url == "https://friend.example/final"
    assert calls == [SOURCE_URL, "https://friend.example/final"]


def _start_local_http_server(handler_body: bytes, *, status: int = 200, headers: dict[str, str] | None = None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = handler_body
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            if headers:
                for key, value in headers.items():
                    self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_request_once_against_local_http_server_and_size_error():
    server = _start_local_http_server(b"<html>ok</html>", headers={"Location": "https://friend.example/next"})
    try:
        port = server.server_address[1]
        parsed = _parse_http_url(f"http://127.0.0.1:{port}/note?x=1", field="source")
        response = _request_once(parsed, "127.0.0.1")
        assert response.status == 200
        assert response.content_type == "text/html"
        assert response.body == b"<html>ok</html>"
        assert response.location == "https://friend.example/next"
    finally:
        server.shutdown()
        server.server_close()

    big = _start_local_http_server(b"x" * (MAX_SOURCE_BYTES + 1))
    try:
        port = big.server_address[1]
        parsed = _parse_http_url(f"http://127.0.0.1:{port}/big", field="source")
        with pytest.raises(WebmentionError) as exc:
            _request_once(parsed, "127.0.0.1")
        assert exc.value.detail == "source_unverifiable"
    finally:
        big.shutdown()
        big.server_close()

    closed_port_parsed = _parse_http_url("http://127.0.0.1:1/closed", field="source")
    with pytest.raises(WebmentionError) as exc:
        _request_once(closed_port_parsed, "127.0.0.1")
    assert exc.value.detail == "source_unverifiable"
