"""Default-off WebSub publisher contract tests."""

from datetime import datetime

from app import models
from app.services import websub


async def _post(db, *, slug: str, published: bool = True, publish_at: datetime | None = None) -> models.Post:
    post = models.Post(
        title=f"WebSub {slug}",
        slug=slug,
        content="body",
        excerpt="excerpt",
        published=published,
        publish_at=publish_at,
    )
    db.add(post)
    await db.flush()
    await db.commit()
    return post


def test_websub_disabled_by_default(monkeypatch):
    monkeypatch.delenv("WEBSUB_HUB_URL", raising=False)
    monkeypatch.delenv("WEBSUB_TOPIC_URL", raising=False)
    monkeypatch.delenv("WEBSUB_ENABLED", raising=False)
    assert websub.hub_url() == ""
    assert websub.feed_link_header() is None


def test_websub_enabled_flag_can_force_disable(monkeypatch):
    monkeypatch.setenv("WEBSUB_HUB_URL", "https://hub.example/")
    monkeypatch.setenv("WEBSUB_ENABLED", "false")
    assert websub.hub_url() == ""
    assert websub.feed_link_header() is None

    monkeypatch.setenv("WEBSUB_ENABLED", "true")
    assert websub.hub_url() == "https://hub.example/"
    assert websub.feed_link_header() is not None


async def test_not_configured_skips_without_stamping(db_session, monkeypatch):
    monkeypatch.delenv("WEBSUB_HUB_URL", raising=False)
    post = await _post(db_session, slug="websub-disabled")
    sent: list[tuple[str, str]] = []

    summary = await websub.publish_websub(
        db_session,
        sender=lambda hub, topic: sent.append((hub, topic)),
    )
    assert summary == {"published": 0, "skipped": True, "reason": "not_configured"}
    assert sent == []
    refreshed = await db_session.get(models.Post, post.id)
    assert refreshed.websub_notified_at is None


async def test_publishes_visible_pending_posts_once_and_leaves_future_scheduled(db_session, monkeypatch):
    monkeypatch.setenv("WEBSUB_HUB_URL", "https://hub.example/")
    monkeypatch.setenv("WEBSUB_TOPIC_URL", "https://blog.example/rss/feed.xml")
    first = await _post(db_session, slug="websub-one")
    second = await _post(db_session, slug="websub-two")
    future = await _post(
        db_session,
        slug="websub-future",
        publish_at=datetime(2026, 3, 1, 12),
    )
    draft = await _post(db_session, slug="websub-draft", published=False)
    sent: list[tuple[str, str]] = []
    now = datetime(2026, 2, 1, 12)

    summary = await websub.publish_websub(
        db_session,
        now_naive=now,
        sender=lambda hub, topic: sent.append((hub, topic)),
    )
    assert summary == {
        "published": 2,
        "skipped": False,
        "topic": "https://blog.example/rss/feed.xml",
    }
    assert sent == [("https://hub.example/", "https://blog.example/rss/feed.xml")]
    await db_session.refresh(first)
    await db_session.refresh(second)
    await db_session.refresh(future)
    await db_session.refresh(draft)
    assert first.websub_notified_at == now
    assert second.websub_notified_at == now
    assert future.websub_notified_at is None
    assert draft.websub_notified_at is None

    retry = await websub.publish_websub(
        db_session,
        now_naive=now,
        sender=lambda hub, topic: sent.append((hub, topic)),
    )
    assert retry == {"published": 0, "skipped": True, "reason": "no_posts"}
    assert len(sent) == 1

    due = await websub.publish_websub(
        db_session,
        now_naive=datetime(2026, 3, 1, 13),
        sender=lambda hub, topic: sent.append((hub, topic)),
    )
    assert due["published"] == 1
    await db_session.refresh(future)
    assert future.websub_notified_at == datetime(2026, 3, 1, 13)


