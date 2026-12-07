"""Prototype a selectivity-aware router for CJK search on the 50k perf DB.

The router keeps the exact ``ILIKE`` path as the semantic fallback. It first
asks the bigram sidecar how many posts contain the term's rarest CJK bigram;
when that upper bound is below a threshold, it verifies only the candidate
posts. Small candidate sets use a direct join; medium sets materialize the
candidate ids first because the planner otherwise switches to a seq scan.
Broad terms keep the plain scan.

This is an experiment, not a production migration. Run it after seeding the
50k perf database (the seed inserts known selectivity buckets):

    PERF_DATABASE_URL=postgresql://user:pass@host:5432/xblog_50k_perf \\
        .venv/bin/python scripts/prototype_selectivity_router.py
"""

from __future__ import annotations

import os
import sys

import psycopg
from sqlalchemy.engine import make_url

sys.path.insert(0, ".")

os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("JWT_SECRET_KEY", "selectivity-router-secret")

from prototype_cjk_search import _bigrams, _sync_url, _timed, build_bigrams  # noqa: E402

ROUTER_THRESHOLD = int(os.environ.get("ROUTER_THRESHOLD", "5000"))
DIRECT_THRESHOLD = int(os.environ.get("DIRECT_THRESHOLD", "100"))
# Every bucket marker has a disjoint set of CJK bigrams, so the bigram
# candidate count is the intended selectivity knob. The published subset is
# ~92% of each bucket because the seed randomizes that flag.
TERMS = [
    ("common", "评论"),
    ("bucket 40k", "龖靐"),
    ("bucket 20k", "龘龗"),
    ("bucket 10k", "靐龖"),
    ("bucket 5k", "龗龘"),
    ("bucket 1k", "龘龖"),
    ("bucket 100", "龖龗"),
    ("rare 2-char", "龘靐"),
    ("rare 4-char", "龘靐龘靐"),
]


def _where(bigram: str | None) -> str:
    clauses = [
        "p.published IS TRUE",
        "(p.publish_at IS NULL OR p.publish_at <= now())",
        "(p.title ILIKE %(pattern)s OR p.excerpt ILIKE %(pattern)s OR p.content ILIKE %(pattern)s)",
    ]
    if bigram is not None:
        clauses.append("EXISTS (SELECT 1 FROM perf_post_bigrams b WHERE b.post_id = p.id AND b.bigram = %(bigram)s)")
    return "\n            AND ".join(clauses)


def _query(conn: psycopg.Connection, term: str, bigram: str | None) -> tuple[int, int]:
    pattern = f"%{term}%"
    params = {"pattern": pattern}
    if bigram is not None:
        params["bigram"] = bigram
    where = _where(bigram)
    total = conn.execute(f"SELECT count(*) FROM posts p WHERE {where}", params).fetchone()[0]
    rows = conn.execute(
        f"""
        SELECT p.id FROM posts p WHERE {where}
        ORDER BY COALESCE(p.pinned, false) DESC,
                 COALESCE(p.publish_at, p.created_at) DESC,
                 p.id DESC
        LIMIT 10
        """,
        params,
    ).fetchall()
    return total, len(rows)


def _candidate_ids(conn: psycopg.Connection, bigram: str) -> list[int]:
    return [
        row[0]
        for row in conn.execute("SELECT post_id FROM perf_post_bigrams WHERE bigram = %(bigram)s", {"bigram": bigram})
    ]


def _query_via_ids(conn: psycopg.Connection, term: str, bigram: str) -> tuple[int, int]:
    """Fetch candidate ids first, then verify only those posts.

    A single join lets the planner choose a seq scan once the candidate share
    grows (~10% at the 5k bucket); materializing the ids first keeps the
    verification bounded to the candidate set.
    """
    ids = _candidate_ids(conn, bigram)
    pattern = f"%{term}%"
    params = {"ids": ids, "pattern": pattern}
    where = """
        p.id = ANY(%(ids)s::bigint[])
        AND p.published IS TRUE
        AND (p.publish_at IS NULL OR p.publish_at <= now())
        AND (p.title ILIKE %(pattern)s OR p.excerpt ILIKE %(pattern)s OR p.content ILIKE %(pattern)s)
    """
    total = conn.execute(f"SELECT count(*) FROM posts p WHERE {where}", params).fetchone()[0]
    rows = conn.execute(
        f"""
        SELECT p.id FROM posts p WHERE {where}
        ORDER BY COALESCE(p.pinned, false) DESC,
                 COALESCE(p.publish_at, p.created_at) DESC,
                 p.id DESC
        LIMIT 10
        """,
        params,
    ).fetchall()
    return total, len(rows)


