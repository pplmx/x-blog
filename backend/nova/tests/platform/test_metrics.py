"""Queue metrics endpoint and Prometheus rendering."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.infra import metrics


async def test_metrics_is_disabled_without_a_token(client, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", None)
    response = await client.get("/metrics")
    assert response.status_code == 404


async def test_metrics_requires_the_bearer_token(client, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "scrape-secret")
    response = await client.get("/metrics")
    assert response.status_code == 401
    response = await client.get("/metrics", headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401


async def test_metrics_serves_app_series_on_sqlite(client, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "scrape-secret")
    response = await client.get("/metrics", headers={"Authorization": "Bearer scrape-secret"})
    assert response.status_code == 200
    assert "xblog_http_requests_total" in response.text
    assert "xblog_scheduled_posts_due" in response.text
    assert "xblog_scheduled_post_metrics_error 0" in response.text


async def test_metrics_emits_gauge_when_scheduled_render_fails(client, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "scrape-secret")

    async def boom(_db):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(metrics, "render_scheduled", boom)
    response = await client.get("/metrics", headers={"Authorization": "Bearer scrape-secret"})
    assert response.status_code == 200
    assert "# HELP xblog_scheduled_post_metrics_error" in response.text
    assert "xblog_scheduled_post_metrics_error 1" in response.text


async def test_render_emits_every_status_and_worker_heartbeat(monkeypatch):
    class Result:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

        def one(self):
            return self._rows[0]

    class FakeSession:
        async def execute(self, statement):
            if "procrastinate_jobs" in str(statement):
                return Result([("default", "todo", 3), ("default", "failed", 2)])
            return Result([(2, 7.5)])

    monkeypatch.setattr(metrics, "is_sqlite", False)
    body = await metrics.render(FakeSession())  # type: ignore[arg-type]
    assert 'xblog_queue_jobs{queue="default",status="todo"} 3' in body
    assert 'xblog_queue_jobs{queue="default",status="failed"} 2' in body
    assert 'xblog_queue_jobs{queue="default",status="cancelled"} 0' in body
    assert 'xblog_queue_jobs{queue="default",status="aborted"} 0' in body
    assert "xblog_workers 2" in body
    assert "xblog_worker_heartbeat_age_seconds 7.500" in body


async def test_render_reads_real_postgres_queue_tables(pg_scratch_engine, monkeypatch):
    if pg_scratch_engine is None:
        pytest.skip("needs TEST_DATABASE_URL pointing at PostgreSQL")
    monkeypatch.setattr(metrics, "is_sqlite", False)
    async with pg_scratch_engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS procrastinate_jobs, procrastinate_workers"))
        await conn.execute(text("CREATE TABLE procrastinate_jobs (queue_name text, status text)"))
        await conn.execute(text("CREATE TABLE procrastinate_workers (id bigint, last_heartbeat timestamptz)"))
        await conn.execute(
            text(
                "INSERT INTO procrastinate_jobs VALUES ('default', 'todo'), ('default', 'todo'), ('default', 'failed')"
            )
        )
        await conn.execute(text("INSERT INTO procrastinate_workers VALUES (1, now() - interval '2 seconds')"))
    async with AsyncSession(pg_scratch_engine) as session:
        body = await metrics.render(session)
    assert 'xblog_queue_jobs{queue="default",status="todo"} 2' in body
    assert 'xblog_queue_jobs{queue="default",status="failed"} 1' in body
    assert "xblog_workers 1" in body
    assert "xblog_worker_heartbeat_age_seconds" in body


async def test_metrics_include_request_series_and_skip_scrapes(client, monkeypatch):
    monkeypatch.setattr(settings, "metrics_token", "scrape-secret")
    await client.get("/health")
    first = (await client.get("/metrics", headers={"Authorization": "Bearer scrape-secret"})).text
    second = (await client.get("/metrics", headers={"Authorization": "Bearer scrape-secret"})).text
    assert 'xblog_http_requests_total{method="GET",path="/health",status="200"}' in first
    # A scrape is not application traffic and must not recurse into the
    # request counter.
    assert 'path="/metrics"' not in first
    assert 'path="/metrics"' not in second


def test_render_includes_search_route_series():
    from app.infra import observability

    observability.record_search_route("candidate", "candidate", 7, 12.5)
    body = observability.render()
    assert 'xblog_search_route_total{reason="candidate",route="candidate"}' in body
    assert "xblog_search_route_plan_seconds_count" in body
    assert "xblog_search_route_candidates_count" in body


async def test_render_scheduled_counts_due_posts(db_session):
    from datetime import UTC, datetime, timedelta

    from app import models

    past = (datetime.now(UTC) - timedelta(minutes=1)).replace(tzinfo=None)
    db_session.add(models.Post(title="due", slug="metrics-due", content="c", published=True, publish_at=past))
    await db_session.commit()
    body = await metrics.render_scheduled(db_session)
    assert "xblog_scheduled_posts_due" in body
    assert "xblog_scheduled_posts_due 1" in body


async def test_render_includes_app_and_queue_series(monkeypatch):
    class Result:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

        def one(self):
            return self._rows[0]

    class FakeSession:
        async def execute(self, statement):
            if "procrastinate_jobs" in str(statement):
                return Result([])
            return Result([(0, 0.0)])

    monkeypatch.setattr(metrics, "is_sqlite", False)
    from app.infra import observability

    assert "xblog_http_requests_total" in observability.render()
    assert "xblog_queue_jobs" in await metrics.render(FakeSession())  # type: ignore[arg-type]
