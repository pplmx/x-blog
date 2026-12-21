"""Live Valkey integration tests.

Skipped unless ``VALKEY_URL`` points at a running Valkey/Redis. CI starts a
``valkey/valkey:9-alpine`` service and sets the URL; locally run
``valkey-server --port 6380 --save "" --appendonly no`` and set
``VALKEY_URL=redis://127.0.0.1:6380/0``.
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest
from limits import parse

from app.infra import rate_limit, shared_cache, valkey
from app.infra.cache import invalidate_from_peer, posts_list_cache

pytestmark = pytest.mark.skipif(not os.getenv("VALKEY_URL"), reason="VALKEY_URL is not configured")


@pytest.fixture(autouse=True)
async def _reset_live_state():
    await valkey.close_valkey()
    rate_limit._LOCAL.clear()
    rate_limit._DEAD_UNTIL = 0.0
    rate_limit._REPORTED = False
    yield
    await valkey.close_valkey()


async def test_fixed_window_counts_and_expires_in_valkey():
    await valkey.init_valkey()
    client = valkey.get_client()
    assert client is not None

    scope = f"live-window:{os.getpid()}:{time.time_ns()}"
    item = parse("2/minute")
    assert (await rate_limit._hit(item, scope, "client"))[0]
    assert (await rate_limit._hit(item, scope, "client"))[0]
    allowed, retry_after = await rate_limit._hit(item, scope, "client")
    assert not allowed
    assert 1 <= retry_after <= 60

    ttl = await client.pttl(rate_limit._redis_key(scope, "client"))
    assert ttl > 0
    await client.delete(rate_limit._redis_key(scope, "client"))


async def test_invalidation_pubsub_delivers_through_a_live_connection():
    await valkey.init_valkey()
    client = valkey.get_client()
    assert client is not None

    received: list[str] = []
    await valkey.start_invalidation_listener(received.append)
    for _ in range(100):
        subscribers = await client.pubsub_numsub(valkey.INVALIDATION_CHANNEL)
        if subscribers and subscribers[0][1]:
            break
        await asyncio.sleep(0.01)

    await valkey._publish("posts")
    for _ in range(100):
        if received:
            break
        await asyncio.sleep(0.01)
    assert received == ["posts"]


async def test_shared_cache_round_trips_through_live_valkey():
    await valkey.init_valkey()
    assert valkey.get_client() is not None
    posts_list_cache.clear()
    shared_cache._VERSIONS.pop("posts", None)
    key = ("live-cache", time.time_ns())
    value = {"items": [{"id": 1}], "pagination": {"total": 1}}

    await shared_cache.set_value("posts", key, value)
    posts_list_cache.clear()
    assert await shared_cache.get("posts", key) == value

    shared_cache.bump(["posts"])
    posts_list_cache.clear()
    assert await shared_cache.get("posts", key) is None


async def test_peer_invalidation_clears_l1_and_adopts_the_new_version():
    await valkey.init_valkey()
    assert valkey.get_client() is not None
    key = ("live-invalidation", time.time_ns())
    posts_list_cache[key] = {"items": ["stale"]}
    shared_cache._VERSIONS["posts"] = "old"

    received: list[str] = []
    await valkey.start_invalidation_listener(received.append)
    client = valkey.get_client()
    assert client is not None
    for _ in range(100):
        subscribers = await client.pubsub_numsub(valkey.INVALIDATION_CHANNEL)
        if subscribers and subscribers[0][1]:
            break
        await asyncio.sleep(0.01)

    payload = '{"scope": "posts", "versions": {"posts": "new-version"}}'
    await valkey._publish(payload)
    for _ in range(100):
        if received:
            break
        await asyncio.sleep(0.01)
    assert received == [payload]
    invalidate_from_peer(payload)
    assert key not in posts_list_cache
    assert shared_cache._VERSIONS["posts"] == "new-version"
    assert await shared_cache.get("posts", key) is None
