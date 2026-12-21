"""Unit tests for the Procrastinate worker healthcheck."""

from __future__ import annotations

from app import worker_health


def test_healthcheck_rejects_non_postgres(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./aurora.db")
    assert worker_health.check() is False


def test_healthcheck_reports_a_recent_heartbeat(monkeypatch):
    class FakeResult:
        def fetchone(self):
            return (1,)

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, _query, *_params):
            return FakeResult()

    monkeypatch.setenv("DATABASE_URL", "postgresql://worker:test@db/xblog")
    monkeypatch.setattr(worker_health.psycopg, "connect", lambda *_a, **_k: FakeConnection())
    assert worker_health.check() is True
