"""Optional Valkey connection for shared runtime state.

Valkey is Redis-compatible, so the async client speaks the Redis protocol.
The connection is optional: if ``VALKEY_URL`` is unset or the server is
unreachable, the app keeps its in-process caches and logs a warning. When it
is connected, cache-clearing writes are published on a pub/sub channel so the
other uvicorn workers drop their local copies immediately instead of waiting
for their TTLs.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import redis.asyncio as redis

from app.middleware.logging import get_logger

logger = get_logger(__name__)

INVALIDATION_CHANNEL = "xblog:cache:invalidate"
_CACHE_TASK_SET: set[asyncio.Task[Any]] = set()
_client: redis.Redis | None = None
_listener: asyncio.Task[None] | None = None


def _normalize_url(uri: str) -> str:
    """Accept both valkey:// and redis:// spellings for the same wire protocol."""
    if uri.startswith("valkey://"):
        return "redis://" + uri[len("valkey://") :]
    return uri


def get_client() -> redis.Redis | None:
    """The live Valkey client, or None when shared state is disabled/unavailable."""
    return _client


async def init_valkey() -> None:
    """Connect and ping once; leave the app on local fallbacks if that fails."""
    global _client
    uri = os.getenv("VALKEY_URL", "").strip()
    if not uri:
        logger.info("valkey_disabled")
        return
    timeout = float(os.getenv("VALKEY_TIMEOUT", "0.5"))
    client = redis.from_url(
        _normalize_url(uri),
        decode_responses=True,
        socket_connect_timeout=timeout,
        socket_timeout=timeout,
        retry_on_timeout=False,
    )
    try:
        await client.ping()
    except Exception as exc:  # noqa: BLE001 — an optional dependency must not stop startup
        logger.warning("valkey_unavailable: %s", exc)
        await client.aclose()
        return
    _client = client
    logger.info("valkey_connected")


async def _publish(message: str) -> None:
    client = _client
    if client is None:
        return
    try:
        await client.publish(INVALIDATION_CHANNEL, message)
    except Exception as exc:  # noqa: BLE001 — invalidation is best-effort
        logger.warning("valkey_publish_failed: %s", exc)


def publish_invalidation(message: str = "*") -> None:
    """Publish a cache invalidation from synchronous cache-clear helpers.

    Clear functions run inside request handlers (and repository writes), i.e.
    with a running loop; schedule the publish there. Calls from a sync test or
    a worker without a loop are no-ops, which also keeps the in-memory test
    suite independent of a live server.
    """
    if _client is None:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_publish(message))
    _CACHE_TASK_SET.add(task)
    task.add_done_callback(_CACHE_TASK_SET.discard)


async def _listen(on_invalidate: Callable[[str], None]) -> None:
    """Reconnect-and-listen loop; survives a Valkey restart without app restart."""
    while True:
        client = _client
        if client is None:
            return
        pubsub = client.pubsub()
        try:
            await pubsub.subscribe(INVALIDATION_CHANNEL)
            async for message in pubsub.listen():
                if message.get("type") == "message":
                    on_invalidate(str(message.get("data", "")))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — retry after a transient outage
            logger.warning("valkey_invalidation_listener_failed: %s", exc)
            await asyncio.sleep(5)
        finally:
            with suppress(Exception):
                await pubsub.aclose()


async def start_invalidation_listener(on_invalidate: Callable[[str], None]) -> None:
    """Start the pub/sub listener once Valkey is known to be reachable."""
    global _listener
    if _client is None or _listener is not None:
        return
    _listener = asyncio.create_task(_listen(on_invalidate))
    logger.info("valkey_invalidation_listener_started")


async def close_valkey() -> None:
    """Cancel the listener and close the client during application shutdown."""
    global _client, _listener
    if _listener is not None:
        _listener.cancel()
        with suppress(asyncio.CancelledError):
            await _listener
        _listener = None
    for task in list(_CACHE_TASK_SET):
        task.cancel()
    _CACHE_TASK_SET.clear()
    if _client is not None:
        await _client.aclose()
        _client = None
        logger.info("valkey_closed")
