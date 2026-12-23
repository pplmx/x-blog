"""Benchmark the integrated CJK route through the real ``search_posts`` path.

Unlike the raw-SQL selectivity prototype, this runs the repository query,
eager loading and route planning exactly as the API does. It needs the 50k
scratch perf DB with its bigram sidecar backfilled.

Run:
    PERF_DATABASE_URL=postgresql://user:pass@host:5432/xblog_50k_perf \\
        just bench-search-router
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from datetime import UTC, datetime

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

sys.path.insert(0, ".")

os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("JWT_SECRET_KEY", "x-blog-local-tool-secret-32-bytes-min")

from app.content.search_index import decide_term_route
from app.core.config import settings
from app.repositories.search import search_posts

CASES = [
    ("rare 4-char", "龘靐龘靐"),
    ("bucket 100", "龖龗"),
    ("bucket 1k", "龘龖"),
    ("bucket 5k", "龗龘"),
    ("bucket 10k", "靐龖"),
    ("bucket 20k", "龘龗"),
    ("bucket 40k", "龖靐"),
    ("common", "评论"),
    ("one-char", "的"),
    ("mixed suffix", "索引-2714"),
    ("multi-term", "评论 缓存"),
    ("ascii", "python"),
]
SWEEP_TERMS = ["龘靐龘靐", "龘龖", "龗龘", "靐龖", "龘龗", "龖靐"]
THRESHOLDS = (100, 1_000, 5_000, 10_000, 20_000, 50_000)
REPEATS = 3


def _async_url(url):
    name = url.drivername
    if name in ("postgresql", "postgres", "postgresql+psycopg2", "postgresql+psycopg"):
        name = "postgresql+asyncpg"
    return url.set(drivername=name)


async def bench(fn, n: int = REPEATS) -> tuple[float, object]:
    best = float("inf")
    result: object = None
    for _ in range(n):
        started = time.perf_counter()
        result = await fn()
        best = min(best, (time.perf_counter() - started) * 1000)
    return best, result


async def main() -> None:
    raw = os.environ.get("PERF_DATABASE_URL", "").strip()
    if not raw:
        raise SystemExit("Set PERF_DATABASE_URL to the 50k scratch database (name must end with _perf)")
    url = make_url(raw)
    if not (url.database or "").endswith("_perf"):
        raise SystemExit(f"Refusing to benchmark {url.database!r}: database name must end with _perf")

    # Route events are one line per query; the benchmark prints its own table.
    logging.getLogger("xblog.search_route").setLevel(logging.WARNING)
    engine = create_async_engine(_async_url(url).render_as_string(hide_password=False), pool_size=3)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC).replace(tzinfo=None)
    default_threshold = settings.search_router_candidate_limit

    try:
        async with factory() as db:
            print("== route decisions (current limit) ==")
            settings.search_router_candidate_limit = default_threshold
            for label, term in CASES:
                if any(ch.isascii() for ch in term) or len(term) < 2:
                    print(f"  {label:<18} {term:<12} not-routeable")
                    continue
                decision = await decide_term_route(db, term, settings.search_router_candidate_limit, now)
                _, total = await search_posts(db, term, limit=1)
                print(
                    f"  {label:<18} {term:<12} candidate={decision.candidate_count!s:>7} "
                    f"hits={total:>6} route={decision.reason}"
                )

            print()
            print("== router off vs on (best of 3) ==")
            print(f"  {'case':<21} {'off ms':>9} {'on ms':>9} {'speedup':>9} {'delta':>9} {'rows':>6}")
            settings.search_router_enabled = False
            off: dict[str, float] = {}
            rows: dict[str, int] = {}
            for _label, term in CASES:
                ms, result = await bench(lambda term=term: search_posts(db, term, limit=10))
                off[term] = ms
                rows[term] = int(result[1])

            settings.search_router_enabled = True
            settings.search_router_candidate_limit = default_threshold
            for label, term in CASES:
                ms, _ = await bench(lambda term=term: search_posts(db, term, limit=10))
                speedup = off[term] / ms if ms else float("inf")
                print(
                    f"  {label:<21} {off[term]:>9.2f} {ms:>9.2f} {speedup:>8.1f}x "
                    f"{ms - off[term]:>+9.2f} {rows[term]:>6}"
                )

            print()
            print("== threshold sweep (best of 2) ==")
            print(f"  {'term':<12} {'threshold':>9} {'candidate':>9} {'route':<16} {'ms':>9}")
            settings.search_router_enabled = True
            for term in SWEEP_TERMS:
                for threshold in THRESHOLDS:
                    settings.search_router_candidate_limit = threshold
                    decision = await decide_term_route(db, term, threshold, now)
                    ms, _ = await bench(
                        lambda term=term: search_posts(db, term, limit=10),
                        n=2,
                    )
                    print(
                        f"  {term:<12} {threshold:>9} {decision.candidate_count!s:>9} {decision.reason:<16} {ms:>9.2f}"
                    )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
