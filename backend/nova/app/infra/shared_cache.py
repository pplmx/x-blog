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
from contextlib import asynccontextmanager, suppress
from typing import Any

from cachetools import TTLCache

from app.infra.observability import record_l2
from app.infra.valkey import get_client
from app.middleware.logging import get_logger

logger = get_logger(__name__)

_L1: dict[str, tuple[TTLCache[Any, Any, float], int]] = {}
_VERSIONS: dict[str, str] = {}
_PENDING_VERSIONS: dict[str, str] = {}
_VERSION_WRITER_TASK: asyncio.Task[None] | None = None
_VERSION_RETRY_HANDLE: asyncio.TimerHandle | None = None
_CIRCUIT_BREAKER_SECONDS = 30.0
# In-flight cache fills, keyed by (namespace, repr(key)). Only active flights
# are retained; the owner removes its entry in the context manager's finally.
_FLIGHTS: dict[tuple[str, str], asyncio.Future[None]] = {}
_DEAD_UNTIL = 0.0
_REPORTED = False
_VERSION_CHECKED: dict[str, float] = {}
_VERSION_CHECK_INTERVAL = 5.0
# Highest token timestamp ever generated/observed per namespace, guarding
# invalidation versions from local clock backward steps.
_VERSION_TS_FLOOR: dict[str, int] = {}


def reset_state() -> None:
    """Reset version/outage bookkeeping (tests and full-cache flushes)."""
    global _DEAD_UNTIL, _REPORTED, _VERSION_WRITER_TASK, _VERSION_RETRY_HANDLE
    if _VERSION_WRITER_TASK is not None and not _VERSION_WRITER_TASK.done():
        _VERSION_WRITER_TASK.cancel()
    _VERSION_WRITER_TASK = None
    if _VERSION_RETRY_HANDLE is not None:
        _VERSION_RETRY_HANDLE.cancel()
    _VERSION_RETRY_HANDLE = None
    _PENDING_VERSIONS.clear()
    _VERSIONS.clear()
    _VERSION_CHECKED.clear()
    _VERSION_TS_FLOOR.clear()
    _DEAD_UNTIL = 0.0
    _REPORTED = False


def resync() -> None:
    """Requeue local versions after a Valkey reconnect without dropping them.

    Unwritten bumps made during the outage remain newer than what L2 holds; the
    compare-and-set writer publishes them, and clearing the check timestamps
    forces each namespace to revalidate against L2 on next use.
    """
    global _DEAD_UNTIL, _REPORTED
    _DEAD_UNTIL = 0.0
    _REPORTED = False
    _VERSION_CHECKED.clear()
    if _VERSIONS:
        _queue_version_writes(dict(_VERSIONS))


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
    _DEAD_UNTIL = time.monotonic() + _CIRCUIT_BREAKER_SECONDS
    if not _REPORTED:
        logger.warning("shared cache unavailable; using L1 only: %s", exc)
        _REPORTED = True


def _schedule_version_retry(delay: float) -> None:
    """Retry pending version writes once the circuit breaker reopens."""
    global _VERSION_RETRY_HANDLE
    if _VERSION_RETRY_HANDLE is not None:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    def _retry() -> None:
        global _VERSION_RETRY_HANDLE
        _VERSION_RETRY_HANDLE = None
        _ensure_version_writer()

    _VERSION_RETRY_HANDLE = loop.call_later(max(0.01, delay), _retry)


def _ensure_version_writer() -> None:
    """Start the coalescing version writer if there is pending work."""
    global _VERSION_WRITER_TASK, _VERSION_RETRY_HANDLE
    if not _PENDING_VERSIONS:
        return
    client = get_client()
    if client is None:
        return
    remaining = _DEAD_UNTIL - time.monotonic()
    if remaining > 0:
        _schedule_version_retry(remaining + 0.01)
        return
    if _VERSION_WRITER_TASK is not None and not _VERSION_WRITER_TASK.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _VERSION_RETRY_HANDLE is not None:
        _VERSION_RETRY_HANDLE.cancel()
        _VERSION_RETRY_HANDLE = None
    _VERSION_WRITER_TASK = loop.create_task(_flush_pending_versions())


