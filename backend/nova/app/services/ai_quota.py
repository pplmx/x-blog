"""Global UTC-day AI request quota shared across workers via Valkey.

The optional daily cap (``AI_DAILY_REQUEST_LIMIT``) bounds paid remote model
attempts across all AI features. When ``VALKEY_URL`` is configured the counter
is shared through an atomic INCR/EXPIRE; otherwise, and during a Valkey outage,
an in-process day-bucketed fallback remains in place.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from cachetools import TTLCache
from redis.asyncio import Redis

from app.infra.valkey import get_client
from app.middleware.logging import get_logger

logger = get_logger(__name__)

_INCR_DAY_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return current
"""

# Day-bucketed local fallback; 48h TTL keeps yesterday's bucket bounded.
_LOCAL: TTLCache[str, int] = TTLCache(maxsize=16, ttl=172800)
_DEAD_UNTIL = 0.0
_REPORTED = False


def _utc_day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _local_consume(day: str, limit: int) -> bool:
    current = _LOCAL.get(day, 0) + 1
    _LOCAL[day] = current
    return current <= limit


def _seconds_until_day_end() -> int:
    now = datetime.now(UTC)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((tomorrow - now).total_seconds()) + 60


async def _redis_consume(client: Redis, day: str, limit: int) -> bool:
    current = await client.eval(
        _INCR_DAY_LUA,
        1,
        f"xblog:ai:quota:{day}",
        _seconds_until_day_end(),
    )
    return int(current) <= limit


async def consume_ai_quota(limit: int) -> bool:
    """Consume one AI request slot; return False when the daily cap is reached."""
    if limit <= 0:
        return True
    day = _utc_day()
    global _DEAD_UNTIL, _REPORTED
    client = get_client()
    if client is not None and time.monotonic() >= _DEAD_UNTIL:
        try:
            allowed = await _redis_consume(client, day, limit)
        except Exception as exc:  # noqa: BLE001 — any transport error trips the breaker
            _DEAD_UNTIL = time.monotonic() + 30
            if not _REPORTED:
                logger.warning("AI quota storage unavailable; using local fallback: %s", exc)
                _REPORTED = True
        else:
            _REPORTED = False
            return allowed
    return _local_consume(day, limit)
