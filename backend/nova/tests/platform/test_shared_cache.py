"""Valkey L2 cache tests (in-process fake server)."""

from __future__ import annotations

import asyncio
import json

import fakeredis.aioredis
import pytest

from app.infra import shared_cache
from app.infra.cache import feed_cache, invalidate_from_peer, posts_list_cache, series_cache


@pytest.fixture(autouse=True)
def _reset_shared_state():
    for cache in (posts_list_cache, series_cache, feed_cache):
        cache.clear()
    shared_cache._VERSIONS.clear()
    shared_cache._DEAD_UNTIL = 0.0
    shared_cache._REPORTED = False
    yield
    for cache in (posts_list_cache, series_cache, feed_cache):
        cache.clear()
    shared_cache._VERSIONS.clear()
    shared_cache._DEAD_UNTIL = 0.0
    shared_cache._REPORTED = False


async def test_single_flight_fills_one_shared_key_once():
    state = {"value": None, "computes": 0}

    async def fill():
        async with shared_cache.single_flight("search", ("same",)):
            if state["value"] is None:
                state["computes"] += 1
                await asyncio.sleep(0.02)
                state["value"] = "filled"
        return state["value"]

    assert await asyncio.gather(*(fill() for _ in range(8))) == ["filled"] * 8
    assert state["computes"] == 1


async def test_cross_worker_lock_is_exclusive_and_releasable(monkeypatch):
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(shared_cache, "get_client", lambda: fake)
    try:
        token = await shared_cache.acquire_lock("search", ("lock",))
        assert token
        assert await shared_cache.acquire_lock("search", ("lock",)) == ""
        await shared_cache.release_lock("search", ("lock",), token)
        assert await shared_cache.acquire_lock("search", ("lock",))
    finally:
        await fake.aclose()


async def test_version_writes_are_coalesced_and_cas_protects_newer_tokens(monkeypatch):
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(shared_cache, "get_client", lambda: fake)
    try:
        # Two bumps before the writer drains collapse into one key write of the
        # latest token.
        first = shared_cache.bump(["posts"])["posts"]
        second = shared_cache.bump(["posts"])["posts"]
        await shared_cache.drain_tasks()
        stored = await fake.get(shared_cache._version_key("posts"))
        assert stored == second
        # A delayed older write cannot regress a newer L2 token.
        await shared_cache._write_version_cas(fake, "posts", first)
        assert await fake.get(shared_cache._version_key("posts")) == second
        # Offline bumps are preserved and flushed on resync.
        shared_cache._VERSION_CHECKED.clear()
        shared_cache.resync()
        await shared_cache.drain_tasks()
        assert await fake.get(shared_cache._version_key("posts")) == second
        assert shared_cache._VERSIONS["posts"] == second
        assert "posts" not in shared_cache._VERSION_CHECKED
    finally:
        await fake.aclose()


async def test_pending_versions_retry_after_breaker_expires(monkeypatch):
    shared_cache.reset_state()

    class FlakyClient:
        def __init__(self):
            self.failed = False
            self.store: dict[str, str] = {}

        async def set(self, key: str, value: str) -> None:
            if not self.failed:
                self.failed = True
                raise RuntimeError("valkey down")
            self.store[key] = value

    fake = FlakyClient()
    monkeypatch.setattr(shared_cache, "get_client", lambda: fake)
    monkeypatch.setattr(shared_cache, "_CIRCUIT_BREAKER_SECONDS", 0.02)
    try:
        token = shared_cache.bump(["posts"])["posts"]
        for _ in range(50):
            if fake.store:
                break
            await asyncio.sleep(0.01)
        assert fake.store.get(shared_cache._version_key("posts")) == token
        assert "posts" not in shared_cache._PENDING_VERSIONS
    finally:
        shared_cache.reset_state()


async def test_version_cas_retries_a_watch_conflict():
    """A concurrent version write aborting WATCH must not drop this token."""
    from redis.exceptions import WatchError

    inner = fakeredis.aioredis.FakeRedis(decode_responses=True)

    class FlakyPipeline:
        def __init__(self, owner):
            self.owner = owner

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def watch(self, _key):
            raise WatchError()

    class FlakyClient:
        def __init__(self):
            self.failed = False

        def pipeline(self, transaction=True):
            if not self.failed:
                self.failed = True
                return FlakyPipeline(self)
            return inner.pipeline(transaction=transaction)

    client = FlakyClient()
    try:
        token = shared_cache.bump(["posts"])["posts"]
        await shared_cache._write_version_cas(client, "posts", token)
        assert await inner.get(shared_cache._version_key("posts")) == token
    finally:
        await inner.aclose()


async def test_l2_fills_an_l1_miss(monkeypatch):
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(shared_cache, "get_client", lambda: fake)
    try:
        await shared_cache.set_value("posts", ("p",), {"items": [1]})
        posts_list_cache.clear()
        assert await shared_cache.get("posts", ("p",)) == {"items": [1]}
    finally:
        await fake.aclose()