def _queue_version_writes(tokens: Mapping[str, str]) -> None:
    """Merge version writes so a burst of clears issues one key set per namespace."""
    for namespace, token in tokens.items():
        pending = _PENDING_VERSIONS.get(namespace)
        if pending is None or _is_newer_token(token, pending):
            _PENDING_VERSIONS[namespace] = token
    _ensure_version_writer()


async def _write_version_cas(client: Any, namespace: str, token: str) -> None:
    """Set an L2 version key only if the incoming token is newer.

    A compare-and-set via WATCH/MULTI avoids two concurrent clear helpers (or a
    reconnect replay) overwriting a newer timestamp token with an older one.
    """
    key = _version_key(namespace)
    if not hasattr(client, "pipeline"):
        await client.set(key, token)
        return
    from redis.exceptions import WatchError

    # WATCH can abort when another worker writes the version key between our
    # GET and EXEC. Dropping the token on that benign race loses the newest
    # invalidation from L2 (peers could keep reading the old cache key), so
    # retry a few times against the updated value; if contention still wins,
    # queue the token again for the coalescing writer instead of tripping the
    # L2 breaker.
    for attempt in range(5):
        async with client.pipeline(transaction=True) as pipe:
            try:
                await pipe.watch(key)
                current = await pipe.get(key)
                if current is not None and not _is_newer_token(token, str(current)):
                    await pipe.unwatch()
                    return
                pipe.multi()
                pipe.set(key, token)
                await pipe.execute()
                return
            except WatchError:
                await asyncio.sleep(0.01 * (attempt + 1))
    pending = _PENDING_VERSIONS.get(namespace)
    if pending is None or _is_newer_token(token, pending):
        _PENDING_VERSIONS[namespace] = token


async def _flush_pending_versions() -> None:
    global _VERSION_WRITER_TASK
    try:
        while _PENDING_VERSIONS:
            client = get_client()
            if client is None or time.monotonic() < _DEAD_UNTIL:
                return
            batch = dict(_PENDING_VERSIONS)
            _PENDING_VERSIONS.clear()
            try:
                for namespace, token in batch.items():
                    await _write_version_cas(client, namespace, token)
            except Exception as exc:  # noqa: BLE001 — L2 is best-effort
                # Put tokens back unless a newer bump appeared while writing.
                for namespace, token in batch.items():
                    pending = _PENDING_VERSIONS.get(namespace)
                    if pending is None or _is_newer_token(pending, token):
                        _PENDING_VERSIONS[namespace] = token
                _trip(exc)
                return
    finally:
        _VERSION_WRITER_TASK = None
        if _PENDING_VERSIONS and get_client() is not None:
            remaining = _DEAD_UNTIL - time.monotonic()
            if remaining <= 0:
                with suppress(RuntimeError):
                    asyncio.get_running_loop().call_soon(_ensure_version_writer)
            else:
                _schedule_version_retry(remaining + 0.01)


async def drain_tasks(timeout: float = 2.0) -> None:
    """Flush coalesced L2 version writes before shutdown."""
    writer = _VERSION_WRITER_TASK
    if writer is None or writer.done():
        return
    try:
        await asyncio.wait_for(asyncio.shield(writer), timeout=timeout)
    except TimeoutError:
        writer.cancel()
        await asyncio.gather(writer, return_exceptions=True)


def bump(namespaces: list[str]) -> dict[str, str]:
    """Move local namespaces to new tokens and publish them to Valkey.

    Called from synchronous clear helpers; the remote SET is scheduled so the
    request path never waits for it. Tokens carry a nanosecond prefix so they
    sort monotonically; peer messages carrying an older token can never regress
    a namespace and reopen a previous L2 key.
    """
    now = time.monotonic()
    base_ns = time.time_ns()
    tokens: dict[str, str] = {}
    for namespace in namespaces:
        ts = max(base_ns, _VERSION_TS_FLOOR.get(namespace, 0) + 1)
        _VERSION_TS_FLOOR[namespace] = ts
        tokens[namespace] = f"{ts:020d}-{uuid.uuid4().hex}"
    _VERSIONS.update(tokens)
    for namespace in namespaces:
        _VERSION_CHECKED[namespace] = now
    if get_client() is not None:
        _queue_version_writes(tokens)
    return tokens