async def test_unpublish_then_republish_reannounces_post(db_session, monkeypatch):
    from app.services.post_lifecycle import apply_publish_transition

    monkeypatch.setenv("WEBSUB_HUB_URL", "https://hub.example/")
    post = await _post(db_session, slug="websub-republish")
    now = datetime(2026, 2, 1, 12)
    sent: list[tuple[str, str]] = []

    first = await websub.publish_websub(
        db_session,
        now_naive=now,
        sender=lambda hub, topic: sent.append((hub, topic)),
    )
    assert first["published"] == 1
    await db_session.refresh(post)
    assert post.websub_notified_at == now

    apply_publish_transition(post, before_status="published", published=False, now=now)
    await db_session.commit()
    await db_session.refresh(post)
    assert post.websub_notified_at is None

    apply_publish_transition(post, before_status="draft", published=True, now=now)
    await db_session.commit()
    second = await websub.publish_websub(
        db_session,
        now_naive=datetime(2026, 2, 1, 13),
        sender=lambda hub, topic: sent.append((hub, topic)),
    )
    assert second["published"] == 1
    assert len(sent) == 2


async def test_publish_does_not_stamp_post_hidden_while_hub_request_runs(db_session, monkeypatch):
    from sqlalchemy import select, update

    monkeypatch.setenv("WEBSUB_HUB_URL", "https://hub.example/")
    visible = await _post(db_session, slug="websub-visible-during-send")
    hidden = await _post(db_session, slug="websub-hidden-during-send")

    async def fake_to_thread(_fn, *_args, **_kwargs):
        await db_session.execute(
            update(models.Post)
            .where(models.Post.id == hidden.id)
            .values(published=False)
            .execution_options(synchronize_session=False)
        )
        await db_session.commit()
        return None

    monkeypatch.setattr(websub.asyncio, "to_thread", fake_to_thread)
    now = datetime(2026, 3, 1, 12)
    result = await websub.publish_websub(db_session, now_naive=now, sender=lambda *_a: None)
    assert result["published"] == 1
    stamps = dict(
        (
            await db_session.execute(
                select(models.Post.slug, models.Post.websub_notified_at).where(
                    models.Post.id.in_([visible.id, hidden.id])
                )
            )
        ).all()
    )
    assert stamps["websub-visible-during-send"] == now
    assert stamps["websub-hidden-during-send"] is None


async def test_scoped_and_excerpt_feeds_do_not_advertise_global_websub_topic(client, monkeypatch):
    monkeypatch.setenv("WEBSUB_HUB_URL", "https://hub.example/")
    full = await client.get("/rss/feed.xml")
    assert full.status_code == 200
    assert 'rel="hub"' in full.headers.get("link", "")
    excerpt = await client.get("/rss/feed.xml?full=false")
    assert excerpt.status_code == 200
    assert 'rel="hub"' not in excerpt.headers.get("link", "")
    lang = await client.get("/rss/feed.xml?lang=en")
    assert lang.status_code == 200
    assert 'rel="hub"' not in lang.headers.get("link", "")


async def test_hub_failure_keeps_posts_pending_for_retry(db_session, monkeypatch):
    monkeypatch.setenv("WEBSUB_HUB_URL", "https://hub.example/")
    monkeypatch.delenv("WEBSUB_TOPIC_URL", raising=False)
    post = await _post(db_session, slug="websub-retry")
    now = datetime(2026, 2, 1, 12)

    def fail(_hub, _topic):
        raise RuntimeError("hub down")

    failed = await websub.publish_websub(db_session, now_naive=now, sender=fail)
    assert failed == {"published": 0, "skipped": True, "reason": "hub_error"}
    refreshed = await db_session.get(models.Post, post.id)
    assert refreshed.websub_notified_at is None

    calls: list[tuple[str, str]] = []
    ok = await websub.publish_websub(
        db_session,
        now_naive=now,
        sender=lambda hub, topic: calls.append((hub, topic)),
    )
    assert ok["published"] == 1
    assert calls == [("https://hub.example/", "http://localhost:3000/rss/feed.xml")]


async def test_feed_link_header_advertises_configured_hub(client, monkeypatch):
    monkeypatch.delenv("WEBSUB_HUB_URL", raising=False)
    plain = await client.get("/rss/feed.xml")
    assert plain.status_code == 200
    assert "link" not in plain.headers

    monkeypatch.setenv("WEBSUB_HUB_URL", "https://hub.example/")
    monkeypatch.setenv("WEBSUB_TOPIC_URL", "https://blog.example/rss/feed.xml")
    response = await client.get("/rss/feed.xml")
    assert response.status_code == 200
    assert response.headers["link"] == (
        '<https://blog.example/rss/feed.xml>; rel="self", <https://hub.example/>; rel="hub"'
    )
