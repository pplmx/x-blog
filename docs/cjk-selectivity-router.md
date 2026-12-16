# Selectivity-aware CJK search router (50k posts)

> **Historical snapshot — exploratory prototype (pre-integration).** This is a
> point-in-time experiment against the scratch `xblog_50k_perf` database. The
> implemented behavior lives in
> [search-router-integration.md](./search-router-integration.md); see the
> [documentation map](./README.md).

A second prototype on the scratch `xblog_50k_perf` database. It routes a
single CJK term between three paths:

1. **direct**: drive from the bigram lookup and join back to `posts`;
2. **ids**: materialize the bigram's `post_id`s, then verify only those rows;
3. **fallback**: keep the current `ILIKE` scan, which is also the semantic
   verifier for every path.

It still does not change app code. The goal is to find the candidate-count
range where an index route beats the plain scan without letting the query
planner fall off a cliff.

## How the decision is made

- Extract distinct CJK bigrams from the term.
- Count the **rarest** CJK bigram in the sidecar. The count ignores the
  published/scheduled filters, making it a safe **all-post upper bound**; if the
  upper bound is below the threshold, the public candidate count is too.
- No CJK bigram (for example a one-character term) always uses fallback.

The seed now adds markers in published-rate buckets. Their bigrams are
disjoint, so each marker's candidate count is controlled:

| Seed bucket | Marker |
| ----------- | ------ |
| 100         | `龖龗` |
| 1,000       | `龘龖` |
| 5,000       | `龗龘` |
| 10,000      | `靐龖` |
| 20,000      | `龘龗` |
| 40,000      | `龖靐` |

Post 4242 still carries the rare 2- and 4-character markers `龘靐` and
`龘靐龘靐`.

Reproduce after seeding:

```bash
PERF_DATABASE_URL='postgresql://user:password@host:5432/xblog_50k_perf' \
  PERF_POSTS=50000 PERF_COMMENTS=15000 just perf-seed
just cjk-router
```

`ROUTER_THRESHOLD` (prototype default 5,000) and `DIRECT_THRESHOLD` (default 100)
override the route boundaries.

## Results (best of 2, PostgreSQL 19)

| Seed bucket | Term       | Candidate upper bound | Route    | Decide |   Direct |      Ids | Fallback | Routed + decide |
| ----------- | ---------- | --------------------: | -------- | -----: | -------: | -------: | -------: | --------------: |
| common      | `评论`     |                50,000 | fallback | 117 ms | 2,644 ms | 4,051 ms | 3,821 ms |    **3,938 ms** |
| 40k         | `龖靐`     |                40,000 | fallback |   6 ms | 5,948 ms | 4,640 ms | 5,605 ms |    **5,611 ms** |
| 20k         | `龘龗`     |                20,000 | fallback |   3 ms | 5,777 ms | 2,315 ms | 5,602 ms |    **5,605 ms** |
| 10k         | `靐龖`     |                10,000 | fallback |   2 ms | 5,783 ms | 1,162 ms | 5,664 ms |    **5,665 ms** |
| 5k          | `龗龘`     |                 5,000 | ids      | 0.9 ms | 5,694 ms |   587 ms | 5,612 ms |      **588 ms** |
| 1k          | `龘龖`     |                 1,000 | ids      | 0.3 ms | 5,667 ms |   117 ms | 5,665 ms |      **117 ms** |
| 100         | `龖龗`     |                   100 | direct   | 0.3 ms |    13 ms |    13 ms | 5,639 ms |       **13 ms** |
| rare 2      | `龘靐`     |                     1 | direct   | 0.3 ms |   1.1 ms |   0.6 ms | 5,547 ms |      **1.4 ms** |
| rare 4      | `龘靐龘靐` |                     1 | direct   | 0.3 ms |   1.1 ms |   0.5 ms | 5,539 ms |      **1.4 ms** |

All three SQL paths returned the same count and row count for every term; the
script aborts if they diverge. Fallback includes the count and list query; the
other routes use the same predicate with the bigram gate.

## What the route reveals

- **The direct join is only safe at very small candidate counts.** At 5k
  candidates the planner switches to a posts seq scan and the "optimized"
  direct path becomes as slow as fallback (5.7 s).
- **Materializing candidate ids avoids that cliff.** At 5k it is 587 ms instead
  of 5.6 s; at 1k it is 117 ms; at 100 it is 13 ms.
- **The decision query is cheap for selective terms** (under 1 ms at 5k and
  below). It costs 117 ms for the 50k common term because it still counts the
  bigram's 50k rows, but that is small next to the 3.8 s fallback.
- **Broad terms stay slow by design.** A term matching ~92% of the corpus makes
  counting and sorting most of the table unavoidable; indexing cannot turn it
  into an interactive query.

## Recommended next step

Use a **single-term prototype as the unit**, then integrate per
whitespace-separated term:

- keep `ILIKE` as the exact verifier and the fallback;
- choose **direct** for upper bounds at or below ~100, **ids** for ~101–5,000,
  and fallback above that;
- make the threshold configurable and tune it against the real corpus;
- measure the cost of a 5k-element `bigint[]` parameter and the extra round trip
  under production concurrency;
- add write-time bigram maintenance/backfill before considering the sidecar as
  a production index;
- for broad queries, prefer caching/rate limiting over adding more indexes.

The app integration now defaults to 40,000 after the integrated benchmark; the
PostgreSQL implementation applies candidates as `id = ANY (ARRAY(SELECT ...))`
and does not convert them to a bound ID list, so the old asyncpg bind-parameter
cap is gone (the threshold remains a latency policy). See
[`search-router-benchmark.md`](./search-router-benchmark.md). The 5k/1k/100
prototype markers are synthetic. They are useful for locating the planner
cliff, but the next measurement should use sampled real Chinese queries and
their observed hit counts before selecting a permanent threshold. The
search-log sampler and its data-availability findings live in
[`search-selectivity-sampling.md`](./search-selectivity-sampling.md).
