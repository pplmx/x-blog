# Invariants and property verification

This document records the invariants that had been implicit in the code and
where each one is now checked. It is deliberately split into three evidence
levels:

1. **Executable property tests** (`backend/nova/tests/test_properties.py`) —
   Hypothesis generates inputs over the real repository/database path.
2. **Finite-state proofs** (`backend/nova/tests/test_invariants_formal.py`) —
   exhaustive BFS over every reachable state of a small model, plus Z3 proofs
   for arithmetic. Each model states which code path it mirrors.
3. **Regression tests** — the concrete test that fails if the fix is removed.

A model proof is not a proof of the Python implementation. It proves the
protocol/algorithm the implementation encodes; the paired regression test and
property test connect that model to the real code. Failure to state an
assumption is a bug in this document, not a stronger proof.

## Invariant catalog

| ID  | Invariant                                                                                                                                                | Code                                                                      | Evidence                                                                                                                                                                                                   | Status                                 |
| --- | -------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------- |
| I1  | A draft or future-scheduled post never appears on a public read path (feed, search, archive, RSS, reader bookmarks/history/likes).                       | `app/repositories/posts.py`, `search.py`, `reader*` visibility predicates | `test_exact_two_character_cjk_search_equals_substring`, existing visibility suites                                                                                                                         | Property + tests                       |
| I2  | For a ready sidecar and a two-character pure-CJK term `t`, the candidate set equals `{post : t in title/excerpt/content}`.                               | `app/search_index.py:decide_term_route`                                   | `test_exact_two_character_cjk_search_equals_substring`                                                                                                                                                     | Property; exact by bigram construction |
| I3  | A multi-term exact query is the intersection of its single-term exact sets.                                                                              | `app/repositories/search.py`                                              | `test_exact_multi_term_search_is_the_intersection`                                                                                                                                                         | Property                               |
| I4  | Pagination is a partition: concatenating pages 1..total_pages reproduces the ordered result set once, and a page past the end is empty.                  | `app/repositories/posts.py:get_posts`                                     | `test_pagination_is_a_stable_partition` + Z3 `test_pagination_arithmetic_is_total_and_disjoint`                                                                                                            | Property + proof                       |
| I5  | A cache fill that read a pre-invalidation snapshot is never published under the post-invalidation namespace token.                                       | `app/shared_cache.py:set_value`                                           | BFS `test_cache_fill_guard_prevents_stale_publication`; counterexample `test_unconditional_cache_fill_reaches_the_stale_publication`; regression `test_a_fill_that_raced_an_invalidation_is_not_published` | Proof + regression                     |
| I6  | An in-flight L2 version read never overwrites a newer local bump with the older token.                                                                   | `app/shared_cache.py:_version`                                            | BFS `test_in_flight_version_read_never_regresses_a_local_bump`; regression `test_an_in_flight_version_read_cannot_regress_a_local_bump`                                                                    | Proof + regression                     |
| I7  | A recovery code is consumed at most once, even when two logins verify the same stored batch concurrently.                                                | `app/auth.py:consume_recovery_code`, admin/reader `login/2fa`             | BFS `test_recovery_code_compare_and_swap_allows_at_most_one_success`; counterexample without CAS; `test_recovery_code_cas_is_at_most_once`                                                                 | Proof + regression                     |
| I8  | `%`, `_` and `\` in a search term match literally, never as LIKE wildcards.                                                                              | `app/repositories/_base.py:escape_like_pattern` + search ILIKE            | `test_like_metacharacters_match_literally`                                                                                                                                                                 | Property                               |
| I9  | Full-content feed HTML contains no active content: no `<script>`, no `on*` attributes, no `javascript:`/`data:`/`vbscript:` URL attributes.              | `app/routers/rss.py:_feed_content_html`                                   | `test_feed_html_never_carries_active_content`                                                                                                                                                              | Property                               |
| I10 | A rate-limit key is the peer address or a canonical IP literal; an untrusted peer's `X-Forwarded-For` never influences it.                               | `app/limiter.py:client_rate_key`                                          | `test_client_rate_key_is_bounded_and_never_trusts_forged_xff`                                                                                                                                              | Property                               |
| I11 | An empty result set has `total_pages = 0`; a non-empty set has exactly `ceil(total/limit)`.                                                              | `app/routers/posts.py`, search response builders                          | Z3 `test_pagination_arithmetic_is_total_and_disjoint`; existing API tests                                                                                                                                  | Proof + tests                          |
| I12 | A cache fill for a process-local namespace never survives a local `bump`/clear (the check and the L1 write are synchronous, with no await between them). | `app/shared_cache.py:set_value`                                           | I5 model; `test_a_new_version_misses_the_old_l2_key`                                                                                                                                                       | Proof + regression                     |

## Counterexamples found

These are real reachable states in the pre-fix models, not hypothetical:

- **Stale cache publication (I5).** Fill captures version 0 and reads the old
  row; an admin write commits and bumps to 1; the fill writes the old payload
  under version 1 because `set_value` captured the version after the DB read.
  Every worker then reads the stale value until TTL. Fixed by capturing the
  token before the read and rejecting a publish whose token changed.
- **Version regression (I6).** A GET of the L2 version token is in flight when
  a local bump installs token 2; the GET returns token 1 and the old code
  overwrote the local map with 1. The worker then read the old namespace.
  Fixed by keeping the already-installed token.
- **Recovery-code replay race (I7).** Two logins read the same hash batch and
  both verify the same code before either commits; both rows are written and
  both get tokens. Fixed with a compare-and-swap on the full stored batch.
- **Two-`ANY` intersection explosion (performance invariant).** Two
  `id = ANY(ARRAY(...))` candidate predicates made PostgreSQL scan the cross
  product: `评论 缓存` took 67 s for COUNT alone. Replaced by one bare `EXISTS`
  per exact bigram; the same query now takes 60.66 ms end to end.
- **Stopword ASCII search was PG-only empty (I17).** The property suite drew
  `query="a"` with a post containing `a`: SQLite's ILIKE matched, PostgreSQL's
  `plainto_tsquery('english','a')` was empty and matched nothing. Fixed by
  checking `numnode()` before choosing the tsvector route; the regression test
  runs on both dialects.

## Bug-to-property map (representative)

The repository has hundreds of `fix:` commits. The properties above cover the
*classes* those fixes belong to; a single property intentionally subsumes many
one-off examples. Representative mappings:

| Past defect                                         | Commit                              | Property/invariant                           |
| --------------------------------------------------- | ----------------------------------- | -------------------------------------------- |
| LIKE `%`/`_` acted as wildcards                     | `issue #20` / escape helper         | I8                                           |
| Draft/scheduled posts leaked on reader surfaces     | `77d47728`, reader visibility fixes | I1                                           |
| Non-deterministic pagination on equal timestamps    | feed ordering `id desc` tiebreak    | I4, I11                                      |
| Stale L2 cache after a write                        | `03077ca4`, `90bf1ddf`              | I5, I6, I12                                  |
| Recovery-code replay                                | `b939e8bb`, `d9f3357b`              | I7                                           |
| Feed/comment HTML XSS via fallback paths            | snippet/feed sanitizer fixes        | I9                                           |
| Forged `X-Forwarded-For` rotated rate-limit buckets | `3578a8f2`                          | I10                                          |
| Two-character CJK search fell back to a 4 s scan    | `848b2969`, `e94fddbb`              | I2, I3                                       |
| CSV formula injection                               | `_csv_safe`                         | covered by export tests (not a property yet) |
| Slug-change soft-404/redirect ordering              | `07653c00`                          | covered by routing tests                     |
| Import-history replay duplicated rows               | idempotent import retry             | covered by history tests                     |
| Unbounded backup arrays                             | `7cf1824b`                          | covered by backup tests                      |

