"""Warm the shared search response cache from logged popular queries.

Broad CJK searches are still seconds on a cold cache. This is an operational
prewarm for the terms readers actually use: it reads ``search_logs`` (aggregate
counts only), rebuilds the first page through the same public search path, and
writes the normal stale-while-revalidate envelope into Valkey's L2 cache.

Run after a deploy and before/while traffic arrives, with the same
``VALKEY_URL`` as the app:

    VALKEY_URL=redis://valkey:6379/0 \
        DATABASE_URL=postgresql://... \
        uv run python scripts/warm_search_cache.py --limit 20
"""

import argparse
import asyncio
import os
import sys
import time

sys.path.insert(0, ".")

os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("JWT_SECRET_KEY", "x-blog-local-tool-secret-32-bytes-min")

from app.core.database import AsyncSessionLocal
from app.infra import (
    cache,  # noqa: F401 — registers the L2 namespaces
    shared_cache,
)
from app.infra.valkey import close_valkey, get_client, init_valkey
from app.repositories.search import get_search_stats
from app.routers.search import _build_search_response

DEFAULT_LIMIT = 20
SEARCH_PAGE = 1
SEARCH_PAGE_SIZE = 10


async def warm(limit: int, page_size: int) -> int:
    await init_valkey()
    client = get_client()
    if client is None:
        print("VALKEY_URL is unavailable; refusing to warm a process-local cache", file=sys.stderr)
        await close_valkey()
        return 1
    warmed = 0
    failed = 0
    try:
        async with AsyncSessionLocal() as db:
            terms = (await get_search_stats(db, limit=limit))["top_terms"]
            is_postgres = db.get_bind().dialect.name == "postgresql"
            for row in terms:
                q = str(row["query"])
                if not q.strip():
                    continue
                expected_version = await shared_cache.version("search")
                payload = await _build_search_response(
                    db,
                    q=q,
                    page=SEARCH_PAGE,
                    limit=page_size,
                    category=None,
                    tag=None,
                    series=None,
                    author_id=None,
                    parsed_from=None,
                    parsed_to=None,
                    sort="relevance",
                    is_postgres=is_postgres,
                    language=None,
                )
                cache_key = (
                    q,
                    SEARCH_PAGE,
                    page_size,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    "relevance",
                    None,
                )
                published = await shared_cache.set_value(
                    "search",
                    cache_key,
                    {"payload": payload, "stored_at": time.time()},
                    expected_version=expected_version,
                )
                verified = False
                if published:
                    try:
                        verified = bool(
                            await client.exists(shared_cache._l2_key("search", expected_version, cache_key))
                        )
                    except Exception as exc:  # noqa: BLE001 — report as warm failure
                        print(f"failed to verify L2 cache write for {q!r}: {exc}", file=sys.stderr)
                if not verified:
                    failed += 1
                    print(f"failed to warm {q!r} into L2 cache", file=sys.stderr, flush=True)
                    continue
                warmed += 1
                print(f"warmed {q!r} ({row['count']} searches)", flush=True)
    finally:
        await close_valkey()
    print(f"warmed {warmed} search response(s)")
    return 1 if failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="top logged terms to warm")
    parser.add_argument("--page-size", type=int, default=SEARCH_PAGE_SIZE, help="result page size")
    args = parser.parse_args()
    if args.limit < 1 or args.page_size < 1:
        parser.error("--limit and --page-size must be positive")
    raise SystemExit(asyncio.run(warm(args.limit, args.page_size)))


if __name__ == "__main__":
    main()
