# Search-log sampling and threshold validation

> **Historical snapshot — exploratory sampling (2026-12-09).** This records a
> sampling attempt and its data-availability limits, not current operating
> guidance. Implemented search routing lives in
> [search-router-integration.md](./search-router-integration.md); see the
> [documentation map](./README.md).

This is the real-query step after the CJK router prototype. The tool
`backend/nova/scripts/analyze_search_selectivity.py` reads actual
`search_logs` rows, samples the most frequent CJK whitespace terms, measures
candidate/id/fallback paths on the 50k corpus, and sweeps router thresholds
weighted by logged search count.

It is read-only against the log source and writes only the temporary
`perf_post_bigrams` sidecar in a database whose name ends in `_perf`.

## Usage

```bash
SEARCH_LOG_DATABASE_URL='postgresql://user:pass@host:5432/xblog' \
PERF_DATABASE_URL='postgresql://user:pass@host:5432/xblog_50k_perf' \
  just search-selectivity
```

A file-backed SQLite database is also accepted:

```bash
SEARCH_LOG_DATABASE_URL='sqlite:///aurora.db' \
PERF_DATABASE_URL='postgresql://user:pass@host:5432/xblog_50k_perf' \
  just search-selectivity
```

Optional variables: `SEARCH_SAMPLE_LIMIT` (default 25 terms),
`SEARCH_SAMPLE_REPEATS` (default 1), `SEARCH_SAMPLE_ROWS` (default 5,000
source rows), `ROUTER_THRESHOLD`, and `DIRECT_THRESHOLD`. Test-like e2e rows
(`e2esearch…`, `journey-…`, `zzzznotexisting…`, generated 异步编程实* rows) are
excluded from the sample by default; the skipped search count is printed.

## What data was available

| Source                              | Distinct queries | Searches | Usable CJK sample |
| ----------------------------------- | ---------------: | -------: | ----------------- |
| `xblog_test` (development database) |                0 |        0 | none              |
| local `aurora.db`                   |               47 |      194 | 3 terms           |
| `xblog_perf` / `xblog_50k_perf`     |            3,000 |    ~2.9M | synthetic only    |

The local database is mostly browser/e2e test traffic after filtering, and
the perf databases contain the seed's generated `term-<id>` rows. All
environments here are development environments; **no representative
development user-query log was available** (the development database had zero
search rows). The router thresholds were subsequently reviewed by the integrated
benchmark (now 40,000) and remain provisional for real traffic; this run
(2026-12-09: 47 distinct / 194 searches, 3 CJK terms) did not produce the query
distribution needed to confirm them.

## Available sample results

Local `aurora.db` (all-post candidate upper bound; one timing repetition):

| Term               | Weight | Candidate | Actual hits | Route    |  Decision | Fallback |
| ------------------ | -----: | --------: | ----------: | -------- | --------: | -------: |
| `的`               |     80 |         0 |      45,928 | fallback |   0.05 ms | 4,710 ms |
| `评论系统高亮测试` |     10 |         0 |           0 | empty    | 123.49 ms | 5,893 ms |
| `评论`             |      6 |    50,000 |      45,928 | fallback | 111.63 ms | 3,851 ms |

The zero-hit row is a missing-bigram query: every exact match would need a
bigram that does not exist, so the router short-circuits to an empty result.
The common row remains on the fallback path because 50,000 candidates is above
the current 40,000 threshold.

The synthetic mixed-term smoke test exposed a separate limitation:
`索引-2714` has a common CJK prefix, so its rarest bigram candidate count is
still ~45,000, while the full term has zero hits because the unique suffix is
ASCII. Bigram-only routing cannot see that suffix; the `pg_trgm` indexes added
in migration `793cadba80c9` handle this mixed/long path, while the bigram
planner remains limited to pure-CJK terms.

## Threshold sweep

With the available local sample, all measured CJK terms are in the `0` or
`40k+` candidate buckets, so every threshold from 0 to 40,000 produced the
same route mix (`empty` / `fallback`). This does not validate the intermediate
100–40,000 ranges; it only confirms the zero-result short-circuit and the broad
fallback behavior.

The synthetic sample (not a user-query distribution) also showed only
`0` and `40k+` buckets, so it cannot select a production threshold either.
The local 2026-12-09 sample adds a 50k common bucket but still has no term in
the 100–40,000 range where the candidate decision changes.

## What to collect next

Once the development environment has real developer/reader searches, run the
tool against that `search_logs` source, or export `query,count` rows into
SQLite/PostgreSQL. A useful sample should include:

- at least a few hundred distinct CJK terms, ideally at least 10,000 logged
  searches;
- real mixed CJK/ASCII and one-character queries;
- terms in the 100–40,000 candidate range, where the route decision actually
  changes.

The output reports weighted candidate buckets, route mix, weighted latency,
and regressions versus fallback. Use that report to choose the threshold; do
not keep 40,000 merely because the synthetic markers fit them.
