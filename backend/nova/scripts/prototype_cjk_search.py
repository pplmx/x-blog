"""Prototype and benchmark CJK search strategies on the 50k perf database.

This is an experiment, not a production migration. It compares:

1. the current CJK path in ``repositories.search`` (substring ILIKE);
2. pg_trgm GIN indexes over title/excerpt/content;
3. a sidecar CJK bigram table queried by bigram membership plus the same
   substring verification.

The sidecar table stores only distinct bigrams per post, so it is noticeably
smaller than a positional inverted index. It is still a prototype: mixed
CJK/ASCII terms and phrase adjacency would need additional design before it
could replace ``ILIKE``.

Run:
    PERF_DATABASE_URL=postgresql://user:pass@host:5432/xblog_50k_perf \\
        .venv/bin/python scripts/prototype_cjk_search.py
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from collections.abc import Callable

import psycopg
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

sys.path.insert(0, ".")

os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("JWT_SECRET_KEY", "x-blog-local-tool-secret-32-bytes-min")

from app.repositories.search import search_posts

TERMS = [
    ("common 2-char", "评论"),
    ("moderate 2-char", "缓存"),
    ("rare 2-char", "龘靐"),
    ("rare 4-char", "龘靐龘靐"),
]
# Mixed/long terms bypass the bigram router today. The hit row is inserted
# into the scratch DB so the benchmark measures the index, not only a
# no-match scan; it is removed in the finally block.
MIXED_TERMS = [
    ("mixed hit", "索引-2714"),
    ("mixed zero", "索引-9999"),
    ("multi-term", "评论 缓存"),
]
ALL_TERMS = TERMS + MIXED_TERMS
# A common 3.9 s baseline is expensive to repeat; two samples keep the run
# bounded while still exposing the index effect.
REPEATS = 2

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


def _sync_url(url):
    return url.set(drivername="postgresql")


def _async_url(url):
    return url.set(drivername="postgresql+asyncpg")


def _bigrams(text: str | None) -> set[str]:
    out: set[str] = set()
    for run in _CJK_RUN.findall(text or ""):
        out.update(run[i : i + 2] for i in range(len(run) - 1))
    return out


def _timed[T](fn: Callable[[], T], repeats: int = REPEATS) -> tuple[float, T]:
    best = float("inf")
    result: object = None
    for _ in range(repeats):
        started = time.perf_counter()
        result = fn()
        best = min(best, (time.perf_counter() - started) * 1000)
    return best, result


async def benchmark_repository(url: str, terms: list[tuple[str, str]] = TERMS) -> dict[str, float]:
    engine = create_async_engine(url, pool_size=2)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    timings: dict[str, float] = {}
    async with session_factory() as db:
        for _, term in terms:

            async def run(term=term):
                return await search_posts(db, term, limit=10)

            best = float("inf")
            total = 0
            for _ in range(REPEATS):
                started = time.perf_counter()
                _, total = await run()
                best = min(best, (time.perf_counter() - started) * 1000)
            timings[term] = best
            print(f"  repo {term:<10} {best:9.2f} ms  total={total}")
    await engine.dispose()
    return timings


def create_trgm_indexes(conn: psycopg.Connection) -> None:
    conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    for column in ("title", "excerpt", "content"):
        conn.execute(f"DROP INDEX IF EXISTS perf_trgm_{column}")
        conn.execute(f"CREATE INDEX perf_trgm_{column} ON posts USING gin ({column} gin_trgm_ops)")
    conn.execute("ANALYZE posts")
    conn.commit()


def drop_trgm_indexes(conn: psycopg.Connection) -> None:
    for column in ("title", "excerpt", "content"):
        conn.execute(f"DROP INDEX IF EXISTS perf_trgm_{column}")
    conn.commit()


def seed_mixed_post(conn: psycopg.Connection) -> None:
    """Insert one stable mixed-term hit row into the scratch corpus."""
    conn.execute("DELETE FROM posts WHERE slug = 'perf-trgm-mixed'")
    conn.execute(
        """
        INSERT INTO posts
            (title, slug, content, excerpt, published, publish_at, created_at, updated_at)
        VALUES
            ('混合索引基准', 'perf-trgm-mixed',
             '混合索引命中：索引-2714 这是一条基准记录。', '索引-2714', true,
             now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC')
        """
    )
    conn.commit()


def drop_mixed_post(conn: psycopg.Connection) -> None:
    conn.execute("DELETE FROM posts WHERE slug = 'perf-trgm-mixed'")
    conn.commit()


def build_bigrams(read_conn: psycopg.Connection, write_conn: psycopg.Connection) -> int:
    write_conn.execute("DROP TABLE IF EXISTS perf_post_bigrams")
    write_conn.execute("CREATE TABLE perf_post_bigrams (post_id bigint NOT NULL, bigram text NOT NULL)")
    write_conn.commit()

    rows_written = 0
    with read_conn.cursor(name="perf-posts-for-bigrams") as read_cursor:
        read_cursor.execute("SELECT id, title, excerpt, content FROM posts")
        with write_conn.cursor().copy("COPY perf_post_bigrams (post_id, bigram) FROM STDIN") as copy:
            while batch := read_cursor.fetchmany(1000):
                for post_id, title, excerpt, content in batch:
                    for bigram in _bigrams(" ".join((title or "", excerpt or "", content or ""))):
                        copy.write_row((post_id, bigram))
                        rows_written += 1
    write_conn.commit()
    write_conn.execute("CREATE UNIQUE INDEX perf_post_bigrams_pk ON perf_post_bigrams (post_id, bigram)")
    write_conn.execute("CREATE INDEX perf_post_bigrams_lookup ON perf_post_bigrams (bigram, post_id)")
    write_conn.execute("ANALYZE perf_post_bigrams")
    write_conn.commit()
    return rows_written


def benchmark_bigrams(conn: psycopg.Connection) -> dict[str, float]:
    timings: dict[str, float] = {}
    for _, term in TERMS:
        bigrams = sorted(_bigrams(term))
        if not bigrams:
            timings[term] = float("nan")
            continue
        pattern = f"%{term}%"
        # The bigram index narrows candidates; the original ILIKE remains as
        # the exact substring verifier (no semantic change for this path).
        predicate = """
            p.published IS TRUE
            AND (p.title ILIKE %(pattern)s OR p.excerpt ILIKE %(pattern)s OR p.content ILIKE %(pattern)s)
            AND EXISTS (
                SELECT 1 FROM perf_post_bigrams b
                WHERE b.post_id = p.id AND b.bigram = ANY(%(bigrams)s)
            )
        """

        def run(pattern=pattern, bigrams=bigrams, predicate=predicate):
            count = conn.execute(
                f"SELECT count(*) FROM posts p WHERE {predicate}",
                {"pattern": pattern, "bigrams": bigrams},
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT p.id FROM posts p WHERE {predicate}
                ORDER BY COALESCE(p.pinned, false) DESC,
                         COALESCE(p.publish_at, p.created_at) DESC,
                         p.id DESC
                LIMIT 10
                """,
                {"pattern": pattern, "bigrams": bigrams},
            ).fetchall()
            return count, len(rows)

        best, result = _timed(run)
        timings[term] = best
        print(f"  bigram {term:<10} {best:9.2f} ms  total={result[0]} rows={result[1]}")
    return timings


