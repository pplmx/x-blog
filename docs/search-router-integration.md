# Conservative CJK search routing

The router is now wired into `repositories/search.py` behind the optional
`post_search_bigrams` sidecar. It narrows only a **single, pure-CJK** term and
keeps the existing exact `ILIKE` clauses on every routed query.

## Eligibility

A query uses the accelerator only when all of these hold:

- the query contains no ASCII characters;
- it splits into exactly one whitespace term;
- the term is at least two characters long and has at least one CJK bigram.

Mixed CJK/ASCII terms, multi-term searches, one-character terms, and all
non-CJK searches keep their existing path. This deliberately leaves
`索引-2714`-style terms on the full scan until a full-term trigram/tokenizer
path exists.

## How safety is kept

`post_search_bigrams` stores distinct bigrams per post. The planner treats
every post with **no sidecar rows** as unindexed and includes it in the
candidate set. Therefore:

- an empty table routes nothing (the candidate count is the whole public
  corpus, above the threshold);
- a partially backfilled table can only make routing less aggressive;
- a matching post can never be omitted merely because the sidecar was not
  populated.

A candidate set is used only when its public count is at most
`SEARCH_ROUTER_CANDIDATE_LIMIT` (default `20000`). The planner applies the
candidate condition directly in the search query as a correlated `EXISTS`
predicate; it does not fetch an ID list first, so there is no asyncpg bind-param
ceiling and no hard cap on the configured threshold. The exact `ILIKE` clauses
still run over that candidate set; if the rarest bigram is absent, the planner
can prove an empty result without scanning. Rows are replaced with the post in
the same transaction on create/update/clone/restore/backup-restore and removed
on delete.
A complete backfill sets `search_index_state.ready`; while it is false the
planner keeps the unindexed-post candidate union.

## Apply and populate

```bash
cd backend/nova
uv run alembic upgrade head
just search-index-backfill
```

The migration creates the table empty. The backfill is a full refresh of every
post and is safe while the app is serving; unindexed posts remain candidates.
New and edited posts maintain their rows immediately after the migration.

Configuration:

```bash
SEARCH_ROUTER_ENABLED=true             # default
SEARCH_ROUTER_CANDIDATE_LIMIT=20000    # default latency threshold; no ID-list cap
```

Set `SEARCH_ROUTER_ENABLED=false` to force the original path without a
redeploy.

## Verification and limits

`tests/test_search_router.py` covers row maintenance, selective routing,
threshold fallback, missing-bigram empty results, unindexed-post candidates,
and mixed/one-character exclusions. The existing CJK search suite remains the
semantic contract.

The threshold is still provisional because the development database has no
representative search-log sample; see
[`search-selectivity-sampling.md`](./search-selectivity-sampling.md). The
sidecar is a candidate accelerator, not a replacement for the exact
`ILIKE` verifier or a substitute for a production tokenizer.

## Route observability

Every CJK search emits one INFO event on the independent
`xblog.search_route` logger. The raw query is deliberately not logged; the
stable JSON payload is enough to count route decisions and tune the threshold:

```text
search_route {"candidate_count":1,"limit":20000,"plan_ms":1.24,"reason":"candidate","route":"candidate","term_count":1}
```

Fields:

- `route`: `candidate`, `empty`, or `fallback`
- `reason`: `candidate`, `empty`, `missing_bigram`, `candidate_limit`,
  `no_sidecar`, `not_routeable`, `multi_term`, or `disabled`
- `candidate_count`: public candidate upper bound when the planner ran
- `limit`: configured candidate limit
- `term_count`: whitespace-term count
- `plan_ms`: route-decision time, excluding the search query itself

The logger is independent of the request logger's `WARNING` floor, so these
lines stay visible. They are per-process log events rather than in-process
counters, which avoids the multi-worker partial-metric problem documented for
`/metrics`. Aggregate them in the deployment log store; an example:

```bash
journalctl -u xblog-backend -o cat \
  | rg '^search_route ' \
  | sed 's/^search_route //' \
  | jq -r '.route + " " + .reason' \
  | sort | uniq -c
```

The integration tests cover the event shape and assert the query text is not
present. The integrated benchmark and threshold decision are in
[`search-router-benchmark.md`](./search-router-benchmark.md).
