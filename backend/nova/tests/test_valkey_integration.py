"""Live Valkey integration tests.

Skipped unless ``VALKEY_URL`` points at a running Valkey/Redis. CI starts a
``valkey/valkey:8-alpine`` service and sets the URL; locally run
``valkey-server --port 6380 --save "" --appendonly no`` and set
``VALKEY_URL=redis://127.0.0.1:6380/0``.
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest
from limits import parse

from app import rate_limit, valkey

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
