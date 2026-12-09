# Integrated CJK search-router benchmark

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

Measurements below were taken on 2026-12-09 against PostgreSQL 19. The
candidate predicate is now `posts.id = ANY (ARRAY(SELECT ...))`: the correlated
`EXISTS` form let the planner apply the exact `ILIKE` predicates to every post
before the semi-join. The array form starts from the bigram index and probes
posts by id.

## Dataset

- 50,000 posts, 3,176,463 distinct post bigrams
- 45,928 publicly visible posts
- synthetic selectivity buckets from `scripts/seed_perf_db.py`
- 100/1k/5k/10k/20k/40k markers, plus rare 2/4-character markers

## Route decisions (default limit 40,000)

| Case        | Term        | Candidate |   Hits | Route           |
| ----------- | ----------- | --------: | -----: | --------------- |
| rare 4-char | `龘靐龘靐`  |         1 |      1 | candidate       |
| bucket 100  | `龖龗`      |        94 |     94 | candidate       |
| bucket 1k   | `龘龖`      |       926 |    926 | candidate       |
| bucket 5k   | `龗龘`      |     4,606 |  4,606 | candidate       |
| bucket 10k  | `靐龖`      |     9,192 |  9,192 | candidate       |
| bucket 20k  | `龘龗`      |    18,396 | 18,396 | candidate       |
| bucket 40k  | `龖靐`      |    36,733 | 36,733 | candidate       |
| common      | `评论`      |    45,928 | 45,928 | candidate_limit |
| one-char    | `的`        |         — | 45,928 | not_routeable   |
| mixed       | `索引-2714` |         — |      0 | not_routeable   |
| multi-term  | `评论 缓存` |         — | 41,362 | not_routeable   |
| ascii       | `python`    |         — |      0 | not_routeable   |

## Real `search_posts` latency

Best of three, same session, router disabled versus enabled with the 40k
default. The mixed row is after the `pg_trgm` migration and is no longer a
fallback scan.

| Case        | Router off |    Router on |     Delta |   Rows |
| ----------- | ---------: | -----------: | --------: | -----: |
| rare 4-char |   5,629 ms |   **4.2 ms** | −5,625 ms |      1 |
| bucket 100  |   5,657 ms |    **16 ms** | −5,640 ms |     94 |
| bucket 1k   |   5,665 ms |   **119 ms** | −5,546 ms |    926 |
| bucket 5k   |   5,683 ms |   **576 ms** | −5,107 ms |  4,606 |
| bucket 10k  |   5,653 ms | **1,142 ms** | −4,511 ms |  9,192 |
| bucket 20k  |   5,702 ms | **2,288 ms** | −3,415 ms | 18,396 |
| bucket 40k  |   5,694 ms | **4,686 ms** | −1,008 ms | 36,733 |
| common      |   3,889 ms |     3,931 ms |    +42 ms | 45,928 |
| one-char    |   4,755 ms |     4,744 ms |    −10 ms | 45,928 |
| mixed       |     3.3 ms |       3.3 ms |      0 ms |      0 |
| multi-term  |   8,623 ms |     8,607 ms |    −16 ms | 41,362 |
| ascii       |    2.23 ms |      2.32 ms |  +0.09 ms |      0 |

The common term pays the candidate-count check before falling back, but remains
dominated by the existing scan. Non-routeable cases differ only by plan
overhead and timing noise.

## Threshold sweep

| Term       | Candidate | Threshold | Route           |  Latency |
| ---------- | --------: | --------: | --------------- | -------: |
| `龘靐龘靐` |         1 |     5,000 | candidate       |   4.2 ms |
| `龘龖`     |       926 |     1,000 | candidate       |   121 ms |
| `龗龘`     |     4,606 |     5,000 | candidate       |   572 ms |
| `靐龖`     |     9,192 |    10,000 | candidate       | 1,140 ms |
| `龘龗`     |    18,396 |    20,000 | candidate       | 2,290 ms |
| `龖靐`     |    36,733 |    20,000 | candidate_limit | 5,712 ms |
| `龖靐`     |    36,733 |    40,000 | candidate       | 4,686 ms |
| `评论`     |    45,928 |    40,000 | candidate_limit | 3,910 ms |

## `pg_trgm` for mixed/long terms

The bigram sidecar is only eligible for a single, pure-CJK term. Migration
`793cadba80c9` adds `pg_trgm` GIN indexes on `posts.title`, `excerpt`, and
`content`, so mixed/long queries such as `索引-2714` can use the existing exact
`ILIKE` predicates without a full scan:

- before: ~5.9 s and 0 hits;
- after: 2.7–3.3 ms for the repository path; the SQL count/page plans were 0.24 ms
  and 0.33 ms with a matching row inserted into the scratch corpus;
- a 2-character CJK term still does not benefit from trigram indexes; the
  bigram router remains the selective path for those terms.

The migration requires the PostgreSQL `pg_trgm` extension and a role allowed to
install it. It is PostgreSQL-only; SQLite migrations are a no-op.

The three GIN indexes add modest write cost on the 50k scratch corpus: a
3 KB-content `INSERT` took 3.2 ms and an `UPDATE` took 0.9 ms in a rolled-back
transaction, versus normal query costs measured above.

## Decision

- The default candidate limit is now **40,000**. The 36,733-candidate bucket
  drops from 5.7 s fallback to 4.7 s through the router; the 18,396 bucket is
  2.3 s; the 9,192 bucket is 1.1 s; the 4,606 bucket is 576 ms.
- Do not raise the default to 50,000 just to route the common 45,928-candidate
  term: it measured 3.9 s both ways, while the larger array costs more memory
  and makes the broad path harder to reason about.
- A lower 10,000 or 20,000 limit leaves the 36,733 bucket on the 5.7 s
  fallback. The old 20,000 cap came from the ID-list implementation and is no
  longer a correctness limit; the array predicate has no bind-parameter cap.
- Multi-term queries now use the rarest routeable term as a candidate filter.
  A spot check of `龘龗 评论` (rarest candidate 18,396) took 3.9 s versus the
  8.6 s `评论 缓存` fallback (both terms above the threshold); the exact
  ILIKE clauses still verify every term.
- Broad common two-character terms, one-character terms, and multi-term
  queries whose every term is broad still need caching or a tokenizer design,
  not a larger candidate limit. The post-search response cache covers repeated
  broad searches; the `pg_trgm` migration covers mixed/long queries.
- These are synthetic markers. Re-run after real development search logs
  accumulate; 40k is a measured engineering boundary, not a production SLO.
