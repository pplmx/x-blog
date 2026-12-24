"""Valkey pub/sub invalidation tests (in-process fake server, no live Valkey)."""

import asyncio

import fakeredis.aioredis
import pytest

from app.infra import valkey


async def test_pubsub_invalidation_reaches_the_listener(monkeypatch):
    server = fakeredis.FakeServer()
    client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
    monkeypatch.setattr(valkey, "_client", client)

    received: list[str] = []
    task = asyncio.create_task(valkey._listen(received.append))
    try:
        # Wait for the subscription to be active before publishing.
        for _ in range(100):
            subscribers = await client.pubsub_numsub(valkey.INVALIDATION_CHANNEL)
            if subscribers and subscribers[0][1]:
                break
            await asyncio.sleep(0.01)
        await valkey._publish("*")
        for _ in range(100):
            if received:
                break
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await client.aclose()

    assert received == ["*"]


async def test_init_valkey_survives_an_unreachable_server(monkeypatch):
    """A configured-but-down Valkey must not stop startup; local fallbacks stay."""
    monkeypatch.setenv("VALKEY_URL", "redis://127.0.0.1:1/0")
    monkeypatch.setenv("VALKEY_TIMEOUT", "0.05")
    monkeypatch.setenv("VALKEY_RECONNECT_SECONDS", "0.05")
    try:
        await valkey.init_valkey()
        assert valkey.get_client() is None
    finally:
        await valkey.close_valkey()


async def test_supervisor_reconnects_and_starts_the_listener(monkeypatch):
    """A Valkey that was down at startup is picked up without an app restart."""
    fake = fakeredis.aioredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
    calls = 0

    async def fake_connect(_uri: str, _timeout: float):
        nonlocal calls
        calls += 1
        return fake if calls >= 2 else None

    monkeypatch.setattr(valkey, "_connect", fake_connect)
    monkeypatch.setenv("VALKEY_URL", "redis://valkey:6379/0")
    monkeypatch.setenv("VALKEY_TIMEOUT", "0.01")
    monkeypatch.setenv("VALKEY_RECONNECT_SECONDS", "0.05")
    received: list[str] = []
    try:
        await valkey.start_invalidation_listener(received.append)
        await valkey.init_valkey()
        assert valkey.get_client() is None
        for _ in range(100):
            if valkey.get_client() is fake and valkey._listener is not None:
                break
            await asyncio.sleep(0.01)
        assert valkey.get_client() is fake
        for _ in range(100):
            subscribers = await fake.pubsub_numsub(valkey.INVALIDATION_CHANNEL)
            if subscribers and subscribers[0][1]:
                break
            await asyncio.sleep(0.01)
        for _ in range(100):
            if "__resync__" in received:
                break
            await asyncio.sleep(0.01)
        await valkey._publish("*")
        for _ in range(100):
            if "*" in received:
                break
            await asyncio.sleep(0.01)
        assert received[0] == "__resync__"
        assert "*" in received
    finally:
        await valkey.close_valkey()


def test_valkey_url_spelling_normalizes_to_redis():
    assert valkey._normalize_url("valkey://valkey:6379/0") == "redis://valkey:6379/0"
    assert valkey._normalize_url("redis://valkey:6379/0") == "redis://valkey:6379/0"
