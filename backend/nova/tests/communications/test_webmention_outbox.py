"""Explicit admin-triggered Webmention outbox: validation, attempts, UI API."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlalchemy import func, select

from app import models
from app.core.config import settings
from app.infra.limiter import limiter
from app.services import webmention_outbox
from app.services.webmention_outbox import (
    DeliveryResult,
    FetchedTargetPage,
    WebmentionOutboxError,
    deliver_webmention,
    discover_endpoint_from_html,
    discover_endpoint_from_link_header,
    fetch_target_page,
    parse_external_url,
    post_webmention,
)
from app.services.webmentions import WebmentionError, _FetchResponse, _parse_http_url

TARGET_URL = "https://target.example/article"


@pytest.fixture
def outbox_enabled(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "webmention_outbox_enabled", True)
    monkeypatch.setattr(settings, "site_url", "https://blog.example")


async def _add_post(
    db_session,
    slug: str = "hello",
    *,
    title: str = "Hello Post",
    published: bool = True,
    publish_at: datetime | None = None,
    content: str = "body",
) -> models.Post:
    post = models.Post(
        title=title,
        slug=slug,
        language="zh",
        content=content,
        published=published,
        publish_at=publish_at,
    )
    db_session.add(post)
    await db_session.flush()
    return post


async def test_outbox_routes_disabled_by_default(client, db_session, auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "webmention_outbox_enabled", False)
    post = await _add_post(db_session)
    await db_session.commit()
    listed = await client.get("/api/admin/webmention-outbox", headers=auth_headers)
    sent = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": TARGET_URL},
        headers=auth_headers,
    )
    resend = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/resend",
        headers=auth_headers,
    )
    candidates = await client.get(
        f"/api/admin/webmention-outbox/posts/{post.id}/candidates",
        headers=auth_headers,
    )
    deleted = await client.delete(
        "/api/admin/webmention-outbox/1",
        headers=auth_headers,
    )
    delete_notices = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/delete-notices",
        headers=auth_headers,
    )
    retry_failed = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/retry-failed",
        headers=auth_headers,
    )
    assert listed.status_code == 404
    assert sent.status_code == 404
    assert resend.status_code == 404
    assert candidates.status_code == 404
    assert deleted.status_code == 404
    assert delete_notices.status_code == 404
    assert retry_failed.status_code == 404


@pytest.mark.usefixtures("outbox_enabled")
async def test_outbox_validates_targets_and_post_visibility(client, db_session, auth_headers):
    await _add_post(db_session, slug="hello")
    draft = await _add_post(db_session, slug="draft", published=False)
    future = await _add_post(
        db_session,
        slug="future",
        publish_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1),
    )
    await db_session.commit()
    post = (await db_session.execute(select(models.Post).where(models.Post.slug == "hello"))).scalar_one()

    assert (await client.get("/api/admin/webmention-outbox")).status_code == 401
    assert (
        await client.post(
            "/api/admin/webmention-outbox",
            json={"post_id": post.id, "target_url": TARGET_URL},
        )
    ).status_code == 401
    assert (await client.post(f"/api/admin/webmention-outbox/posts/{post.id}/resend")).status_code == 401
    assert (await client.get(f"/api/admin/webmention-outbox/posts/{post.id}/candidates")).status_code == 401
    assert (await client.delete("/api/admin/webmention-outbox/1")).status_code == 401
    assert (await client.post(f"/api/admin/webmention-outbox/posts/{post.id}/delete-notices")).status_code == 401
    assert (await client.post(f"/api/admin/webmention-outbox/posts/{post.id}/retry-failed")).status_code == 401

    cases = [
        (post.id, "ftp://target.example/x", 400, "invalid_target"),
        (post.id, "https://target.example:8443/x", 400, "invalid_target"),
        (post.id, "https://blog.example/posts/hello", 422, "target_must_be_external"),
        (post.id, "http://localhost/x", 422, "target_unverifiable"),
        (post.id, "https://internal.local/x", 422, "target_unverifiable"),
        (9999, TARGET_URL, 404, "Post not found"),
        (draft.id, TARGET_URL, 404, "Post not found"),
        (future.id, TARGET_URL, 404, "Post not found"),
    ]
    for post_id, target, expected_status, detail in cases:
        response = await client.post(
            "/api/admin/webmention-outbox",
            json={"post_id": post_id, "target_url": target},
            headers=auth_headers,
        )
        assert response.status_code == expected_status, (post_id, target, response.text)
        assert response.json()["error"]["message"] == detail, response.text
    for post_id in (9999, draft.id, future.id):
        response = await client.post(f"/api/admin/webmention-outbox/posts/{post_id}/resend", headers=auth_headers)
        assert response.status_code == 404, response.text
        assert response.json()["error"]["message"] == "Post not found"
        retry = await client.post(
            f"/api/admin/webmention-outbox/posts/{post_id}/retry-failed",
            headers=auth_headers,
        )
        assert retry.status_code == 404, retry.text
        assert retry.json()["error"]["message"] == "Post not found"
    assert (await db_session.execute(select(models.WebmentionOutbox))).scalars().all() == []


@pytest.mark.usefixtures("outbox_enabled")
async def test_outbox_concurrent_insert_race_keeps_loaded_objects_usable(client, db_session, auth_headers, monkeypatch):
    """Losing the unique-insert race must not expire post/current_user and 500."""
    post = await _add_post(db_session, slug="race-post", title="Race Post")
    post_id = post.id
    target = "https://target.example/race"
    now = datetime.now(UTC).replace(tzinfo=None)
    winner = models.WebmentionOutbox(
        post_id=post_id,
        source_url="https://blog.example/posts/race-post",
        target_url=target,
        status="failed",
        attempts=1,
        last_attempt_at=now,
        updated_at=now,
    )
    db_session.add(winner)
    await db_session.commit()
    winner_id = winner.id
    monkeypatch.setattr(
        webmention_outbox,
        "deliver_webmention",
        lambda _source, _target: DeliveryResult(
            endpoint_url="https://target.example/webmention",
            response_status=202,
        ),
    )
    real_execute = db_session.execute
    missed = {"v": False}

    def is_outbox_select(stmt) -> bool:
        return "webmention_outbox" in str(stmt)

    async def miss_first_outbox_execute(stmt, *args, **kwargs):
        if not missed["v"] and is_outbox_select(stmt):
            missed["v"] = True
            return await real_execute(select(models.WebmentionOutbox).where(False))
        return await real_execute(stmt, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", miss_first_outbox_execute)
    response = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post_id, "target_url": target},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == winner_id
    assert body["attempts"] == 2
    assert body["status"] == "sent"


@pytest.mark.usefixtures("outbox_enabled")
async def test_outbox_records_success_and_retries_same_row(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session)
    await db_session.commit()
    calls: list[tuple[str, str]] = []

    def fake_deliver(source: str, target: str) -> DeliveryResult:
        calls.append((source, target))
        return DeliveryResult(endpoint_url="https://target.example/webmention", response_status=202)

    monkeypatch.setattr(webmention_outbox, "deliver_webmention", fake_deliver)

    response = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": TARGET_URL + "#section"},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["status"] == "sent"
    assert item["attempts"] == 1
    assert item["post_slug"] == "hello"
    assert item["post_title"] == "Hello Post"
    assert item["source_url"] == "https://blog.example/posts/hello"
    assert item["target_url"] == TARGET_URL
    assert item["endpoint_url"] == "https://target.example/webmention"
    assert item["response_status"] == 202
    assert item["last_error"] is None
    assert item["last_attempt_at"] is not None
    assert calls == [("https://blog.example/posts/hello", TARGET_URL)]

    listed = (await client.get("/api/admin/webmention-outbox", headers=auth_headers)).json()
    assert listed["total"] == 1
    assert listed["total_pages"] == 1
    assert listed["items"][0]["id"] == item["id"]
    sent_only = (await client.get("/api/admin/webmention-outbox?status=sent", headers=auth_headers)).json()
    assert sent_only["total"] == 1
    failed_only = (await client.get("/api/admin/webmention-outbox?status=failed", headers=auth_headers)).json()
    assert failed_only["total"] == 0
    assert failed_only["total_pages"] == 0

    retried = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": TARGET_URL},
        headers=auth_headers,
    )
    assert retried.status_code == 200
    assert retried.json()["id"] == item["id"]
    assert retried.json()["attempts"] == 2
    count = (await db_session.execute(select(func.count()).select_from(models.WebmentionOutbox))).scalar()
    assert count == 1

    audits = (
        (await db_session.execute(select(models.AuditLog).where(models.AuditLog.action == "webmention.send")))
        .scalars()
        .all()
    )
    assert len(audits) == 2
    assert json.loads(audits[0].metadata_json)["status"] == "sent"


@pytest.mark.usefixtures("outbox_enabled")
async def test_outbox_records_failures_and_retry_clears_error(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session)
    await db_session.commit()

    def failing_deliver(_source: str, _target: str) -> DeliveryResult:
        raise WebmentionOutboxError("no_webmention_endpoint", 422)

    monkeypatch.setattr(webmention_outbox, "deliver_webmention", failing_deliver)
    first = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": TARGET_URL},
        headers=auth_headers,
    )
    assert first.status_code == 200
    assert first.json()["status"] == "failed"
    assert first.json()["attempts"] == 1
    assert first.json()["last_error"] == "no_webmention_endpoint"
    assert first.json()["endpoint_url"] is None
    assert first.json()["response_status"] is None
    assert (await client.get("/api/admin/webmention-outbox?status=failed", headers=auth_headers)).json()["total"] == 1

    def ok_deliver(_source: str, _target: str) -> DeliveryResult:
        return DeliveryResult(endpoint_url="https://target.example/wm", response_status=200)

    monkeypatch.setattr(webmention_outbox, "deliver_webmention", ok_deliver)
    second = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": TARGET_URL},
        headers=auth_headers,
    )
    assert second.status_code == 200
    assert second.json()["status"] == "sent"
    assert second.json()["attempts"] == 2
    assert second.json()["last_error"] is None
    assert second.json()["response_status"] == 200

    def explode(_source: str, _target: str) -> DeliveryResult:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(webmention_outbox, "deliver_webmention", explode)
    third = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": TARGET_URL},
        headers=auth_headers,
    )
    assert third.status_code == 200
    assert third.json()["status"] == "failed"
    assert third.json()["last_error"] == "delivery_failed"
    assert third.json()["attempts"] == 3


@pytest.mark.usefixtures("outbox_enabled")
async def test_outbox_lists_external_link_candidates_with_delivery_status(
    client, db_session, auth_headers, monkeypatch
):
    draft = await _add_post(db_session, slug="candidate-draft", published=False)
    post = await _add_post(
        db_session,
        slug="candidate-post",
        content=(
            "See [One](https://one.example/a#frag), "
            "[same-origin](https://blog.example/posts/candidate-post), "
            "[Two](https://two.example/b?x=1), [duplicate](https://one.example/a), "
            "[mail](mailto:hi@example.com), [relative](/posts/other), "
            "`[code](https://code.example/x)`\n\n"
            "```\n[fenced](https://fenced.example/y)\n```\n"
            '<a href="https://three.example/c">Raw</a>'
        ),
    )
    await db_session.commit()
    monkeypatch.setattr(
        webmention_outbox,
        "deliver_webmention",
        lambda source, target: DeliveryResult(endpoint_url="https://target.example/wm", response_status=202),
    )
    sent = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": "https://one.example/a"},
        headers=auth_headers,
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent"

    assert (
        await client.get(
            f"/api/admin/webmention-outbox/posts/{draft.id}/candidates",
            headers=auth_headers,
        )
    ).status_code == 404
    assert (
        await client.get(
            "/api/admin/webmention-outbox/posts/9999/candidates",
            headers=auth_headers,
        )
    ).status_code == 404
    response = await client.get(
        f"/api/admin/webmention-outbox/posts/{post.id}/candidates",
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["post_id"] == post.id
    assert body["post_slug"] == "candidate-post"
    assert body["items"] == [
        {
            "target_url": "https://one.example/a",
            "outbox_status": "sent",
            "attempts": 1,
        },
        {
            "target_url": "https://two.example/b?x=1",
            "outbox_status": None,
            "attempts": 0,
        },
        {
            "target_url": "https://three.example/c",
            "outbox_status": None,
            "attempts": 0,
        },
    ]
    monkeypatch.setattr(webmention_outbox, "MAX_CANDIDATE_TARGETS", 2)
    capped = await client.get(
        f"/api/admin/webmention-outbox/posts/{post.id}/candidates",
        headers=auth_headers,
    )
    assert capped.status_code == 200
    assert [item["target_url"] for item in capped.json()["items"]] == [
        "https://one.example/a",
        "https://two.example/b?x=1",
    ]


@pytest.mark.usefixtures("outbox_enabled")
async def test_outbox_sends_delete_notices_only_after_unpublish(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session)
    await db_session.commit()
    other_target = "https://other.example/article"
    calls: list[tuple[str, str]] = []
    fail_targets: set[str] = {other_target}

    def fake_deliver(source: str, target: str) -> DeliveryResult:
        calls.append((source, target))
        if target in fail_targets:
            raise WebmentionOutboxError("no_webmention_endpoint", 422)
        return DeliveryResult(endpoint_url="https://target.example/wm", response_status=202)

    monkeypatch.setattr(webmention_outbox, "deliver_webmention", fake_deliver)
    first = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": TARGET_URL},
        headers=auth_headers,
    )
    assert first.status_code == 200 and first.json()["status"] == "sent"
    second = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": other_target},
        headers=auth_headers,
    )
    assert second.status_code == 200 and second.json()["status"] == "failed"

    still_public = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/delete-notices",
        headers=auth_headers,
    )
    assert still_public.status_code == 422
    assert still_public.json()["error"]["message"] == "Unpublish the post before sending deletion notices"
    assert len(calls) == 2

    post.published = False
    await db_session.commit()
    missing = await client.post(
        "/api/admin/webmention-outbox/posts/9999/delete-notices",
        headers=auth_headers,
    )
    assert missing.status_code == 404
    notices = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/delete-notices",
        headers=auth_headers,
    )
    assert notices.status_code == 200, notices.text
    payload = notices.json()
    assert payload["post_id"] == post.id
    assert payload["post_slug"] == "hello"
    assert payload["attempted"] == 1
    assert payload["sent"] == 1
    assert payload["failed"] == 0
    assert [item["target_url"] for item in payload["items"]] == [TARGET_URL]
    assert payload["items"][0]["attempts"] == 2
    assert calls == [
        ("https://blog.example/posts/hello", TARGET_URL),
        ("https://blog.example/posts/hello", other_target),
        ("https://blog.example/posts/hello", TARGET_URL),
    ]
    audits = (
        (
            await db_session.execute(
                select(models.AuditLog)
                .where(models.AuditLog.action == "webmention.send")
                .order_by(models.AuditLog.id.asc())
            )
        )
        .scalars()
        .all()
    )
    assert len(audits) == 3
    assert json.loads(audits[-1].metadata_json)["delete_notice"] is True


@pytest.mark.usefixtures("outbox_enabled")
async def test_outbox_retries_failed_delete_notices_but_skips_never_delivered_targets(
    client, db_session, auth_headers, monkeypatch
):
    post = await _add_post(db_session)
    await db_session.commit()
    never_delivered = "https://never.example/article"
    calls: list[tuple[str, str]] = []
    fail_targets: set[str] = {never_delivered}

    def fake_deliver(source: str, target: str) -> DeliveryResult:
        calls.append((source, target))
        if target in fail_targets:
            raise WebmentionOutboxError("no_webmention_endpoint", 422)
        return DeliveryResult(endpoint_url="https://target.example/wm", response_status=201)

    monkeypatch.setattr(webmention_outbox, "deliver_webmention", fake_deliver)
    sent = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": TARGET_URL},
        headers=auth_headers,
    )
    assert sent.status_code == 200 and sent.json()["status"] == "sent"
    failed = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": never_delivered},
        headers=auth_headers,
    )
    assert failed.status_code == 200 and failed.json()["status"] == "failed"
    assert failed.json()["endpoint_url"] is None

    post.published = False
    await db_session.commit()
    fail_targets = {never_delivered, TARGET_URL}
    first = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/delete-notices",
        headers=auth_headers,
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["attempted"] == 1
    assert body["sent"] == 0
    assert body["failed"] == 1
    assert [item["target_url"] for item in body["items"]] == [TARGET_URL]
    assert body["items"][0]["endpoint_url"] == "https://target.example/wm"

    fail_targets = set()
    second = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/delete-notices",
        headers=auth_headers,
    )
    assert second.status_code == 200, second.text
    body2 = second.json()
    assert body2["attempted"] == 1
    assert body2["sent"] == 1
    assert body2["failed"] == 0
    assert [item["target_url"] for item in body2["items"]] == [TARGET_URL]
    assert calls == [
        ("https://blog.example/posts/hello", TARGET_URL),
        ("https://blog.example/posts/hello", never_delivered),
        ("https://blog.example/posts/hello", TARGET_URL),
        ("https://blog.example/posts/hello", TARGET_URL),
    ]


@pytest.mark.usefixtures("outbox_enabled")
async def test_outbox_resends_update_notifications_only_to_sent_targets(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session)
    await db_session.commit()
    other_target = "https://other.example/article"
    calls: list[tuple[str, str]] = []
    fail_targets: set[str] = {other_target}

    def fake_deliver(source: str, target: str) -> DeliveryResult:
        calls.append((source, target))
        if target in fail_targets:
            raise WebmentionOutboxError("no_webmention_endpoint", 422)
        return DeliveryResult(endpoint_url="https://target.example/wm", response_status=202)

    monkeypatch.setattr(webmention_outbox, "deliver_webmention", fake_deliver)
    first = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": TARGET_URL},
        headers=auth_headers,
    )
    assert first.status_code == 200 and first.json()["status"] == "sent"
    second = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": other_target},
        headers=auth_headers,
    )
    assert second.status_code == 200 and second.json()["status"] == "failed"

    resend = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/resend",
        headers=auth_headers,
    )
    assert resend.status_code == 200, resend.text
    payload = resend.json()
    assert payload["post_id"] == post.id
    assert payload["post_slug"] == "hello"
    assert payload["attempted"] == 1
    assert payload["sent"] == 1
    assert payload["failed"] == 0
    assert [item["target_url"] for item in payload["items"]] == [TARGET_URL]
    assert payload["items"][0]["attempts"] == 2

    fail_targets = {TARGET_URL}
    failed_resend = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/resend",
        headers=auth_headers,
    )
    assert failed_resend.status_code == 200, failed_resend.text
    failed_payload = failed_resend.json()
    assert failed_payload["attempted"] == 1
    assert failed_payload["sent"] == 0
    assert failed_payload["failed"] == 1
    assert failed_payload["items"][0]["status"] == "failed"
    assert failed_payload["items"][0]["last_error"] == "no_webmention_endpoint"

    empty = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/resend",
        headers=auth_headers,
    )
    assert empty.status_code == 200
    assert empty.json()["attempted"] == 0
    assert empty.json()["items"] == []
    source = "https://blog.example/posts/hello"
    assert calls == [
        (source, TARGET_URL),
        (source, other_target),
        (source, TARGET_URL),
        (source, TARGET_URL),
    ]
    audits = (
        (await db_session.execute(select(models.AuditLog).where(models.AuditLog.action == "webmention.send")))
        .scalars()
        .all()
    )
    assert len(audits) == 4
    assert json.loads(audits[-1].metadata_json)["resend"] is True


@pytest.mark.usefixtures("outbox_enabled")
async def test_outbox_retries_only_failed_targets_in_bulk(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session)
    await db_session.commit()
    target_one = "https://one.example/article"
    target_two = "https://two.example/article"
    fail_targets: set[str] = {TARGET_URL, target_two}
    calls: list[tuple[str, str]] = []

    def fake_deliver(source: str, target: str) -> DeliveryResult:
        calls.append((source, target))
        if target in fail_targets:
            raise WebmentionOutboxError("no_webmention_endpoint", 422)
        return DeliveryResult(endpoint_url="https://target.example/wm", response_status=202)

    monkeypatch.setattr(webmention_outbox, "deliver_webmention", fake_deliver)
    for target in (TARGET_URL, target_one, target_two):
        response = await client.post(
            "/api/admin/webmention-outbox",
            json={"post_id": post.id, "target_url": target},
            headers=auth_headers,
        )
        assert response.status_code == 200, response.text

    fail_targets = {target_two}
    retried = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/retry-failed",
        headers=auth_headers,
    )
    assert retried.status_code == 200, retried.text
    payload = retried.json()
    assert payload["post_id"] == post.id
    assert payload["post_slug"] == "hello"
    assert payload["attempted"] == 2
    assert payload["sent"] == 1
    assert payload["failed"] == 1
    assert [item["target_url"] for item in payload["items"]] == [TARGET_URL, target_two]
    assert payload["items"][0]["status"] == "sent"
    assert payload["items"][0]["attempts"] == 2
    assert payload["items"][1]["status"] == "failed"
    assert payload["items"][1]["attempts"] == 2
    assert payload["items"][1]["last_error"] == "no_webmention_endpoint"

    fail_targets = set()
    retried_again = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/retry-failed",
        headers=auth_headers,
    )
    assert retried_again.status_code == 200, retried_again.text
    second_payload = retried_again.json()
    assert second_payload["attempted"] == 1
    assert second_payload["sent"] == 1
    assert second_payload["failed"] == 0
    assert [item["target_url"] for item in second_payload["items"]] == [target_two]
    assert second_payload["items"][0]["attempts"] == 3

    empty = await client.post(
        f"/api/admin/webmention-outbox/posts/{post.id}/retry-failed",
        headers=auth_headers,
    )
    assert empty.status_code == 200
    assert empty.json()["attempted"] == 0
    assert empty.json()["items"] == []

    source = "https://blog.example/posts/hello"
    assert calls == [
        (source, TARGET_URL),
        (source, target_one),
        (source, target_two),
        (source, TARGET_URL),
        (source, target_two),
        (source, target_two),
    ]
    audits = (
        (
            await db_session.execute(
                select(models.AuditLog)
                .where(models.AuditLog.action == "webmention.send")
                .order_by(models.AuditLog.id.asc())
            )
        )
        .scalars()
        .all()
    )
    assert len(audits) == 6
    assert json.loads(audits[3].metadata_json)["retry_failed"] is True
    assert json.loads(audits[4].metadata_json)["retry_failed"] is True
    assert json.loads(audits[5].metadata_json)["retry_failed"] is True


@pytest.mark.usefixtures("outbox_enabled")
async def test_outbox_entry_can_be_removed_with_audit_record(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session)
    await db_session.commit()
    monkeypatch.setattr(
        webmention_outbox,
        "deliver_webmention",
        lambda source, target: DeliveryResult(endpoint_url="https://target.example/wm", response_status=202),
    )
    sent = await client.post(
        "/api/admin/webmention-outbox",
        json={"post_id": post.id, "target_url": TARGET_URL},
        headers=auth_headers,
    )
    assert sent.status_code == 200, sent.text
    row_id = sent.json()["id"]
    by_post = await client.get(
        f"/api/admin/webmention-outbox?post_id={post.id}",
        headers=auth_headers,
    )
    assert by_post.status_code == 200, by_post.text
    assert by_post.json()["total"] == 1
    assert by_post.json()["items"][0]["id"] == row_id
    assert (await client.get("/api/admin/webmention-outbox?post_id=9999", headers=auth_headers)).json()["total"] == 0
    assert (await client.get("/api/admin/webmention-outbox?post_id=0", headers=auth_headers)).status_code == 422
    assert (await client.delete("/api/admin/webmention-outbox/9999", headers=auth_headers)).status_code == 404

    deleted = await client.delete(
        f"/api/admin/webmention-outbox/{row_id}",
        headers=auth_headers,
    )
    assert deleted.status_code == 204, deleted.text
    assert (await client.delete(f"/api/admin/webmention-outbox/{row_id}", headers=auth_headers)).status_code == 404
    listed = await client.get("/api/admin/webmention-outbox", headers=auth_headers)
    assert listed.json()["total"] == 0
    audits = (
        (await db_session.execute(select(models.AuditLog).where(models.AuditLog.action == "webmention.delete")))
        .scalars()
        .all()
    )
    assert len(audits) == 1
    assert json.loads(audits[0].metadata_json) == {
        "outbox_id": row_id,
        "post_id": post.id,
        "target_url": TARGET_URL,
        "status": "sent",
        "attempts": 1,
    }


@pytest.mark.usefixtures("outbox_enabled")
async def test_post_delete_purges_outbox_and_routes_are_rate_limited(client, db_session, auth_headers, monkeypatch):
    post = await _add_post(db_session)
    await db_session.commit()
    monkeypatch.setattr(
        webmention_outbox,
        "deliver_webmention",
        lambda _source, _target: DeliveryResult("https://target.example/wm", 202),
    )
    assert (
        await client.post(
            "/api/admin/webmention-outbox",
            json={"post_id": post.id, "target_url": TARGET_URL},
            headers=auth_headers,
        )
    ).status_code == 200
    deleted = await client.delete(f"/api/admin/posts/{post.id}", headers=auth_headers)
    assert deleted.status_code == 204
    assert (await db_session.execute(select(models.WebmentionOutbox))).scalars().all() == []
    registered = set(limiter._route_limits)
    assert "app.routers.webmention_outbox.list_webmention_outbox" in registered
    assert "app.routers.webmention_outbox.send_webmention_outbox" in registered
    assert "app.routers.webmention_outbox.resend_webmentions_for_post" in registered
    assert "app.routers.webmention_outbox.list_webmention_candidates" in registered
    assert "app.routers.webmention_outbox.delete_webmention_outbox_entry" in registered
    assert "app.routers.webmention_outbox.send_webmention_delete_notices" in registered
    assert "app.routers.webmention_outbox.retry_failed_webmentions_for_post" in registered


def test_discovery_parsers_support_link_header_and_html_relative_endpoints():
    assert (
        discover_endpoint_from_link_header(
            '<https://target.example/wm>; rel="webmention"', "https://target.example/post"
        )
        == "https://target.example/wm"
    )
    assert (
        discover_endpoint_from_link_header(
            '</other>; rel="other", </wm>; rel="nofollow webmention"',
            "https://target.example/post",
        )
        == "https://target.example/wm"
    )
    assert (
        discover_endpoint_from_link_header('<//target.example/wm>; rel="webmention"', "https://target.example/post")
        == "https://target.example/wm"
    )
    assert (
        discover_endpoint_from_link_header('<https://x.example/a>; rel="nofollow"', "https://target.example/post")
        is None
    )
    assert discover_endpoint_from_link_header(None, "https://target.example/post") is None

    html = '<html><head><link rel="webmention" href="/endpoint"></head><body><a rel="nofollow webmention" href="https://other.example/wm">x</a></body></html>'
    assert discover_endpoint_from_html(html, "https://target.example/post") == "https://target.example/endpoint"
    assert (
        discover_endpoint_from_html(
            '<html><head><link href="/endpoint" rel="webmention"></head></html>',
            "https://target.example/post",
        )
        == "https://target.example/endpoint"
    )
    assert discover_endpoint_from_html("<html><body>none</body></html>", "https://target.example/post") is None
    assert discover_endpoint_from_html("", "https://target.example/post") is None


def test_fetch_target_page_redirects_and_ssrf_guards(monkeypatch):
    monkeypatch.setattr(settings, "site_url", "https://blog.example")
    valid = parse_external_url("https://target.example/article")
    assert valid.canonical == "https://target.example/article"

    with pytest.raises(WebmentionOutboxError) as exc:
        parse_external_url("ftp://target.example/x")
    assert exc.value.detail == "invalid_target"
    with pytest.raises(WebmentionOutboxError) as exc:
        parse_external_url("https://blog.example/posts/hello")
    assert exc.value.detail == "target_must_be_external"

    calls: list[str] = []

    def fake_request(parsed, _ip):
        calls.append(parsed.canonical)
        if len(calls) == 1:
            return _FetchResponse(302, "text/html", "https://internal.example/x", b"")
        return _FetchResponse(
            200,
            "text/html",
            None,
            b"<link rel='webmention' href='/wm'>",
            '<https://target.example/wm>; rel="webmention"',
        )

    def fake_resolve(parsed):
        if parsed.hostname == "internal.example":
            raise WebmentionError("source_unverifiable", 422)
        return "93.184.216.34"

    monkeypatch.setattr(webmention_outbox, "_request_once", fake_request)
    monkeypatch.setattr(webmention_outbox, "_resolve_public_ip", fake_resolve)
    with pytest.raises(WebmentionOutboxError) as exc:
        fetch_target_page(TARGET_URL)
    assert exc.value.detail == "target_unverifiable"
    assert calls == ["https://target.example/article"]

    calls.clear()
    monkeypatch.setattr(
        webmention_outbox,
        "_request_once",
        lambda _parsed, _ip: _FetchResponse(
            200,
            "text/html",
            None,
            b"<html>x</html>",
            '<https://target.example/wm>; rel="webmention"',
        ),
    )
    page = fetch_target_page(TARGET_URL)
    assert page.html == "<html>x</html>"
    assert page.link_header == '<https://target.example/wm>; rel="webmention"'
    assert page.final_url == "https://target.example/article"

    monkeypatch.setattr(
        webmention_outbox,
        "_request_once",
        lambda _parsed, _ip: _FetchResponse(404, "text/html", None, b"not found"),
    )
    with pytest.raises(WebmentionOutboxError):
        fetch_target_page(TARGET_URL)

    monkeypatch.setattr(
        webmention_outbox,
        "_request_once",
        lambda _parsed, _ip: _FetchResponse(302, "text/html", None, b""),
    )
    with pytest.raises(WebmentionOutboxError):
        fetch_target_page(TARGET_URL)


def test_deliver_webmention_discovers_html_endpoint_and_posts(monkeypatch):
    seen: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        webmention_outbox,
        "fetch_target_page",
        lambda url: FetchedTargetPage(
            final_url=url,
            content_type="text/html",
            link_header=None,
            html='<link rel="webmention" href="/wm">',
        ),
    )

    def fake_post(endpoint, source, target):
        seen.append((endpoint.canonical, source, target))
        return 202

    monkeypatch.setattr(webmention_outbox, "post_webmention", fake_post)
    result = deliver_webmention("https://blog.example/posts/hello", TARGET_URL)
    assert result == DeliveryResult("https://target.example/wm", 202)
    assert seen == [("https://target.example/wm", "https://blog.example/posts/hello", TARGET_URL)]


def test_post_webmention_encodes_form_and_maps_rejections(monkeypatch):
    parsed = _parse_http_url("https://target.example/wm", field="target")
    captured: dict[str, object] = {}

    def fake_request(_p, _ip, *, method="GET", body=None, headers=None):
        captured.update(method=method, body=body, headers=headers)
        return _FetchResponse(202, "text/plain", None, b"accepted")

    monkeypatch.setattr(webmention_outbox, "_resolve_public_ip", lambda _p: "93.184.216.34")
    monkeypatch.setattr(webmention_outbox, "_request_once", fake_request)
    assert post_webmention(parsed, "https://blog.example/posts/hello", TARGET_URL) == 202
    assert captured["method"] == "POST"
    assert captured["headers"] == {"Content-Type": "application/x-www-form-urlencoded"}
    assert captured["body"] == (
        b"source=https%3A%2F%2Fblog.example%2Fposts%2Fhello&target=https%3A%2F%2Ftarget.example%2Farticle"
    )

    monkeypatch.setattr(
        webmention_outbox,
        "_request_once",
        lambda _p, _ip, **_kwargs: _FetchResponse(410, "text/plain", None, b""),
    )
    with pytest.raises(WebmentionOutboxError) as exc:
        post_webmention(parsed, "https://blog.example/posts/hello", TARGET_URL)
    assert exc.value.detail == "endpoint_rejected_410"

    def failing_request(_p, _ip, **_kwargs):
        raise WebmentionError("source_unverifiable", 422)

    monkeypatch.setattr(webmention_outbox, "_request_once", failing_request)
    with pytest.raises(WebmentionOutboxError) as exc:
        post_webmention(parsed, "https://blog.example/posts/hello", TARGET_URL)
    assert exc.value.detail == "endpoint_unverified"


def test_request_once_posts_form_body_against_local_server():
    received: dict[str, object] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            received["path"] = self.path
            received["content_type"] = self.headers.get("Content-Type")
            received["body"] = self.rfile.read(length)
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, _format, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        parsed = _parse_http_url(f"http://127.0.0.1:{server.server_address[1]}/wm", field="target")
        body = b"source=https%3A%2F%2Fblog.example%2Fposts%2Fhello&target=x"
        response = webmention_outbox._request_once(
            parsed,
            "127.0.0.1",
            method="POST",
            body=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert response.status == 202
        assert response.link_header is None
        assert received == {
            "path": "/wm",
            "content_type": "application/x-www-form-urlencoded",
            "body": body,
        }
    finally:
        server.shutdown()
        server.server_close()
