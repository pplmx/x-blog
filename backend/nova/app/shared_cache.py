"""Valkey-backed L2 cache behind the existing in-process L1 caches.

Every worker keeps its TTLCache as L1. A miss may be filled from Valkey, and
writes populate both layers. Invalidation does not delete L2 keys: it moves a
per-namespace version token (and broadcasts that token) so old keys age out by
their TTL while every worker reads the new namespace immediately. A Valkey
outage trips a short circuit breaker and serves from L1 only.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from typing import Any

from cachetools import TTLCache

from app.middleware.logging import get_logger
from app.observability import record_l2
from app.valkey import get_client

logger = get_logger(__name__)

_L1: dict[str, tuple[TTLCache[Any, Any, float], int]] = {}
_VERSIONS: dict[str, str] = {}
_TASKS: set[asyncio.Task[Any]] = set()
# In-flight cache fills, keyed by (namespace, repr(key)). Only active flights
# are retained; the owner removes its entry in the context manager's finally.
_FLIGHTS: dict[tuple[str, str], asyncio.Future[None]] = {}
_DEAD_UNTIL = 0.0
_REPORTED = False


def register(namespace: str, cache: TTLCache[Any, Any, float], ttl: int) -> None:
    """Bind a namespace to its L1 TTLCache and shared TTL."""
    _L1[namespace] = (cache, ttl)


def _version_key(namespace: str) -> str:
    return f"xblog:cache:version:{namespace}"


def _l2_key(namespace: str, token: str, key: Any) -> str:
    digest = hashlib.sha256(repr(key).encode()).hexdigest()
    return f"xblog:cache:{namespace}:{token}:{digest}"


def _lock_key(namespace: str, key: Any) -> str:
    digest = hashlib.sha256(repr(key).encode()).hexdigest()
    return f"xblog:cache:lock:{namespace}:{digest}"


def _trip(exc: Exception) -> None:
    global _DEAD_UNTIL, _REPORTED
    _DEAD_UNTIL = time.monotonic() + 30
    if not _REPORTED:
        logger.warning("shared cache unavailable; using L1 only: %s", exc)
        _REPORTED = True


def _schedule(coro: Any) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


async def _write_versions(tokens: Mapping[str, str]) -> None:
    client = get_client()
    if client is None:
        return
    try:
        for namespace, token in tokens.items():
            await client.set(_version_key(namespace), token)
    except Exception as exc:  # noqa: BLE001 — L2 is best-effort
        _trip(exc)


def bump(namespaces: list[str]) -> dict[str, str]:
    """Move local namespaces to new tokens and publish them to Valkey.

    Called from synchronous clear helpers; the remote SET is scheduled so the
    request path never waits for it.
    """
    tokens = {namespace: uuid.uuid4().hex for namespace in namespaces}
    _VERSIONS.update(tokens)
    if get_client() is not None:
        _schedule(_write_versions(tokens))
    return tokens


def set_versions(tokens: Mapping[str, str]) -> None:
    """Adopt the versions carried by a peer's pub/sub message."""
    _VERSIONS.update(tokens)


def reset_local_versions(namespaces: list[str]) -> None:
    """Legacy-message fallback: use unseen L2 keys rather than stale ones."""
    _VERSIONS.update({namespace: uuid.uuid4().hex for namespace in namespaces})


def clear_l1(namespaces: list[str]) -> None:
    for namespace in namespaces:
        entry = _L1.get(namespace)
        if entry is not None:
            entry[0].clear()


async def _version(namespace: str) -> str:
    if namespace in _VERSIONS:
        return _VERSIONS[namespace]
    client = get_client()
    if client is None or time.monotonic() < _DEAD_UNTIL:
        return "0"
    try:
        token = await client.get(_version_key(namespace))
    except Exception as exc:  # noqa: BLE001 — L2 is best-effort
        _trip(exc)
        return "0"
    version = str(token) if token else "0"
    # A bump may have landed while the L2 GET was in flight. Never overwrite
    # that newer local token with the older one we just read: doing so would
    # reopen the previous namespace and could serve pre-invalidation data.
    current = _VERSIONS.get(namespace)
    if current is not None:
        return current
    _VERSIONS[namespace] = version
    return version


async def version(namespace: str) -> str:
    """Capture the namespace token before producing a cache value.

    Pass the returned token to ``set_value(..., expected_version=token)`` so a
    fill that raced an invalidation is rejected instead of being published
    under the new namespace.
    """
    return await _version(namespace)


