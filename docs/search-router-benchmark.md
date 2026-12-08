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

> **Historical measurements.** The tables below were collected with the
> previous ID-list implementation, which hard-capped candidates at 20,000 to
> stay under asyncpg's bind-parameter limit. The current implementation applies
> a correlated `EXISTS` condition in the search query and has no ID-list cap;
> re-run this benchmark on the 50k corpus before changing the default
> threshold. The 50,000-threshold sweep point is included so the 36,733-candidate
> bucket can be measured without the old failure mode.

## Dataset

- 50,000 posts, 3,176,463 distinct post bigrams
- 45,928 publicly visible posts
- synthetic selectivity buckets from `scripts/seed_perf_db.py`
- 100/1k/5k/10k/20k/40k markers, plus rare 2/4-character markers

## Route decisions (default limit 20,000)

| Case        | Term        | Candidate |   Hits | Route           |
| ----------- | ----------- | --------: | -----: | --------------- |
| rare 4-char | `龘靐龘靐`  |         1 |      1 | candidate       |
| bucket 100  | `龖龗`      |        94 |     94 | candidate       |
| bucket 1k   | `龘龖`      |       926 |    926 | candidate       |
| bucket 5k   | `龗龘`      |     4,606 |  4,606 | candidate       |
| bucket 10k  | `靐龖`      |     9,192 |  9,192 | candidate       |
| bucket 20k  | `龘龗`      |    18,396 | 18,396 | candidate       |
| bucket 40k  | `龖靐`      |    36,733 | 36,733 | candidate_limit |
| common      | `评论`      |    45,928 | 45,928 | candidate_limit |
| one-char    | `的`        |         — | 45,928 | not_routeable   |
| mixed       | `索引-2714` |         — |      0 | not_routeable   |
| multi-term  | `评论 缓存` |         — | 41,362 | not_routeable   |
| ascii       | `python`    |         — |      0 | not_routeable   |

## Real `search_posts` latency

Best of three, same session, router disabled versus enabled with the 20k limit.

| Case        | Router off |    Router on |     Delta |   Rows |
| ----------- | ---------: | -----------: | --------: | -----: |
| rare 4-char |   5,641 ms |   **5.6 ms** | −5,636 ms |      1 |
| bucket 100  |   5,690 ms |    **18 ms** | −5,672 ms |     94 |
| bucket 1k   |   5,681 ms |   **131 ms** | −5,550 ms |    926 |
| bucket 5k   |   5,671 ms |   **640 ms** | −5,030 ms |  4,606 |
| bucket 10k  |   5,657 ms | **1,261 ms** | −4,396 ms |  9,192 |
| bucket 20k  |   5,681 ms | **2,496 ms** | −3,185 ms | 18,396 |
| bucket 40k  |   5,673 ms |     5,718 ms |    +45 ms | 36,733 |
| common      |   3,891 ms |     3,934 ms |    +44 ms | 45,928 |
| one-char    |   4,759 ms |     4,760 ms |     +1 ms | 45,928 |
| mixed       |   5,887 ms |     5,886 ms |     −1 ms |      0 |
| multi-term  |   8,604 ms |     8,663 ms |    +59 ms | 41,362 |
| ascii       |    2.16 ms |      2.32 ms |  +0.16 ms |      0 |

The on/off differences for non-routeable cases are plan overhead and ordinary
timing noise. The common term pays the candidate-count check before falling
back, but remains dominated by the existing scan.

## Threshold sweep

| Term       | Candidate | Threshold | Route           |  Latency |
| ---------- | --------: | --------: | --------------- | -------: |
| `龘靐龘靐` |         1 |     1,000 | candidate       |   4.6 ms |
| `龘龖`     |       926 |     1,000 | candidate       |   130 ms |
| `龗龘`     |     4,606 |     5,000 | candidate       |   642 ms |
| `靐龖`     |     9,192 |    10,000 | candidate       | 1,258 ms |
| `龘龗`     |    18,396 |    20,000 | candidate       | 2,477 ms |
| `龖靐`     |    36,733 |    20,000 | candidate_limit | 5,710 ms |

## Decision

- Keep the **20,000** default candidate limit as a latency policy until a
  fresh run of the new condition-based implementation justifies a change.
  Every measured candidate set below it was faster through the router than
  through fallback; 18,396 candidates costs ~2.5 s versus ~5.7 s fallback.
- The old hard cap existed only because candidates were fetched into an
  asyncpg `IN` list. The current SQL condition removes that ceiling and the
  failure mode; the threshold is now purely a performance choice, not a
  correctness limit.
- A lower 10,000 limit leaves the 18k bucket on the 5.7 s fallback. The old
  ID-list implementation could not route the 36k bucket; the new implementation
  can with a higher threshold, but it must be re-benchmarked before changing
  the default.
- Broad common terms, mixed CJK/ASCII terms, one-character terms, and
  multi-term queries remain fallback by design. Their measured latency is
  unchanged (within noise); they need separate tokenizer/trigram or caching
  work, not a larger candidate limit.
- These are synthetic markers. Re-run after real development search logs
  accumulate; the 20k limit is a measured engineering boundary, not a
  production SLO.