async def main() -> None:
    raw = os.environ.get("PERF_DATABASE_URL", "").strip()
    if not raw:
        raise SystemExit("Set PERF_DATABASE_URL to the 50k perf database (name must end with _perf)")
    url = make_url(raw)
    if not (url.database or "").endswith("_perf"):
        raise SystemExit(f"Refusing to benchmark {url.database!r}: database name must end with _perf")

    sync_url = _sync_url(url).render_as_string(hide_password=False)
    asyncpg_url = _async_url(url).render_as_string(hide_password=False)

    with psycopg.connect(sync_url) as conn:
        seed_mixed_post(conn)
        try:
            print("== baseline repository search ==")
            baseline = await benchmark_repository(asyncpg_url, ALL_TERMS)

            print("== pg_trgm GIN ==")
            create_trgm_indexes(conn)
            trgm = await benchmark_repository(asyncpg_url, ALL_TERMS)
            drop_trgm_indexes(conn)

            print("== CJK bigram sidecar ==")
            with psycopg.connect(sync_url) as write_conn:
                rows = build_bigrams(conn, write_conn)
            print(f"  bigram rows: {rows:,}")
            bigram = benchmark_bigrams(conn)

            print("== summary (best of 2, ms) ==")
            print(f"  {'term':<20} {'baseline':>10} {'trgm':>10} {'bigram':>10}")
            for _, term in ALL_TERMS:
                print(f"  {term:<20} {baseline[term]:10.2f} {trgm[term]:10.2f} {bigram.get(term, float('nan')):10.2f}")
        finally:
            drop_trgm_indexes(conn)
            conn.execute("DROP TABLE IF EXISTS perf_post_bigrams")
            drop_mixed_post(conn)


if __name__ == "__main__":
    asyncio.run(main())
