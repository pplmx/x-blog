"""AI daily quota: unlimited default, local fallback, Valkey path, and breaker."""

from __future__ import annotations

import time

import pytest

from app.services import ai_quota


@pytest.fixture(autouse=True)
def _reset_quota(monkeypatch):
    ai_quota._LOCAL.clear()
    ai_quota._DEAD_UNTIL = 0.0
    ai_quota._REPORTED = False
    monkeypatch.setattr(ai_quota, "get_client", lambda: None)
    yield
    ai_quota._LOCAL.clear()
    ai_quota._DEAD_UNTIL = 0.0
    ai_quota._REPORTED = False


async def test_zero_or_negative_limit_is_unlimited():
    for limit in (0, -5):
        for _ in range(3):
            assert await ai_quota.consume_ai_quota(limit) is True
    assert not ai_quota._LOCAL


async def test_local_fallback_counts_per_utc_day(monkeypatch):
    day = {"value": "2026-12-19"}
    monkeypatch.setattr(ai_quota, "_utc_day", lambda: day["value"])
    assert await ai_quota.consume_ai_quota(2) is True
    assert await ai_quota.consume_ai_quota(2) is True
    assert await ai_quota.consume_ai_quota(2) is False

    day["value"] = "2026-12-20"
    assert await ai_quota.consume_ai_quota(2) is True


async def test_redis_path_uses_shared_counter_with_expiry(monkeypatch):
    calls: list[tuple[str, int]] = []

    class FakeClient:
        def __init__(self):
            self.counts: dict[str, int] = {}

        async def eval(self, _script, numkeys, key, ttl):
            assert numkeys == 1
            calls.append((key, ttl))
            current = self.counts.get(key, 0) + 1
            self.counts[key] = current
            return current

    fake = FakeClient()
    monkeypatch.setattr(ai_quota, "get_client", lambda: fake)
    assert await ai_quota.consume_ai_quota(2) is True
    assert await ai_quota.consume_ai_quota(2) is True
    assert await ai_quota.consume_ai_quota(2) is False
    assert len(calls) == 3
    assert calls[0][0].startswith("xblog:ai:quota:")
    assert calls[0][1] > 0
    assert not ai_quota._LOCAL


async def test_redis_failure_trips_breaker_and_uses_local_fallback(monkeypatch):
    calls = 0

    class BrokenClient:
        async def eval(self, *_args):
            nonlocal calls
            calls += 1
            raise RuntimeError("valkey down")

    monkeypatch.setattr(ai_quota, "get_client", lambda: BrokenClient())
    assert await ai_quota.consume_ai_quota(1) is True
    assert calls == 1
    assert time.monotonic() < ai_quota._DEAD_UNTIL
    assert await ai_quota.consume_ai_quota(1) is False
    assert calls == 1
