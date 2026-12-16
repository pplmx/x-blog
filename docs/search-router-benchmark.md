# Integrated CJK search-router benchmark

> **Historical benchmark snapshot (2026-12-10 / 2026-12-12).** These
> measurements supported the router integration decision; they are not current
> operating instructions. Implemented behavior lives in
> [search-router-integration.md](./search-router-integration.md); see the
> [documentation map](./README.md).

This benchmark runs the real `repositories.search_posts` path against the 50k
scratch corpus after the bigram sidecar is fully backfilled. It is the
integration check for [`search-router-integration.md`](./search-router-integration.md),
not the earlier raw-SQL selectivity prototype.

```bash
cd backend/nova
DATABASE_URL='...xblog_50k_perf' uv run alembic upgrade head
DATABASE_URL='...xblog_50k_perf' uv run python scripts/backfill_search_bigrams.py
PERF_DATABASE_URL='...xblog_50k_perf' just bench-search-router
```

The backfill must also set `search_index_state.ready = true`; the script does
that after a complete refresh. Without it the router retains the unindexed-post
safety union and is intentionally slower.

Measurements below were taken on 2026-12-10 against PostgreSQL 19. The
candidate predicate is `posts.id = ANY (ARRAY(SELECT ...))`; the correlated
`EXISTS` form let the planner apply the exact `ILIKE` predicates to every post
before the semi-join. The array form starts from the bigram index and probes
posts by id.

## Dataset

- 50,000 posts, 3,176,463 distinct post bigrams
- 45,928 publicly visible posts
- synthetic selectivity buckets from `scripts/seed_perf_db.py`
- 100/1k/5k/10k/20k/40k markers, plus rare 2/4-character markers

## Route decisions

| Case        | Seed marker  | Candidate |   Hits | Route              |
| ----------- | ------------ | --------: | -----: | ------------------ |
| rare 4-char | `RARE-4`     |         1 |      1 | candidate          |
| bucket 100  | `BUCKET-100` |        94 |     94 | exact              |
| bucket 1k   | `BUCKET-1K`  |       926 |    926 | exact              |
| bucket 5k   | `BUCKET-5K`  |     4,606 |  4,606 | exact              |
| bucket 10k  | `BUCKET-10K` |     9,192 |  9,192 | exact              |
| bucket 20k  | `BUCKET-20K` |    18,396 | 18,396 | exact              |
| bucket 40k  | `BUCKET-40K` |    36,733 | 36,733 | exact              |
| common      | `评论`       |    45,928 | 45,928 | exact              |
| one-char    | `的`         |         — | 45,928 | not_routeable      |
| mixed       | `索引-2714`  |         — |      0 | not_routeable      |
| multi-term  | `评论 缓存`  |         — | 41,362 | exact intersection |
| ascii       | `python`     |         — |      0 | not_routeable      |

The `RARE-4` / `BUCKET-*` labels are synthetic selectivity markers from
`scripts/seed_perf_db.py`; the actual seed terms are intentionally unusual
rare CJK characters, not user-facing text or corrupted encoding.

A ready sidecar makes a two-character pure-CJK term exact: the sidecar bigram
equals the term, so the router can skip the exact ILIKE verifier. That applies
even when the candidate count exceeds `SEARCH_ROUTER_CANDIDATE_LIMIT`.

## Real `search_posts` latency

Best of three, same session, router disabled versus enabled with the 40k
default. The mixed row uses the `pg_trgm` indexes and is not a fallback scan.

| Case        |  Router off |     Router on |        Delta |   Rows |
| ----------- | ----------: | ------------: | -----------: | -----: |
| rare 4-char |     2.59 ms |   **4.22 ms** |     +1.63 ms |      1 |
| bucket 100  | 5,633.79 ms |   **5.24 ms** | −5,628.55 ms |     94 |
| bucket 1k   | 6,270.72 ms |   **7.36 ms** | −6,263.36 ms |    926 |
| bucket 5k   | 6,261.67 ms |  **14.74 ms** | −6,246.93 ms |  4,606 |
| bucket 10k  | 6,279.49 ms |  **26.53 ms** | −6,252.96 ms |  9,192 |
| bucket 20k  | 6,294.69 ms |  **60.41 ms** | −6,234.28 ms | 18,396 |
| bucket 40k  | 6,314.91 ms | **119.95 ms** | −6,194.96 ms | 36,733 |
| common      | 4,353.84 ms | **147.55 ms** | −4,206.29 ms | 45,928 |
| one-char    | 5,292.91 ms |   5,305.38 ms |    +12.47 ms | 45,928 |
| mixed       |     5.70 ms |       5.13 ms |     −0.57 ms |      0 |
| ascii       |     2.26 ms |       2.40 ms |     +0.14 ms |      0 |
| multi-term  | 4,288.66 ms | **180.59 ms** | −4,108.07 ms | 41,362 |

The common term now uses the exact sidecar route rather than the former
candidate-limit fallback. The remaining 147 ms includes the exact count and
eager-loaded page; the ordered page itself is served by
`ix_posts_effective_publish` (migration `e6f7a8b9c0d1`) and measured at
0.416 ms in `EXPLAIN ANALYZE` on this corpus. Before that index the page query
sorted all 45,928 matches and took about 1.9 s.