async def acquire_lock(namespace: str, key: Any, ttl_ms: int = 5_000) -> str | None:
    """Try a short Valkey lock for a cache fill.

    Returns the owner token, an empty string when another worker holds it, or
    None when Valkey is disabled/unavailable (local single-flight still
    protects this worker).
    """
    client = get_client()
    if client is None or time.monotonic() < _DEAD_UNTIL:
        return None
    token = uuid.uuid4().hex
    try:
        acquired = await client.set(_lock_key(namespace, key), token, nx=True, px=max(1, ttl_ms))
    except Exception as exc:  # noqa: BLE001 — L2 is best-effort
        _trip(exc)
        return None
    return token if acquired else ""


async def release_lock(namespace: str, key: Any, token: str | None) -> None:
    """Release a fill lock only if this worker still owns it."""
    if not token:
        return
    client = get_client()
    if client is None:
        return
    try:
        lock_key = _lock_key(namespace, key)
        if await client.get(lock_key) == token:
            await client.delete(lock_key)
    except Exception as exc:  # noqa: BLE001 — lock expiry is the safety net
        _trip(exc)


@asynccontextmanager
async def single_flight(namespace: str, key: Any) -> AsyncGenerator[None]:
    """Serialize cache fills for one namespace/key within this process.

    Callers must re-check the cache inside the context. A waiter that arrives
    while another task fills the key waits for that fill, then re-checks L1/L2
    instead of issuing the same expensive query. Cross-worker stampedes still
    need an L2 lock or stale-while-revalidate; this is the cheap first line of
    defense and never blocks independent keys.
    """
    token = (namespace, repr(key))
    loop = asyncio.get_running_loop()
    while True:
        existing = _FLIGHTS.get(token)
        if existing is None:
            break
        await existing
    flight: asyncio.Future[None] = loop.create_future()
    _FLIGHTS[token] = flight
    try:
        yield
    finally:
        _FLIGHTS.pop(token, None)
        if not flight.done():
            flight.set_result(None)


async def get(namespace: str, key: Any) -> Any | None:
    """L1 hit, else L2 read-through (populating L1), else None."""
    entry = _L1.get(namespace)
    if entry is None:
        return None
    cache, _ttl = entry
    cached = cache.get(key)
    if cached is not None:
        return cached
    client = get_client()
    if client is None or time.monotonic() < _DEAD_UNTIL:
        record_l2(namespace, "disabled")
        return None
    version = await _version(namespace)
    try:
        raw = await client.get(_l2_key(namespace, version, key))
    except Exception as exc:  # noqa: BLE001 — L2 is best-effort
        record_l2(namespace, "error")
        _trip(exc)
        return None
    if raw is None:
        record_l2(namespace, "miss")
        return None
    try:
        value = json.loads(raw)
    except Exception as exc:  # noqa: BLE001 — stale/corrupt L2 data is a miss
        record_l2(namespace, "error")
        _trip(exc)
        return None
    record_l2(namespace, "hit")
    # A write may have bumped the namespace while this L2 read was in flight.
    # Populating L1 with the now-old value would resurrect it past the clear.
    if _VERSIONS.get(namespace) != version:
        return None
    cache[key] = value
    return value


async def set_value(namespace: str, key: Any, value: Any, *, expected_version: str | None = None) -> bool:
    """Publish a value to L1/L2 and report whether it was still current.

    ``expected_version`` must be the token captured *before* the value was
    produced (``await version(namespace)``). If an invalidation bumped the
    namespace in the meantime, the value is stale: publishing it under the new
    token would resurrect pre-write data for the whole TTL, so the write is
    rejected. Omitting the token is only safe for seeding a value that did not
    come from a database read (tests, fixtures).
    """
    entry = _L1.get(namespace)
    if entry is None:
        return False
    cache, ttl = entry
    if expected_version is None:
        expected_version = await _version(namespace)
    # No await between this check and the L1 assignment: an asyncio task cannot
    # interleave a bump/clear in between, so a rejected fill never lands in L1.
    if _VERSIONS.get(namespace, expected_version) != expected_version:
        return False
    cache[key] = value
    client = get_client()
    if client is None or time.monotonic() < _DEAD_UNTIL:
        return True
    try:
        await client.set(_l2_key(namespace, expected_version, key), json.dumps(value), ex=ttl)
    except Exception as exc:  # noqa: BLE001 — L2 is best-effort
        _trip(exc)
    return True


async def delete(namespace: str, key: Any) -> None:
    entry = _L1.get(namespace)
    if entry is None:
        return
    entry[0].pop(key, None)
    client = get_client()
    if client is None or time.monotonic() < _DEAD_UNTIL:
        return
    version = await _version(namespace)
    try:
        await client.delete(_l2_key(namespace, version, key))
    except Exception as exc:  # noqa: BLE001 — L2 is best-effort
        _trip(exc)
