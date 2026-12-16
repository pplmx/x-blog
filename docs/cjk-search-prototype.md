# CJK search prototype (50k posts)

> **Historical snapshot — exploratory prototype (not shipped).** This is a
> point-in-time experiment against the scratch `xblog_50k_perf` database. The
> implemented behavior lives in
> [search-router-integration.md](./search-router-integration.md); see the
> [documentation map](./README.md).

An experiment against the scratch `xblog_50k_perf` database. It is **not a
production migration**: no app schema or query path changes yet.

## Dataset

```bash
PERF_DATABASE_URL='postgresql://user:password@host:5432/xblog_50k_perf' \
  PERF_POSTS=50000 PERF_COMMENTS=15000 just perf-seed
```

The seed posts share a ~3 KB CJK body (common terms) plus 20 random CJK words
per post. Post 4242 carries two rare markers: `龘靐` and `龘靐龘靐`.

The prototype compares the current repository path against:

- `pg_trgm` GIN indexes on `title`, `excerpt`, and `content`;
- a sidecar table of **distinct CJK bigrams per post** (3,100,363 rows),
  queried by bigram membership and verified with the original `ILIKE`.

Reproduce with `just cjk-prototype` after seeding.

## Results (PostgreSQL 19, best of 2)

| Query                                    | Baseline repository | pg_trgm GIN | CJK bigram sidecar |
| ---------------------------------------- | ------------------: | ----------: | -----------------: |
| `评论` (common, all 45,928 public posts) |            3,983 ms |    3,973 ms |           2,753 ms |
| `缓存` (moderate, 41,362)                |            4,915 ms |    4,929 ms |           3,290 ms |
| `龘靐` (rare 2-char, 1)                  |            5,742 ms |    5,690 ms |         **1.4 ms** |
| `龘靐龘靐` (rare 4-char, 1)              |            5,863 ms |  **6.3 ms** |         **1.1 ms** |

The baseline includes the repository's count + list query and relationship
loading. The bigram figures measure the equivalent count + list predicate, not
the full repository serializer.

## What the experiment shows

- **`pg_trgm` is excellent for selective 3+ character terms** (5.9 s → 6.3 ms
  here) but cannot accelerate a 2-character `%xx%` lookup. It also does nothing
  when the term matches nearly every document.
- **The bigram sidecar makes rare 2- and 4-character terms interactive**
  (1–2 ms), which `ILIKE`/trigram cannot do.
- **Neither index fixes common terms**: when 92% of posts match, the count over
  ~46k rows dominates; the bigram route still takes 2.7–3.3 s.
- The bigram table is 3.1M rows for 50k posts (distinct bigrams only), so it is
  feasible, but it needs a backfill and write-time maintenance before it can be
  a production path.

## Recommended next step

Do **not** ship this sidecar as-is. A follow-up prototype now measures the
selectivity-aware route described below:
[`cjk-selectivity-router.md`](./cjk-selectivity-router.md).

Prototype a selectivity-aware route:

1. Keep the exact `ILIKE` path as the semantic fallback.
2. For a selective term, query the bigram table first; use its candidate count
   to decide whether the bigram path or `ILIKE` wins.
3. For 3+ character terms, compare with a `pg_trgm` expression index; it is
   simpler than maintaining a sidecar and already has a clear win on rare
   queries.
4. Decide whether the server can install `pg_bigm` or a CJK tokenizer; either
   would remove the custom sidecar, but both are extensions the current dev
   server does not provide.

The common-term result also argues for **caching/limiting broad searches** and
for treating search as a rate-limited feature rather than trying to index every
possible two-character substring.
