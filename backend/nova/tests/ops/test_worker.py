"""Procrastinate periodic-task wiring tests (no worker or Postgres needed)."""

from __future__ import annotations

import pytest

from app import worker
from app.ops import tasks


async def test_scheduled_posts_task_runs_the_sweep(monkeypatch):
    calls: list[object] = []

    async def fake_sweep() -> int:
        calls.append(object())
        return 2

    monkeypatch.setattr(tasks, "notify_due_scheduled_posts", fake_sweep)
    assert await tasks.scheduled_posts_fanout(timestamp=0) == 2
    assert len(calls) == 1


async def test_weekly_digest_task_runs_the_digest(monkeypatch):
    async def fake_digest() -> dict[str, object]:
        return {"emails_sent": 1}

    monkeypatch.setattr(tasks, "send_weekly_digest", fake_digest)
    assert await tasks.weekly_digest(timestamp=0) == {"emails_sent": 1}


async def test_monthly_reading_recap_task_runs_the_recap(monkeypatch):
    async def fake_recap() -> dict[str, object]:
        return {"emails_sent": 1}

    monkeypatch.setattr(tasks, "send_monthly_reading_recap", fake_recap)
    assert await tasks.monthly_reading_recap(timestamp=0) == {"emails_sent": 1}


async def test_websub_publish_task_runs_the_publisher(monkeypatch):
    async def fake_publish() -> dict[str, object]:
        return {"published": 1}

    monkeypatch.setattr(tasks, "publish_websub_pending", fake_publish)
    assert await tasks.websub_publish(timestamp=0) == {"published": 1}


def test_periodic_registry_registers_all_jobs():
    jobs = {entry.task.name: entry.cron for entry in tasks.app.periodic_registry.periodic_tasks.values()}
    assert jobs == {
        "xblog.scheduled_posts_fanout": "* * * * *",
        "xblog.weekly_digest": "0 8 * * 1",
        "xblog.monthly_reading_recap": "0 9 1 * *",
        "xblog.websub_publish": "* * * * *",
    }


async def test_worker_refuses_sqlite():
    """Procrastinate's job tables are Postgres-only; fail before opening a pool."""
    with pytest.raises(SystemExit, match="PostgreSQL"):
        await worker.main()