async def test_a_new_version_misses_the_old_l2_key(monkeypatch):
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(shared_cache, "get_client", lambda: fake)
    try:
        await shared_cache.set_value("series", "demo", {"title": "demo"})
        series_cache.clear()
        assert await shared_cache.get("series", "demo") == {"title": "demo"}

        shared_cache.bump(["series"])
        series_cache.clear()
        assert await shared_cache.get("series", "demo") is None
    finally:
        await fake.aclose()


def test_peer_json_message_clears_local_caches_and_adopts_versions():
    posts_list_cache[("p",)] = {"items": []}
    shared_cache._VERSIONS["posts"] = "old"
    invalidate_from_peer(json.dumps({"scope": "posts", "versions": {"posts": "new", "feeds": "new-feed"}}))
    assert ("p",) not in posts_list_cache
    assert shared_cache._VERSIONS["posts"] == "new"
    assert shared_cache._VERSIONS["feeds"] == "new-feed"


@pytest.mark.parametrize(
    "message",
    [
        "posts",
        json.dumps({"scope": "posts"}),
        json.dumps({"scope": "posts", "versions": {"posts": 1}}),
        json.dumps(["posts"]),
        "{not-json",
    ],
)
def test_malformed_peer_message_is_ignored(message):
    posts_list_cache[("p",)] = {"items": []}
    shared_cache._VERSIONS["posts"] = "old"
    invalidate_from_peer(message)
    assert ("p",) in posts_list_cache
    assert shared_cache._VERSIONS == {"posts": "old"}


async def test_l2_write_failure_falls_back_to_l1(monkeypatch):
    class Broken:
        async def get(self, *_args, **_kwargs):
            raise RuntimeError("valkey down")

        async def set(self, *_args, **_kwargs):
            raise RuntimeError("valkey down")

    monkeypatch.setattr(shared_cache, "get_client", lambda: Broken())
    await shared_cache.set_value("posts", ("p",), {"items": []})
    assert posts_list_cache[("p",)] == {"items": []}
    assert await shared_cache.get("posts", ("p",)) == {"items": []}


async def test_a_fill_that_raced_an_invalidation_is_not_published(monkeypatch):
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(shared_cache, "get_client", lambda: fake)
    try:
        captured = await shared_cache.version("posts")
        # The fill read the old DB snapshot, then an admin write committed and
        # bumped the namespace before the fill called set_value.
        shared_cache.bump(["posts"])
        published = await shared_cache.set_value(
            "posts", ("race-fill",), {"items": ["stale"]}, expected_version=captured
        )
        assert published is False
        assert ("race-fill",) not in posts_list_cache
        assert await shared_cache.get("posts", ("race-fill",)) is None
    finally:
        await fake.aclose()


async def test_an_in_flight_version_read_cannot_regress_a_local_bump(monkeypatch):
    class RacingVersion:
        async def get(self, key):
            assert key.startswith("xblog:cache:version:")
            # The peer's bump lands while our GET is in flight; the GET returns
            # the older token it read before that.
            shared_cache._VERSIONS["posts"] = "new"
            return "old"

    monkeypatch.setattr(shared_cache, "get_client", lambda: RacingVersion())
    assert await shared_cache.version("posts") == "new"
    assert shared_cache._VERSIONS["posts"] == "new"


async def test_an_in_flight_l2_read_cannot_repopulate_after_a_bump(monkeypatch):
    class Racing:
        async def get(self, key):
            if key.startswith("xblog:cache:version:"):
                return "0"
            shared_cache.bump(["posts"])
            return '{"items": ["stale"]}'

        async def set(self, *_args, **_kwargs):
            return None

    monkeypatch.setattr(shared_cache, "get_client", lambda: Racing())
    shared_cache._VERSIONS["posts"] = "0"
    assert await shared_cache.get("posts", ("race",)) is None
    assert ("race",) not in posts_list_cache


async def test_l2_lookup_records_hits_misses_and_disabled(monkeypatch):
    from prometheus_client import REGISTRY

    from app.infra import observability

    def value(result: str) -> float:
        return (
            REGISTRY.get_sample_value(
                "xblog_cache_l2_requests_total",
                {"namespace": "posts", "result": result},
            )
            or 0.0
        )

    before = {name: value(name) for name in ("hit", "miss", "disabled")}

    class Fake:
        def __init__(self, raw):
            self.raw = raw

        async def get(self, key):
            return "0" if key.startswith("xblog:cache:version:") else self.raw

    monkeypatch.setattr(shared_cache, "get_client", lambda: None)
    posts_list_cache.clear()
    assert await shared_cache.get("posts", ("metric-disabled",)) is None

    monkeypatch.setattr(shared_cache, "get_client", lambda: Fake(None))
    posts_list_cache.clear()
    assert await shared_cache.get("posts", ("metric-miss",)) is None

    monkeypatch.setattr(shared_cache, "get_client", lambda: Fake('{"ok": true}'))
    posts_list_cache.clear()
    assert await shared_cache.get("posts", ("metric-hit",)) == {"ok": True}

    assert value("disabled") > before["disabled"]
    assert value("miss") > before["miss"]
    assert value("hit") > before["hit"]
    assert observability.REQUEST_TOTAL is not None
