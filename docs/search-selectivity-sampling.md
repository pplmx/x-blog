# Search-log sampling and threshold validation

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
| local `aurora.db`                   |               46 |      188 | 2 terms           |
| `xblog_perf` / `xblog_50k_perf`     |            3,000 |    ~2.9M | synthetic only    |

The local database is mostly browser/e2e test traffic after filtering, and
the perf databases contain the seed's generated `term-<id>` rows. All
environments here are development environments; **no representative
development user-query log was available** (the development database had zero
search rows). The router thresholds were subsequently reviewed by the integrated
benchmark (now 100 / 20,000) and remain provisional for real traffic; this run
did not produce the query distribution needed to confirm them.

## Available sample results

Local `aurora.db` (all-post candidate upper bound; one timing repetition):

| Term               | Weight | Candidate | Actual hits | Route    |  Decision | Fallback |
| ------------------ | -----: | --------: | ----------: | -------- | --------: | -------: |
| `的`               |     80 |         0 |      45,928 | fallback |   0.05 ms | 4,710 ms |
| `评论系统高亮测试` |     10 |         0 |           0 | empty    | 123.49 ms | 5,893 ms |

The second row is a missing-bigram zero-hit query: every exact match would
need a bigram that does not exist, so the router short-circuits to an empty
result. The old fallback spent about six seconds proving the same zero.

The synthetic mixed-term smoke test exposed a separate limitation:
`索引-2714` has a common CJK prefix, so its rarest bigram candidate count is
still ~45,000, while the full term has zero hits because the unique suffix is
ASCII. Bigram-only routing cannot see that suffix; a mixed CJK/ASCII query
needs a full-term trigram (or tokenizer) path before it can be treated as
selective.

## Threshold sweep

With the available local sample, all measured CJK terms are in the `0` or
`40k+` candidate buckets, so every threshold from 0 to 20,000 produced the
same route mix (`empty` / `fallback`). This does not validate the intermediate
100–20,000 ranges; it only confirms the zero-result short-circuit and the broad
fallback behavior.

The synthetic sample (not a user-query distribution) also showed only
`0` and `40k+` buckets, so it cannot select a production threshold either.

## What to collect next

Once the development environment has real developer/reader searches, run the
tool against that `search_logs` source, or export `query,count` rows into
SQLite/PostgreSQL. A useful sample should include:

- at least a few hundred distinct CJK terms, ideally at least 10,000 logged
  searches;
- real mixed CJK/ASCII and one-character queries;
- terms in the 100–20,000 candidate range, where the route decision actually
  changes.

The output reports weighted candidate buckets, route mix, weighted latency,
and regressions versus fallback. Use that report to choose the threshold; do
not keep 100 / 20,000 merely because the synthetic markers fit them.