def _token_timestamp(token: str) -> int | None:
    head, sep, _rest = token.partition("-")
    if sep and len(head) == 20 and head.isdigit():
        return int(head)
    return None


def _is_newer_token(token: str, current: str) -> bool:
    incoming_ts = _token_timestamp(token)
    current_ts = _token_timestamp(current)
    if incoming_ts is not None and current_ts is not None:
        return incoming_ts > current_ts
    # Legacy/test tokens without timestamps from peer invalidation are adopted
    # as before; local in-flight reads handle that case separately.
    return incoming_ts is not None or current_ts is None


def set_versions(tokens: Mapping[str, str]) -> None:
    """Adopt peer tokens only when they are newer than the local namespace."""
    now = time.monotonic()
    for namespace, token in tokens.items():
        current = _VERSIONS.get(namespace)
        if current is None or _is_newer_token(token, current):
            _VERSIONS[namespace] = token
            _VERSION_CHECKED[namespace] = now
            ts = _token_timestamp(token)
            if ts is not None:
                _VERSION_TS_FLOOR[namespace] = max(_VERSION_TS_FLOOR.get(namespace, 0), ts)


async def _version(namespace: str) -> str:
    now = time.monotonic()
    current = _VERSIONS.get(namespace)
    if current is not None and now - _VERSION_CHECKED.get(namespace, 0.0) < _VERSION_CHECK_INTERVAL:
        return current
    client = get_client()
    if client is None or time.monotonic() < _DEAD_UNTIL:
        return current if current is not None else "0"
    try:
        token = await client.get(_version_key(namespace))
    except Exception as exc:  # noqa: BLE001 — L2 is best-effort
        _trip(exc)
        return current if current is not None else "0"
    version = str(token) if token else "0"
    current = _VERSIONS.get(namespace)
    # A bump may have landed while the L2 GET was in flight, and a missed
    # pub/sub message means L2 can be newer than this worker's memory. Keep
    # the newer token and drop L1 values written under the old namespace.
    if current is not None:
        current_ts = _token_timestamp(current)
        incoming_ts = _token_timestamp(version)
        keep_current = (
            (incoming_ts is None and current_ts is not None)
            or (current_ts is None and version != current)
            or (incoming_ts is not None and current_ts is not None and incoming_ts <= current_ts)
            or version == current
        )
        if keep_current:
            _VERSION_CHECKED[namespace] = now
            return current
    if current is not None and version != current:
        entry = _L1.get(namespace)
        if entry is not None:
            entry[0].clear()
    _VERSIONS[namespace] = version
    _VERSION_CHECKED[namespace] = now
    ts = _token_timestamp(version)
    if ts is not None:
        _VERSION_TS_FLOOR[namespace] = max(_VERSION_TS_FLOOR.get(namespace, 0), ts)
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
    """Release a fill lock atomically only if this worker still owns it."""
    if not token:
        return
    client = get_client()
    if client is None:
        return
    try:
        from redis.exceptions import WatchError

        lock_key = _lock_key(namespace, key)
        async with client.pipeline(transaction=True) as pipe:
            try:
                await pipe.watch(lock_key)
                owner = await pipe.get(lock_key)
                if owner == token:
                    pipe.multi()
                    pipe.delete(lock_key)
                    await pipe.execute()
                else:
                    await pipe.unwatch()
            except WatchError:
                pass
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
        # Periodically revalidate the namespace token on L1 hits so a worker
        # that missed a pub/sub invalidation converges after the check window.
        if time.monotonic() - _VERSION_CHECKED.get(namespace, 0.0) >= _VERSION_CHECK_INTERVAL:
            await _version(namespace)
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
