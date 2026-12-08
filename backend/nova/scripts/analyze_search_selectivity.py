"""Sample real search logs and validate the CJK router thresholds.

This script is read-only against the search-log source and writes only the
temporary bigram sidecar in an explicitly named ``_perf`` corpus database. It
does not change application code or production data.

Inputs (environment):

- ``SEARCH_LOG_DATABASE_URL``: a SQLite or PostgreSQL database with a
  ``search_logs(query, count)`` table. Read-only.
- ``PERF_DATABASE_URL``: the scratch PostgreSQL corpus whose name ends in
  ``_perf``. Its ``perf_post_bigrams`` table is rebuilt and dropped.

Optional:

- ``SEARCH_SAMPLE_LIMIT`` (default 25): max distinct CJK terms to measure.
- ``SEARCH_SAMPLE_REPEATS`` (default 1): timing repetitions per route.
- ``ROUTER_THRESHOLD`` / ``DIRECT_THRESHOLD``: same defaults as the router
  prototype (20,000 / 100).

Run:

    SEARCH_LOG_DATABASE_URL=sqlite:///aurora.db \\
    PERF_DATABASE_URL=postgresql://user:pass@host:5432/xblog_50k_perf \\
        .venv/bin/python scripts/analyze_search_selectivity.py
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
from dataclasses import dataclass

import psycopg
from sqlalchemy.engine import make_url

sys.path.insert(0, ".")

from prototype_cjk_search import _sync_url, _timed, build_bigrams  # noqa: E402
from prototype_selectivity_router import (  # noqa: E402
    DIRECT_THRESHOLD,
    ROUTER_THRESHOLD,
    _candidate_count,
    _query,
    _query_via_ids,
)

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_TEST_QUERY = re.compile(
    r"(?:^e2esearch\d+$|journey-\d+|zzzznotexisting|^异步编程实[战贱]·\d+$|^评论搜索journey)",
    re.IGNORECASE,
)
_THRESHOLDS = (0, 50, 100, 250, 500, 1_000, 2_000, 5_000, 10_000, 20_000, 40_000)


@dataclass(frozen=True)
class Measurement:
    term: str
    weight: int
    candidate: int
    chosen: str | None
    requested: int
    missing_bigram: bool
    decision_ms: float
    direct_ms: float
    ids_ms: float
    fallback_ms: float
    actual_hits: int


def _source_connection(url):
    """Open a read-only search-log connection for SQLite or PostgreSQL."""
    parsed = make_url(url)
    if parsed.drivername.startswith("sqlite"):
        path = parsed.database or ""
        if not path or path == ":memory:":
            raise SystemExit("SEARCH_LOG_DATABASE_URL must point at a file-backed SQLite DB")
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True)

    conn = psycopg.connect(_sync_url(parsed).render_as_string(hide_password=False))
    conn.execute("SET TRANSACTION READ ONLY")
    return conn


def _fetch_search_logs(url: str) -> tuple[list[tuple[str, int]], int, int, str]:
    conn = _source_connection(url)
    try:
        stats = conn.execute("SELECT count(*), coalesce(sum(count), 0) FROM search_logs").fetchone()
        rows = conn.execute(
            f"""
            SELECT query, count
            FROM search_logs
            WHERE query IS NOT NULL AND count > 0
            ORDER BY count DESC, last_searched_at DESC
            LIMIT {int(os.environ.get("SEARCH_SAMPLE_ROWS", "5000"))}
            """
        ).fetchall()
        db_name = make_url(url).database or "unknown"
        return [(str(q), int(c)) for q, c in rows], int(stats[0]), int(stats[1]), db_name
    except (sqlite3.Error, psycopg.Error) as exc:
        raise SystemExit(f"Could not read search_logs from {url!r}: {exc}") from exc
    finally:
        conn.close()


def _terms(rows: list[tuple[str, int]]) -> tuple[list[tuple[str, int]], int, int]:
    """Aggregate CJK whitespace terms; return (terms, skipped-test rows, ascii rows)."""
    weights: dict[str, int] = {}
    skipped_tests = 0
    ascii_rows = 0
    for query, count in rows:
        if not query.strip():
            continue
        if _TEST_QUERY.search(query):
            skipped_tests += count
            continue
        for term in query.split():
            if _CJK_RUN.search(term):
                weights[term] = weights.get(term, 0) + count
            else:
                ascii_rows += count
    terms = sorted(weights.items(), key=lambda item: (-item[1], item[0]))
    limit = max(1, int(os.environ.get("SEARCH_SAMPLE_LIMIT", "25")))
    return terms[:limit], skipped_tests, ascii_rows


def _measure(conn: psycopg.Connection, term: str, weight: int, repeats: int) -> Measurement:
    decision_ms, (candidate, chosen, requested) = _timed(
        lambda term=term: _candidate_count(conn, term), repeats=repeats
    )
    missing_bigram = chosen is None and requested > 0
    if missing_bigram:
        # Every exact match must contain every bigram. A missing one proves
        # there are no hits, so a production router can skip all DB work.
        direct_ms, direct_result = 0.0, (0, 0)
        ids_ms, ids_result = 0.0, (0, 0)
    else:
        direct_ms, direct_result = _timed(lambda term=term, chosen=chosen: _query(conn, term, chosen), repeats=repeats)
        if chosen is None:
            ids_ms, ids_result = float("nan"), direct_result
        else:
            ids_ms, ids_result = _timed(
                lambda term=term, chosen=chosen: _query_via_ids(conn, term, chosen), repeats=repeats
            )
    fallback_ms, fallback_result = _timed(lambda term=term: _query(conn, term, None), repeats=repeats)
    if missing_bigram and fallback_result != (0, 0):
        raise SystemExit(f"missing-bigram short-circuit was wrong for {term!r}: fallback={fallback_result}")
    if not (direct_result == ids_result == fallback_result):
        raise SystemExit(
            f"route changed semantics for {term!r}: direct={direct_result}, ids={ids_result}, fallback={fallback_result}"
        )
    return Measurement(
        term=term,
        weight=weight,
        candidate=candidate,
        chosen=chosen,
        requested=requested,
        missing_bigram=missing_bigram,
        decision_ms=decision_ms,
        direct_ms=direct_ms,
        ids_ms=ids_ms,
        fallback_ms=fallback_ms,
        actual_hits=fallback_result[0],
    )


def _route(m: Measurement, threshold: int) -> tuple[str, float]:
    if m.missing_bigram:
        return "empty", 0.0
    if m.chosen is None or m.candidate > threshold:
        return "fallback", m.fallback_ms
    if m.candidate <= DIRECT_THRESHOLD:
        return "direct", m.direct_ms
    return "ids", m.ids_ms


def _bucket(candidate: int) -> str:
    for upper, label in (
        (0, "0"),
        (100, "1-100"),
        (1_000, "101-1k"),
        (5_000, "1k-5k"),
        (10_000, "5k-10k"),
        (20_000, "10k-20k"),
        (40_000, "20k-40k"),
        (10**18, "40k+"),
    ):
        if candidate <= upper:
            return label
    return "40k+"


def _print_sample(measurements: list[Measurement]) -> None:
    print()
    print(
        f"{'term':<18} {'weight':>8} {'candidate':>9} {'hits':>8} {'route':<9} "
        f"{'decision':>9} {'direct':>9} {'ids':>9} {'fallback':>9}"
    )
    for m in measurements:
        route, _ = _route(m, ROUTER_THRESHOLD)
        print(
            f"{m.term:<18} {m.weight:>8} {m.candidate:>9} {m.actual_hits:>8} {route:<9} "
            f"{m.decision_ms:>9.2f} {m.direct_ms:>9.2f} {m.ids_ms:>9.2f} {m.fallback_ms:>9.2f}"
        )


def _print_buckets(measurements: list[Measurement]) -> None:
    buckets: dict[str, list[Measurement]] = {}
    for m in measurements:
        buckets.setdefault(_bucket(m.candidate), []).append(m)
    total_weight = sum(m.weight for m in measurements) or 1
    print()
    print("== candidate distribution (CJK terms, weighted by log count) ==")
    print(f"{'bucket':<10} {'terms':>6} {'weight':>9} {'share':>8}")
    for label in ("0", "1-100", "101-1k", "1k-5k", "5k-10k", "10k-20k", "20k-40k", "40k+"):
        rows = buckets.get(label, [])
        weight = sum(m.weight for m in rows)
        print(f"{label:<10} {len(rows):>6} {weight:>9} {weight / total_weight:>7.1%}")


def _print_thresholds(measurements: list[Measurement]) -> None:
    print()
    print("== threshold sweep ==")
    print(f"{'threshold':>9} {'weighted total':>15} {'vs fallback':>12} {'regressions':>12} {'route mix':>11}")
    baseline = sum(m.weight * m.fallback_ms for m in measurements) / (sum(m.weight for m in measurements) or 1)
    best: tuple[int, float, int] | None = None
    for threshold in _THRESHOLDS:
        total = 0.0
        regressions = 0
        mix: dict[str, int] = {}
        for m in measurements:
            route, query_ms = _route(m, threshold)
            total += m.weight * (m.decision_ms + query_ms)
            mix[route] = mix.get(route, 0) + m.weight
            if route != "fallback" and m.decision_ms + query_ms > m.fallback_ms * 1.05:
                regressions += 1
        weighted = total / (sum(m.weight for m in measurements) or 1)
        if best is None or (regressions, weighted) < (best[0], best[1]):
            best = (regressions, weighted, threshold)
        mix_text = "/".join(f"{key}:{value}" for key, value in sorted(mix.items()))
        print(f"{threshold:>9} {weighted:>15.2f} {weighted / baseline:>11.1%} {regressions:>12} {mix_text:>11}")
    assert best is not None
    print(f"best by (regressions, weighted total): threshold={best[2]:,} with {best[1]:.2f} ms, {best[0]} regressions")


def main() -> None:
    log_url = os.environ.get("SEARCH_LOG_DATABASE_URL", "").strip()
    perf_url = os.environ.get("PERF_DATABASE_URL", "").strip()
    if not log_url or not perf_url:
        raise SystemExit("Set SEARCH_LOG_DATABASE_URL and PERF_DATABASE_URL (perf DB name must end _perf)")

    rows, distinct, total_searches, source_db = _fetch_search_logs(log_url)
    print(f"source database: {source_db}")
    print(f"source rows: {distinct:,} distinct queries / {total_searches:,} searches; loaded {len(rows):,} rows")
    if source_db.endswith("_perf"):
        print("WARNING: source looks like a perf seed, not production query logs")
    terms, skipped_tests, ascii_rows = _terms(rows)
    print(f"sample terms: {len(terms)} CJK; skipped test-like rows: {skipped_tests:,}; ASCII-only rows: {ascii_rows:,}")
    if not rows:
        raise SystemExit("No search logs available: seed/run the app and search first, or point at a production dump")
    if not terms:
        raise SystemExit("No CJK sample terms after filtering; nothing to validate")

    url = make_url(perf_url)
    if not (url.database or "").endswith("_perf"):
        raise SystemExit(f"Refusing to write the sidecar to {url.database!r}: corpus name must end with _perf")
    sync_url = _sync_url(url).render_as_string(hide_password=False)
    repeats = max(1, int(os.environ.get("SEARCH_SAMPLE_REPEATS", "1")))

    with psycopg.connect(sync_url) as conn, psycopg.connect(sync_url) as write_conn:
        try:
            bigram_rows = build_bigrams(conn, write_conn)
            print(f"corpus sidecar rows: {bigram_rows:,}; repeats: {repeats}")
            measurements = [_measure(conn, term, weight, repeats) for term, weight in terms]
            _print_sample(measurements)
            _print_buckets(measurements)
            _print_thresholds(measurements)
            print()
            print(
                f"current router: direct<={DIRECT_THRESHOLD}, ids<={ROUTER_THRESHOLD}, fallback above; "
                "candidate counts are all-post upper bounds"
            )
        finally:
            conn.execute("DROP TABLE IF EXISTS perf_post_bigrams")
            conn.commit()


if __name__ == "__main__":
    main()
