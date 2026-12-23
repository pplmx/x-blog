"""Async shared rate limiter backed by Valkey with a local fallback.

Slowapi's decorators remain the per-worker, in-process backstop (MemoryStorage)
and the source of truth for which routes carry which limits. This FastAPI
dependency enforces the same per-route limits through the async Valkey client,
so multiple uvicorn workers share one bucket without blocking the event loop.
A transport failure trips a 30-second circuit breaker to the same in-process
fallback, matching the availability contract of the cache client.
"""

from __future__ import annotations

import hashlib
import os
import time

from cachetools import TTLCache
from fastapi import Request
from limits import parse
from limits.limits import RateLimitItem
from redis.asyncio import Redis
from slowapi.errors import RateLimitExceeded
from slowapi.wrappers import Limit

from app.infra.limiter import RATE_LIMIT_READ, client_rate_key, limiter
from app.infra.valkey import get_client
from app.middleware.logging import get_logger

logger = get_logger(__name__)

# Fixed-window increment + expiry in one round trip. Redis and Valkey both
# support EVAL; PTTL is returned for the Retry-After/header path.
_INCR_WINDOW_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('PEXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('PTTL', KEYS[1])
return {current, ttl}
"""

# One entry per (scope, client, window bucket). The bucket is in the key, so a
# new window cannot see the previous window's count; the local TTL is only a
# memory bound for keys whose windows went cold.
_LOCAL: TTLCache[str, int] = TTLCache(maxsize=10000, ttl=3600)
_DEAD_UNTIL = 0.0
_REPORTED = False


def clear_local_rate_limit_store() -> None:
    """Drop all in-process buckets (tests isolate state between cases)."""
    _LOCAL.clear()


def _redis_key(scope: str, client_key: str) -> str:
    digest = hashlib.sha256(f"{scope}|{client_key}".encode()).hexdigest()
    return f"xblog:rl:{digest}"


def _local_hit(scope: str, client_key: str, amount: int, window: int) -> tuple[bool, int]:
    now = time.monotonic()
    bucket = int(now // window)
    key = f"{scope}|{client_key}|{bucket}"
    current = _LOCAL.get(key, 0) + 1
    _LOCAL[key] = current
    retry_after = max(1, window - int(now % window))
    return current <= amount, retry_after


async def _redis_hit(
    client: Redis,
    scope: str,
    client_key: str,
    amount: int,
    window: int,
) -> tuple[bool, int]:
    result = await client.eval(
        _INCR_WINDOW_LUA,
        1,
        _redis_key(scope, client_key),
        window * 1000,
    )
    current, ttl_ms = int(result[0]), int(result[1])
    return current <= amount, max(1, ttl_ms // 1000)


async def _hit(limit: RateLimitItem, scope: str, client_key: str) -> tuple[bool, int]:
    global _DEAD_UNTIL, _REPORTED
    window = limit.get_expiry()
    client = get_client()
    if client is not None and time.monotonic() >= _DEAD_UNTIL:
        try:
            allowed, retry_after = await _redis_hit(client, scope, client_key, limit.amount, window)
        except Exception as exc:  # noqa: BLE001 — any transport error trips the breaker
            _DEAD_UNTIL = time.monotonic() + 30
            if not _REPORTED:
                logger.warning("shared rate-limit storage unavailable; using local fallback: %s", exc)
                _REPORTED = True
        else:
            _REPORTED = False
            return allowed, retry_after
    return _local_hit(scope, client_key, limit.amount, window)


_DEFAULT_READ_EXEMPT_PREFIXES = (
    "/health",
    "/metrics",
    "/docs",
    "/redoc",
    "/openapi.json",
    # Authenticated admin/reader surfaces are not public browsing traffic:
    # letting a public burst exhaust their shared IP bucket can 429 admins.
    "/api/admin",
    "/api/reader",
)


def is_default_read_exempt(path: str) -> bool:
    """True when an undecorated GET/HEAD is outside the public read bucket."""
    return path.startswith(_DEFAULT_READ_EXEMPT_PREFIXES)


def _default_read_limit(amount: int) -> Limit:
    return Limit(
        parse(f"{amount}/minute"),
        client_rate_key,
        "default-read",
        False,
        None,
        None,
        None,
        1,
        False,
    )


async def enforce_shared_rate_limit(request: Request) -> None:
    """FastAPI dependency: enforce per-route and default read limits.

    Decorated routes use their slowapi limits through Valkey (with the local
    fixed-window fallback); undecorated public GET/HEAD routes get the default
    RATE_LIMIT_READ bucket so caching/browsing endpoints are not unthrottled.
    Health/metrics/docs endpoints stay exempt so probes never trip the bucket.
    """
    endpoint = request.scope.get("endpoint")
    if endpoint is None:
        return
    endpoint_name = f"{endpoint.__module__}.{endpoint.__name__}"
    route_limits = limiter._route_limits.get(endpoint_name)
    if not route_limits:
        if request.method.upper() not in {"GET", "HEAD"}:
            return
        if is_default_read_exempt(request.url.path):
            return
        try:
            amount = int(os.getenv("RATE_LIMIT_READ_PER_MINUTE", RATE_LIMIT_READ))
        except ValueError:
            amount = int(RATE_LIMIT_READ)
        if amount <= 0:
            return
        default_limit = _default_read_limit(amount)
        client_key = client_rate_key(request)
        if not client_key:
            return
        allowed, _retry_after = await _hit(default_limit.limit, "default-read:0", client_key)
        if not allowed:
            raise RateLimitExceeded(default_limit)
        return
    for index, lim in enumerate(route_limits):
        if lim.methods is not None and request.method.lower() not in lim.methods:
            continue
        if lim.is_exempt(request):
            continue
        client_key = lim.key_func(request)
        if not client_key:
            continue
        scope = f"{lim.scope if lim.scope else endpoint_name}:{index}"
        if lim.per_method:
            scope = f"{scope}:{request.method.lower()}"
        allowed, _retry_after = await _hit(lim.limit, scope, client_key)
        if not allowed:
            raise RateLimitExceeded(lim)