CI, dependency, Docker and migration fixes are enforced by their own gates
(`just ci`, Dependabot/Renovate, image scans); they are not behavioral
properties and are not claimed here.

## How to run

```bash
cd backend/nova
uv run pytest -o addopts="" tests/test_properties.py tests/test_invariants_formal.py

cd frontend/aura
pnpm test -- tests/properties.spec.ts
```

The backend property tests use a 12-example budget per property (Hypothesis
shrinks failures); the formal tests have no sampling. The frontend properties
use a fixed-seed PRNG (600/400/300 iterations per property) so a failure is
reproducible. Both suites are part of the normal coverage runs, so the 80%
gates and CI execute them.

## Known relaxed invariants (accepted counterexamples)

Not every invariant is strict. These are deliberately weaker contracts; a
model checker should be expected to produce the counterexample, and the product
decision is to accept it:

- **Rate limiting across a storage outage.** The shared Valkey window and the
  in-process fallback are separate counters. A client can spend the shared
  budget, lose Valkey, and spend the fallback budget in the same wall-clock
  minute (bounded by `amount` per worker). The availability contract is "never
  unthrottled", not "exactly `amount` across failover". See
  `app/rate_limit.py` and `docs/security.md`.
- **Taxonomy/upload-reference caches are display-only.** They have short TTLs
  and explicit invalidation, but the delete/reference guards re-query the DB, so
  a stale display map cannot authorize a destructive action.
- **Scheduled posts without a worker.** A public read has a bounded fire-on-read
  fan-out (`SCHEDULED_POST_READ_FANOUT_LIMIT`); the periodic worker drains the
  rest. The "exactly once" stamp is durable, but liveness depends on a read or
  the worker, not on wall-clock alone.
- **Cache TTL is a bound, not a proof.** A write invalidates immediately, but a
  value that becomes stale without any write (e.g. `publish_at` crossing) is
  refreshed by TTL or the scheduled fan-out. The code documents the five-minute
  window; the property suite tests writes, not the absence of writes.
- **ASCII search is not substring parity once tsvector has lexemes.**
  PostgreSQL intentionally stems and removes stopwords for lexeme-bearing
  queries; SQLite uses literal substring matching. I17 fixes the empty-tsquery
  case (a stopword-only query), but a mixed query such as `the python` still
  follows tsvector semantics on PostgreSQL (the `the` term is dropped). Making
  every ASCII query literal would discard relevance ranking and the GIN index;
  this remains a documented dialect difference until a tokenizer is chosen.

`docs/agents/domain.md` remains the vocabulary guidance (and `CONTEXT.md`
when present); this document does not redefine product terms.
