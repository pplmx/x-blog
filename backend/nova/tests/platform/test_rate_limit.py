"""Async shared rate-limit dependency tests (no live Valkey)."""

from __future__ import annotations

import time

import pytest
from fastapi import Request
from limits import parse
from slowapi.errors import RateLimitExceeded
from slowapi.wrappers import Limit

from app.infra import rate_limit
from app.infra.limiter import client_rate_key, limiter
from app.infra.rate_limit import enforce_shared_rate_limit


@pytest.fixture(autouse=True)
def _reset_limiter_state():
    rate_limit._LOCAL.clear()
    rate_limit._DEAD_UNTIL = 0.0
    rate_limit._REPORTED = False
    yield
    rate_limit._LOCAL.clear()
    rate_limit._DEAD_UNTIL = 0.0
    rate_limit._REPORTED = False


def _request(peer: str = "1.2.3.4", path: str = "/", method: str = "GET") -> Request:
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "scheme": "http",
            "server": ("test", 80),
            "client": (peer, 0),
            "headers": [],
        }
    )


def _limit(rate: str = "2/minute") -> Limit:
    return Limit(parse(rate), client_rate_key, None, False, None, None, None, 1, False)


async def test_local_window_allows_then_blocks():
    item = parse("2/minute")
    assert rate_limit._local_hit("scope", "client", item.amount, item.get_expiry())[0]
    assert rate_limit._local_hit("scope", "client", item.amount, item.get_expiry())[0]
    allowed, retry_after = rate_limit._local_hit("scope", "client", item.amount, item.get_expiry())
    assert not allowed
    assert 1 <= retry_after <= 60


async def test_hit_uses_local_fallback_when_client_is_missing(monkeypatch):
    monkeypatch.setattr(rate_limit, "get_client", lambda: None)
    item = parse("1/minute")
    assert (await rate_limit._hit(item, "scope", "client"))[0]
    assert not (await rate_limit._hit(item, "scope", "client"))[0]


async def test_hit_trips_the_breaker_on_a_redis_error(monkeypatch):
    class BrokenClient:
        async def eval(self, *_args, **_kwargs):
            raise RuntimeError("valkey down")

    monkeypatch.setattr(rate_limit, "get_client", lambda: BrokenClient())
    item = parse("5/minute")
    assert (await rate_limit._hit(item, "scope", "client"))[0]
    assert time.monotonic() < rate_limit._DEAD_UNTIL
    # The next call must not touch the broken client again during the breaker.
    assert (await rate_limit._hit(item, "scope", "client"))[0]


async def test_dependency_enforces_a_route_limit(monkeypatch):
    monkeypatch.setenv("VALKEY_URL", "redis://valkey:6379/0")
    monkeypatch.setattr(rate_limit, "get_client", lambda: None)

    async def endpoint() -> None:
        return None

    route = f"{endpoint.__module__}.{endpoint.__name__}"
    monkeypatch.setitem(limiter._route_limits, route, [_limit("2/minute")])
    request = _request()
    request.scope["endpoint"] = endpoint

    await enforce_shared_rate_limit(request)
    await enforce_shared_rate_limit(request)
    with pytest.raises(RateLimitExceeded):
        await enforce_shared_rate_limit(request)


async def test_dependency_uses_local_fallback_without_valkey(monkeypatch):
    monkeypatch.delenv("VALKEY_URL", raising=False)
    monkeypatch.setattr(rate_limit, "get_client", lambda: None)

    async def endpoint() -> None:
        return None

    route = f"{endpoint.__module__}.{endpoint.__name__}"
    monkeypatch.setitem(limiter._route_limits, route, [_limit("1/minute")])
    request = _request()
    request.scope["endpoint"] = endpoint

    await enforce_shared_rate_limit(request)
    with pytest.raises(RateLimitExceeded):
        await enforce_shared_rate_limit(request)


async def test_undecorated_get_uses_default_read_limit(monkeypatch):
    monkeypatch.setattr(rate_limit, "get_client", lambda: None)
    monkeypatch.setenv("RATE_LIMIT_READ_PER_MINUTE", "1")

    async def endpoint() -> None:
        return None

    request = _request(path="/api/posts")
    request.scope["endpoint"] = endpoint

    await enforce_shared_rate_limit(request)
    with pytest.raises(RateLimitExceeded):
        await enforce_shared_rate_limit(request)


async def test_health_probe_is_exempt_from_default_read_limit(monkeypatch):
    monkeypatch.setattr(rate_limit, "get_client", lambda: None)
    monkeypatch.setenv("RATE_LIMIT_READ_PER_MINUTE", "1")

    async def endpoint() -> None:
        return None

    request = _request(path="/health")
    request.scope["endpoint"] = endpoint

    await enforce_shared_rate_limit(request)
    await enforce_shared_rate_limit(request)


async def test_global_dependency_enforces_over_http(monkeypatch):
    """The dependency is actually mounted on the main app, not just unit-callable."""
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    monkeypatch.setenv("VALKEY_URL", "redis://valkey:6379/0")
    monkeypatch.setattr(rate_limit, "get_client", lambda: None)
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setitem(limiter._route_limits, "app.routers.health.health_check", [_limit("2/minute")])

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/health")).status_code == 200
        assert (await client.get("/health")).status_code == 200
        assert (await client.get("/health")).status_code == 429


async def test_hit_uses_redis_when_the_client_answers(monkeypatch):
    class FakeClient:
        def __init__(self):
            self.counts: dict[str, int] = {}

        async def eval(self, _script, _numkeys, key, ttl_ms):
            current = self.counts.get(key, 0) + 1
            self.counts[key] = current
            return [current, ttl_ms]

    fake = FakeClient()
    monkeypatch.setattr(rate_limit, "get_client", lambda: fake)
    item = parse("1/minute")
    assert (await rate_limit._hit(item, "scope", "client"))[0]
    allowed, retry_after = await rate_limit._hit(item, "scope", "client")
    assert not allowed
    assert 1 <= retry_after <= 60
    assert fake.counts


async def test_dependency_sees_a_slowapi_wrapped_endpoint(monkeypatch):
    """The route lookup must survive slowapi's decorator wrapper."""
    from fastapi import Depends, FastAPI
    from httpx import ASGITransport, AsyncClient

    monkeypatch.setenv("VALKEY_URL", "redis://valkey:6379/0")
    monkeypatch.setattr(rate_limit, "get_client", lambda: None)
    monkeypatch.setattr(limiter, "enabled", False)

    mini = FastAPI(dependencies=[Depends(enforce_shared_rate_limit)])

    @mini.get("/limited")
    @limiter.limit("2/minute")
    async def limited_endpoint(request: Request):
        del request
        return {"ok": True}

    async with AsyncClient(transport=ASGITransport(app=mini), base_url="http://test") as client:
        assert (await client.get("/limited")).status_code == 200
        assert (await client.get("/limited")).status_code == 200
        assert (await client.get("/limited")).status_code == 429
