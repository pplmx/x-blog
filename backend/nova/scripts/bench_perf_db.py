"""Benchmark the real hot-path repository queries against the seeded perf DB.

Timing runs the production async repository paths (``get_posts``,
``get_archive``, ``get_post_by_slug``, ``search_posts`` and the paginated
comment listing) — not hand-written SQL — so the numbers reflect exactly what
the API serves. EXPLAIN ANALYZE dumps the SQL of the list/search/archive query
families (compiled with literal_binds so the planner sees real constants).

Run:
    PERF_DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/xblog_perf \\
        APP_ENV=development JWT_SECRET_KEY=perf-bench-secret \\
        .venv/bin/python scripts/bench_perf_db.py
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from datetime import UTC, datetime

from sqlalchemy import extract, func, or_, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import joinedload

sys.path.insert(0, ".")

# The benchmark imports auth/models; make the local-only run self-contained.
os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("JWT_SECRET_KEY", "perf-bench-secret")

from app import models  # noqa: E402
from app.repositories._base import _effective_publish_col  # noqa: E402
from app.repositories.comments import get_comments_paginated  # noqa: E402
from app.repositories.posts import get_archive, get_post_by_slug, get_posts  # noqa: E402
from app.repositories.search import search_posts  # noqa: E402

# The benchmark is read-only, but keep it pointed at the scratch database too:
# a typo must not accidentally benchmark (or explain) the app database.
_RAW_PERF_URL = os.environ.get("PERF_DATABASE_URL", "").strip()
if not _RAW_PERF_URL:
    raise SystemExit("Set PERF_DATABASE_URL to the seeded scratch perf database (name must end with _perf)")
_url = make_url(_RAW_PERF_URL)
_PERF_DB_NAME = _url.database or ""
if not _PERF_DB_NAME.endswith("_perf"):
    raise SystemExit(f"Refusing to benchmark {_PERF_DB_NAME!r}: the perf database name must end with _perf")


def _async_url(url):
    """Use the installed asyncpg driver regardless of the supplied sync driver."""
    name = url.drivername
    if name in ("postgresql", "postgres", "postgresql+psycopg2", "postgresql+psycopg"):
        name = "postgresql+asyncpg"
    return url.set(drivername=name)


ENGINE_URL = _async_url(_url).render_as_string(hide_password=False)
NOW_NAIVE = datetime.now(UTC).replace(tzinfo=None)


async def bench(label: str, fn, n: int = 5) -> object:
    best = float("inf")
    result: object = None
    for _ in range(n):
        t0 = time.perf_counter()
        result = await fn()
        dt = (time.perf_counter() - t0) * 1000
        best = min(best, dt)
    print(f"  {label:<52} {best:8.2f} ms")
    return result


async def explain(db: AsyncSession, engine: AsyncEngine, statement, label: str) -> None:
    sql = str(statement.compile(dialect=engine.sync_engine.dialect, compile_kwargs={"literal_binds": True}))
    print(f"  ──{label} ──")
    for (line,) in (await db.execute(text("EXPLAIN (ANALYZE, BUFFERS, COSTS OFF) " + sql))).all():
        print("    " + line)
    print()


def public_filter(statement):
    return statement.where(
        models.Post.published.is_(True),
        or_(models.Post.publish_at.is_(None), models.Post.publish_at <= NOW_NAIVE),
    )


def list_stmt(statement, skip: int = 0, limit: int = 10):
    return (
        public_filter(statement)
        .options(
            joinedload(models.Post.category),
            joinedload(models.Post.tags),
            joinedload(models.Post.series),
            joinedload(models.Post.author),
        )
        .order_by(
            func.coalesce(models.Post.pinned, False).desc(),
            _effective_publish_col().desc(),
            models.Post.id.desc(),
        )
        .offset(skip)
        .limit(limit)
    )


def count_stmt(statement):
    return select(func.count()).select_from(public_filter(statement).subquery())


async def main() -> None:
    engine = create_async_engine(ENGINE_URL, pool_size=3)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    efp = _effective_publish_col()

    async with session_factory() as db:
        print("== home feed ==")
        posts, total = await bench("home page 10", lambda: get_posts(db, limit=10))
        print(f"    result rows={len(posts)} total={total}")

        print("== EXPLAIN: home count + list ==")
        await explain(db, engine, count_stmt(select(models.Post)), "count")
        await explain(db, engine, list_stmt(select(models.Post)), "list")

        print("== category / tag / author feeds ==")
        await bench("category 3 page 10", lambda: get_posts(db, category_id=3, limit=10))
        await bench("tag 5 page 10", lambda: get_posts(db, tag_id=5, limit=10))
        await bench("author 1 page 10", lambda: get_posts(db, author_id=1, limit=10))
        await bench("deep page skip=3000", lambda: get_posts(db, skip=3000, limit=10))
        print("== EXPLAIN: deep page list (offset 3000) ==")
        await explain(db, engine, list_stmt(select(models.Post), skip=3000), "deep list")

        print("== year/month archive feed ==")
        await bench("year 2025 month 11", lambda: get_posts(db, year=2025, month=11, limit=10))
        await explain(
            db,
            engine,
            list_stmt(
                select(models.Post).where(
                    extract("year", efp) == 2025,
                    extract("month", efp) == 11,
                )
            ),
            "year/month list",
        )

        print("== get_archive() ==")
        await bench("archive group by y/m", lambda: get_archive(db))
        await explain(
            db,
            engine,
            select(
                extract("year", efp).label("year"),
                extract("month", efp).label("month"),
                func.count(models.Post.id).label("count"),
            )
            .where(
                models.Post.published.is_(True),
                or_(models.Post.publish_at.is_(None), models.Post.publish_at <= NOW_NAIVE),
            )
            .group_by("year", "month")
            .order_by(extract("year", efp).desc(), extract("month", efp).desc()),
            "archive",
        )

        print("== post detail / search ==")
        await bench(
            "detail by slug",
            lambda: get_post_by_slug(db, "perf-post-2500"),
        )
        await bench("search ascii 'python'", lambda: search_posts(db, "python"))
        await bench("search cjk '评论'", lambda: search_posts(db, "评论"))

        print("== comment listing (approved, asc) ==")
        await bench(
            "comments post 2500 page 50",
            lambda: get_comments_paginated(db, 2500, limit=50, sort="oldest"),
        )
        await explain(
            db,
            engine,
            select(models.Comment)
            .where(models.Comment.post_id == 2500, models.Comment.is_approved.is_(True))
            .order_by(models.Comment.created_at.asc(), models.Comment.id.asc()),
            "comments post 2500",
        )

        await db.rollback()

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