## Threshold sweep

For a two-character pure-CJK term the route is `exact` at every threshold; the
threshold no longer controls common two-character words. It still controls
non-exact, longer terms. The earlier 4-char rare marker stays `candidate` at
all tested thresholds and costs about 4–5 ms; the synthetic 2-char buckets
measure 5–120 ms through the exact route.

## `pg_trgm` for mixed/long terms

The trigram indexes from migration `793cadba80c9` cover mixed/long queries such
as `索引-2714` that the bigram planner deliberately leaves on the exact ILIKE
path:

- before: ~5.9 s and 0 hits;
- after: 2.7–3.3 ms for the repository path; the SQL count/page plans were 0.24 ms
  and 0.33 ms with a matching row inserted into the scratch corpus;
- a two-character CJK term does not benefit from trigram indexes; the exact
  bigram route is the faster path for those terms.

The migration requires the PostgreSQL `pg_trgm` extension and a role allowed to
install it. It is PostgreSQL-only; SQLite migrations are a no-op.

The three GIN indexes add modest write cost on the 50k scratch corpus: a
3 KB-content `INSERT` took 3.2 ms and an `UPDATE` took 0.9 ms in a rolled-back
transaction, versus normal query costs measured above.

## Decision

- The default candidate limit stays **40,000** for non-exact terms. Exact
  two-character terms bypass it; raising the limit is no longer needed to make
  the common case fast.
- `评论` drops from the former ~3.9–4.4 s full scan to ~148 ms on the 50k
  corpus; the page query is index-ordered and the exact count uses the sidecar.
- Exact two-character multi-term queries intersect their complete sets:
  `评论 缓存` fell from ~4.3 s to ~181 ms. Three-character/non-exact terms still
  need the ILIKE verifier and a tokenizer/index design; `评论系统 缓存` is about
  4.3 s on the same corpus.
- One-character terms remain rejected at the API boundary; longer common terms
  still need a tokenizer/index design or caching.
- The synthetic markers are a benchmark boundary, not a production SLO.
  Re-run after real development search logs accumulate.

## Follow-up: exact-count reuse and ordered page (2026-12-12)

The 2026-12-10 numbers above left two costs on the common exact term: the
route counted the public candidates, then the repository counted the same set
again, and the page query sorted every matching heap row. Three changes remove
those costs:

- the exact route count is reused as the search total when a single exact term
  has no narrowing filter (no second `COUNT`);
- the exact count is a hash join against `post_search_bigrams` instead of
  `posts.id = ANY(ARRAY(...))` (71 ms → 24 ms for the common bigram);
- the exact page uses a bare `EXISTS` per bigram and, for a common single term,
  a statement-scoped `enable_seqscan/enable_bitmapscan=off` so PostgreSQL walks
  `ix_posts_effective_publish` and stops at `LIMIT` (101 ms → 3–4 ms). The
  settings are reset immediately; SQLite keeps its default planner.

Best of three in one session on the same 50k corpus, `limit=10`:

| Case       |  Router off |    Router on | Speedup |   Rows |
| ---------- | ----------: | -----------: | ------: | -----: |
| bucket 100 | 5,301.83 ms |  **4.75 ms** | 1117.2x |     94 |
| bucket 1k  | 5,860.54 ms |  **9.29 ms** |  630.6x |    926 |
| bucket 5k  | 5,865.87 ms | **30.78 ms** |  190.6x |  4,606 |
| bucket 10k | 5,894.84 ms | **32.37 ms** |  182.1x |  9,192 |
| bucket 20k | 5,901.04 ms | **36.25 ms** |  162.8x | 18,396 |
| bucket 40k | 5,924.27 ms | **45.91 ms** |  129.0x | 36,733 |
| common     | 4,147.89 ms | **38.34 ms** |  108.2x | 45,928 |
| one-char   | 5,035.90 ms |  5,060.03 ms |    1.0x | 45,928 |
| mixed      |     1.53 ms |      1.75 ms |    0.9x |      0 |
| ascii      |     2.25 ms |      2.35 ms |    1.0x |      0 |
| multi-term | 4,038.85 ms | **60.66 ms** |   66.6x | 41,362 |

`评论` is the first hot path in this repository measured at **more than 100x**
end to end: 4,147.89 ms with routing disabled versus 38.34 ms with the exact
route (108.2x). The first request in a fresh process is ~170 ms (SQLAlchemy
compilation and asyncpg planning); the benchmark's best-of-three reports the
warm steady state. The multi-term case is 66.6x rather than 100x because its
exact intersection still needs the public count (49 ms).

The earlier two-`ANY` intersection was also a severe regression on this
corpus: `评论 缓存` took 67 s for COUNT alone with two `id = ANY(ARRAY(...))`
predicates. One bare `EXISTS` per exact bigram fixed both the count and the
page; the end-to-end time fell from 134,135 ms to 60.66 ms.