def _candidate_count(conn: psycopg.Connection, term: str) -> tuple[int, str | None, int]:
    """Return an upper-bound candidate count, chosen bigram, requested count.

    The count deliberately ignores the published/scheduled filters: an
    all-post count is an upper bound on the public count, so routing below the
    threshold remains safe, and it avoids joining 50k posts just to make a
    decision.
    """
    bigrams = sorted(_bigrams(term))
    if not bigrams:
        return 0, None, 0
    rows = conn.execute(
        """
        SELECT bigram, count(*)::int
        FROM perf_post_bigrams
        WHERE bigram = ANY(%(bigrams)s)
        GROUP BY bigram
        """,
        {"bigrams": bigrams},
    ).fetchall()
    counts = dict(rows)
    if len(counts) < len(bigrams):
        # A missing bigram means no exact match can contain the term. Return
        # no chosen bigram so the router can short-circuit instead of feeding
        # an absent key to a join (where the planner may pick a seq scan).
        return 0, None, len(bigrams)
    chosen = min(counts, key=counts.__getitem__)
    return counts[chosen], chosen, len(bigrams)


def main() -> None:
    raw = os.environ.get("PERF_DATABASE_URL", "").strip()
    if not raw:
        raise SystemExit("Set PERF_DATABASE_URL to the 50k perf database (name must end with _perf)")
    url = make_url(raw)
    if not (url.database or "").endswith("_perf"):
        raise SystemExit(f"Refusing to benchmark {url.database!r}: database name must end with _perf")

    sync_url = _sync_url(url).render_as_string(hide_password=False)
    print(
        f"thresholds: direct <= {DIRECT_THRESHOLD:,}, ids <= {ROUTER_THRESHOLD:,}; "
        "candidate counts are all-post upper bounds"
    )
    print("== build CJK bigram sidecar ==")
    with psycopg.connect(sync_url) as conn, psycopg.connect(sync_url) as write_conn:
        try:
            rows = build_bigrams(conn, write_conn)
            print(f"  bigram rows: {rows:,}")
            print()
            print(
                f"{'label':<12} {'term':<8} {'cand':>7} {'route':<8} {'decide':>8} "
                f"{'direct':>8} {'ids':>8} {'fallback':>9}"
            )
            for label, term in TERMS:
                decision_ms, (candidate, chosen, requested) = _timed(lambda term=term: _candidate_count(conn, term))
                assert chosen is None or requested > 0
                direct_ms, direct_result = _timed(lambda term=term, chosen=chosen: _query(conn, term, chosen))
                ids_ms, ids_result = (
                    _timed(lambda term=term, chosen=chosen: _query_via_ids(conn, term, chosen))
                    if chosen is not None
                    else (float("nan"), direct_result)
                )
                fallback_ms, fallback_result = _timed(lambda term=term: _query(conn, term, None))
                if not (direct_result == ids_result == fallback_result):
                    raise SystemExit(
                        f"router changed semantics for {term!r}: "
                        f"direct={direct_result}, ids={ids_result}, fallback={fallback_result}"
                    )
                if chosen is None or candidate > ROUTER_THRESHOLD:
                    route = "fallback"
                    routed_ms = fallback_ms
                elif candidate <= DIRECT_THRESHOLD:
                    route = "direct"
                    routed_ms = direct_ms
                else:
                    route = "ids"
                    routed_ms = ids_ms
                print(
                    f"{label:<12} {term:<8} {candidate:>7,} {route:<8} {decision_ms:>8.2f} "
                    f"{direct_ms:>8.2f} {ids_ms:>8.2f} {fallback_ms:>9.2f}  routed={routed_ms:.2f} ms"
                )
        finally:
            conn.execute("DROP TABLE IF EXISTS perf_post_bigrams")
            conn.commit()


if __name__ == "__main__":
    main()
