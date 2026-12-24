"""Optional Valkey connection for shared runtime state.

Valkey is Redis-compatible, so the async client speaks the Redis protocol.
The connection is optional: if ``VALKEY_URL`` is unset or the server is
unreachable, the app keeps its in-process caches and logs a warning. A
supervisor keeps retrying the configured URL, so a Valkey that is down at
startup (or restarts later) recovers without restarting the app.

When connected, cache-clearing writes are published on a pub/sub channel so
the other uvicorn workers drop their local copies immediately instead of
waiting for their TTLs.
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
_supervisor: asyncio.Task[None] | None = None
_on_invalidate: Callable[[str], None] | None = None
_uri: str | None = None
_needs_resync = False


def _normalize_url(uri: str) -> str:
    """Accept both valkey:// and redis:// spellings for the same wire protocol."""
    if uri.startswith("valkey://"):
        return "redis://" + uri[len("valkey://") :]
    return uri


def _timeout() -> float:
    return float(os.getenv("VALKEY_TIMEOUT", "0.5"))


def _reconnect_seconds() -> float:
    """Delay between reconnect attempts (tests lower it to milliseconds)."""
    return max(0.05, float(os.getenv("VALKEY_RECONNECT_SECONDS", "5")))


def get_client() -> redis.Redis | None:
    """The live Valkey client, or None when shared state is disabled/unavailable."""
    return _client


async def _connect(uri: str, timeout: float) -> redis.Redis | None:
    client = redis.from_url(
        uri,
        decode_responses=True,
        socket_connect_timeout=timeout,
        socket_timeout=timeout,
        retry_on_timeout=False,
    )
    try:
        await client.ping()
    except asyncio.CancelledError:
        with suppress(Exception):
            await client.aclose()
        raise
    except Exception as exc:  # noqa: BLE001 — an optional dependency must not stop startup
        logger.warning("valkey_unavailable: %s", exc)
        with suppress(Exception):
            await client.aclose()
        return None
    return client


def _ensure_listener() -> None:
    global _listener
    if _client is None or _on_invalidate is None:
        return
    if _listener is None or _listener.done():
        _listener = asyncio.create_task(_listen(_on_invalidate))
        logger.info("valkey_invalidation_listener_started")


async def _supervise() -> None:
    """Reconnect and restart the listener until the app shuts down."""
    while True:
        try:
            if _client is None and _uri is not None:
                client = await _connect(_uri, _timeout())
                if client is not None:
                    _set_client(client)
            _ensure_listener()
            await asyncio.sleep(_reconnect_seconds())
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — keep the supervisor alive
            logger.warning("valkey_supervisor_failed: %s", exc)
            await asyncio.sleep(_reconnect_seconds())


def _set_client(client: redis.Redis) -> None:
    global _client
    _client = client
    logger.info("valkey_connected")


async def init_valkey() -> None:
    """Connect once, then leave a supervisor retrying while Valkey is down."""
    global _needs_resync, _supervisor, _uri
    uri = os.getenv("VALKEY_URL", "").strip()
    if not uri:
        logger.info("valkey_disabled")
        return
    _uri = _normalize_url(uri)
    client = await _connect(_uri, _timeout())
    if client is not None:
        _set_client(client)
    else:
        _needs_resync = True
    if _supervisor is None or _supervisor.done():
        _supervisor = asyncio.create_task(_supervise())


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
    global _needs_resync
    resubscribed = False
    while True:
        client = _client
        if client is None:
            return
        pubsub = client.pubsub()
        try:
            await pubsub.subscribe(INVALIDATION_CHANNEL)
            if resubscribed or _needs_resync:
                # Messages published while disconnected were missed; flush local
                # unwritten versions and revalidate against L2 on next use.
                resubscribed = False
                _needs_resync = False
                on_invalidate("__resync__")
            async for message in pubsub.listen():
                if message.get("type") == "message":
                    on_invalidate(str(message.get("data", "")))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — retry after a transient outage
            resubscribed = True
            logger.warning("valkey_invalidation_listener_failed: %s", exc)
            await asyncio.sleep(_reconnect_seconds())
        finally:
            with suppress(Exception):
                await pubsub.aclose()


async def start_invalidation_listener(on_invalidate: Callable[[str], None]) -> None:
    """Register the callback and start the listener now or after reconnect."""
    global _on_invalidate
    _on_invalidate = on_invalidate
    _ensure_listener()


async def close_valkey() -> None:
    """Cancel the supervisor/listener and close the client during shutdown."""
    global _client, _listener, _supervisor, _on_invalidate, _uri, _needs_resync
    _client = None
    _on_invalidate = None
    _uri = None
    _needs_resync = False
    if _supervisor is not None:
        _supervisor.cancel()
        with suppress(asyncio.CancelledError):
            await _supervisor
        _supervisor = None
    if _listener is not None:
        _listener.cancel()
        with suppress(asyncio.CancelledError):
            await _listener
        _listener = None
    pending = list(_CACHE_TASK_SET)
    if pending:
        try:
            await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=2.0)
        except TimeoutError:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    _CACHE_TASK_SET.clear()
    client = _client
    _client = None
    _on_invalidate = None
    _uri = None
    if client is not None:
        await client.aclose()
        logger.info("valkey_closed")
