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


async def test_publish_fanout_task_runs_the_internal_fanout(monkeypatch):
    calls: list[int] = []

    async def fake_fanout(post_id: int) -> dict[str, object]:
        calls.append(post_id)
        return {"post_id": post_id}

    monkeypatch.setattr(tasks, "_publish_fanout", fake_fanout)
    assert await tasks.publish_fanout(post_id=9) == {"post_id": 9}
    assert calls == [9]


async def test_comment_approval_fanout_task_runs_internal_batch(monkeypatch):
    calls: list[list[int]] = []

    async def fake_fanout(comment_ids: list[int]) -> int:
        calls.append(comment_ids)
        return len(comment_ids)

    monkeypatch.setattr(tasks, "_comment_approval_fanout", fake_fanout)
    assert await tasks.comment_approval_fanout(comment_ids=[2, 4]) == 2
    assert calls == [[2, 4]]


async def test_retry_new_post_push_task_runs_internal_retry(monkeypatch):
    calls: list[tuple[int, list[str]]] = []

    async def fake_retry(post_id: int, endpoints: list[str]) -> dict[str, int]:
        calls.append((post_id, endpoints))
        return {"sent": len(endpoints), "failed": 0, "removed": 0, "skipped": 0}

    monkeypatch.setattr(tasks, "_retry_new_post_push", fake_retry)
    result = await tasks.retry_new_post_push(post_id=3, endpoints=["https://push.example.com/a"])
    assert result["sent"] == 1
    assert calls == [(3, ["https://push.example.com/a"])]


async def test_worker_refuses_sqlite():
    """Procrastinate's job tables are Postgres-only; fail before opening a pool."""
    with pytest.raises(SystemExit, match="PostgreSQL"):
        await worker.main()


async def test_fanout_schedulers_enqueue_when_async_enabled(monkeypatch):
    from types import SimpleNamespace

    from app.services import fanout_scheduling

    calls: list[tuple[str, dict[str, object]]] = []

    async def record(attribute: str, kwargs: dict[str, object]) -> None:
        calls.append((attribute, kwargs))

    for attribute in ("publish_fanout", "comment_approval_fanout", "retry_new_post_push"):
        monkeypatch.setattr(
            tasks,
            attribute,
            SimpleNamespace(
                defer_async=lambda _attribute=attribute, **kwargs: record(_attribute, kwargs),
            ),
        )

    monkeypatch.delenv("NOTIFICATION_FANOUT_ASYNC", raising=False)
    assert await fanout_scheduling.enqueue_publish_fanout(1) is False
    assert calls == []

    monkeypatch.setenv("NOTIFICATION_FANOUT_ASYNC", "true")
    assert await fanout_scheduling.enqueue_publish_fanout(1) is True
    assert await fanout_scheduling.enqueue_comment_approval_fanout([2, 3]) is True
    assert await fanout_scheduling.enqueue_new_post_push_retry(4, ["https://push.example.com/a"]) is True
    assert calls == [
        ("publish_fanout", {"post_id": 1}),
        ("comment_approval_fanout", {"comment_ids": [2, 3]}),
        ("retry_new_post_push", {"post_id": 4, "endpoints": ["https://push.example.com/a"]}),
    ]


async def test_fanout_scheduler_falls_back_when_enqueue_fails(monkeypatch):
    from types import SimpleNamespace

    from app.services import fanout_scheduling

    async def boom(**_kwargs: object) -> None:
        raise RuntimeError("queue down")

    monkeypatch.setenv("NOTIFICATION_FANOUT_ASYNC", "1")
    monkeypatch.setattr(tasks, "publish_fanout", SimpleNamespace(defer_async=boom))
    assert await fanout_scheduling.enqueue_publish_fanout(1) is False
