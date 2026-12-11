# Conservative CJK search routing

The router is now wired into `repositories/search.py` behind the optional
`post_search_bigrams` sidecar. It intersects every exact two-character CJK
term's complete set, uses the rarest condition for non-exact routeable terms,
and keeps the exact `ILIKE` clauses only where the sidecar cannot prove the
result. Mixed/long terms that the bigram planner cannot route use the
`pg_trgm` indexes from migration `793cadba80c9` instead.

## Eligibility

A query uses the bigram accelerator when it contains at least one routeable
term: a pure-CJK term of at least two characters with a CJK bigram. For
multi-term queries, every exact two-character set is intersected and the
rarest candidate condition is kept for non-exact terms; exact ILIKE clauses are
skipped for terms whose candidate set is complete. One-character terms,
non-CJK terms, and mixed/long terms do not add a candidate condition
themselves. The API also caps a query at 10 whitespace-separated terms so one
request cannot trigger unbounded route decisions.

A pure-CJK term of exactly two characters has one sidecar bigram equal to the
term itself. When `search_index_state.ready` is true, that candidate set is the
exact result set: the router marks it `exact` and skips the redundant ILIKE
verifier even if the candidate count exceeds the normal threshold. Longer
terms still use the candidate as a superset and keep the ILIKE verifier.

This deliberately keeps mixed terms such as `索引-2714` on the exact ILIKE
path, where the trigram indexes cover them. One-character and longer
non-exact terms still scan when their candidate count exceeds the threshold.

## How safety is kept

`post_search_bigrams` stores distinct bigrams per post. The planner treats
every post with **no sidecar rows** as unindexed and includes it in the
candidate set. Therefore:

- an empty table routes nothing (the candidate count is the whole public
  corpus, above the threshold);
- a partially backfilled table can only make routing less aggressive;
- a matching post can never be omitted merely because the sidecar was not
  populated.

A non-exact candidate set is used only when its public count is at most
`SEARCH_ROUTER_CANDIDATE_LIMIT` (default `40000`). Exact two-character sets
bypass that limit because there is no ILIKE verification left to avoid. On
PostgreSQL the planner applies the condition as
`posts.id = ANY (ARRAY(SELECT post_id ...))`; on SQLite it uses the correlated
`EXISTS` form. Neither form fetches an ID list in application code, so there is
no asyncpg bind-parameter ceiling. The array form is important for performance:
a correlated `EXISTS` allowed the planner to apply the exact `ILIKE` clauses to
every post before the semi-join. Non-exact terms still run their `ILIKE`
verifier over the candidate set; if the rarest bigram is absent, the planner
can prove an empty result without scanning. Rows are
replaced with the post in the same transaction on
create/update/clone/restore/backup-restore and removed on delete.
A complete backfill sets `search_index_state.ready`; while it is false the
planner keeps the unindexed-post candidate union.

## Apply and populate

```bash
cd backend/nova
uv run alembic upgrade head
just search-index-backfill
```

The migration creates the table empty and installs `pg_trgm` GIN indexes over
`title`, `excerpt`, and `content` on PostgreSQL. The trigram indexes cover
mixed/long terms (for example `索引-2714`) that the bigram planner deliberately
leaves on the exact `ILIKE` path. The backfill is a full refresh of every post
and is safe while the app is serving; unindexed posts remain candidates. New
and edited posts maintain their rows immediately after the migration.

Configuration:

```bash
SEARCH_ROUTER_ENABLED=true             # default
SEARCH_ROUTER_CANDIDATE_LIMIT=40000    # non-exact threshold; exact 2-char bypasses it
```

Set `SEARCH_ROUTER_ENABLED=false` to force the original path without a
redeploy.

## Verification and limits

`tests/test_search_router.py` covers row maintenance, selective routing,
exact two-character routing, all-exact multi-term intersection, threshold
fallback for non-exact terms, missing-bigram empty results, unindexed-post
candidates, and mixed/one-character exclusions. The existing CJK search suite
remains the semantic contract.

The threshold is still provisional because the development database has no
representative search-log sample; see
[`search-selectivity-sampling.md`](./search-selectivity-sampling.md). The
sidecar is a candidate/exact-set accelerator, not a replacement for the
`ILIKE` verifier on longer terms or a substitute for a production tokenizer.

## Route observability

Every CJK search emits one INFO event on the independent
`xblog.search_route` logger. The raw query is deliberately not logged; the
stable JSON payload is enough to count route decisions and tune the threshold:

```text
search_route {"candidate_count":1,"limit":40000,"plan_ms":1.24,"reason":"candidate","route":"candidate","term_count":1}
```

Fields:

- `route`: `candidate`, `empty`, or `fallback`
- `reason`: `exact`, `candidate`, `empty`, `missing_bigram`,
  `candidate_limit`, `no_sidecar`, `not_routeable`, `multi_term`, or
  `disabled`. `exact` means the ready sidecar's two-character set is complete;
  `multi_term` means no individual term was routeable. A multi-term search with
  a routeable term reports `candidate`/`exact`/`empty` (or the term's fallback
  reason).
- `candidate_count`: public candidate upper bound when the planner ran
- `limit`: configured candidate limit
- `term_count`: whitespace-term count
- `plan_ms`: route-decision time, excluding the search query itself

The logger is independent of the request logger's `WARNING` floor, so these
lines stay visible. Every decision also updates multiprocess Prometheus
counters/histograms, so a scrape aggregates all uvicorn workers:

- `xblog_search_route_total{route,reason}`
- `xblog_search_route_plan_seconds`
- `xblog_search_route_candidates`

The label set is the fixed planner vocabulary above, never the query text.
`XBlogSearchRouterNoSidecar` alerts when a routeable term has been falling back
with `reason="no_sidecar"` for 30 minutes; `XBlogSearchRoutePlanningSlow`
alerts when decision p95 exceeds 500 ms. Logs remain useful for the raw
`candidate_count`/`plan_ms` fields and for historical examples:

```bash
journalctl -u xblog-backend -o cat \
  | rg '^search_route ' \
  | sed 's/^search_route //' \
  | jq -r '.route + " " + .reason' \
  | sort | uniq -c
```

The integration tests cover the event shape and assert the query text is not
present. The integrated benchmark, the 40k threshold decision, exact
two-character results, and the trigram measurements are in
[`search-router-benchmark.md`](./search-router-benchmark.md).
