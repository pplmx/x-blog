# Invariants and property verification

This document records the invariants that had been implicit in the code and
where each one is now checked. It is deliberately split into three evidence
levels:

1. **Executable property tests** (`backend/nova/tests/contracts/test_properties.py`) —
   Hypothesis generates inputs over the real repository/database path.
2. **Finite-state proofs** (`backend/nova/tests/contracts/test_invariants_formal.py`) —
   exhaustive BFS over every reachable state of a small model, plus Z3 proofs
   for arithmetic. Each model states which code path it mirrors.
3. **Regression tests** — the concrete test that fails if the fix is removed.

A model proof is not a proof of the Python implementation. It proves the
protocol/algorithm the implementation encodes; the paired regression test and
property test connect that model to the real code. Failure to state an
assumption is a bug in this document, not a stronger proof.

## Invariant catalog

| ID  | Invariant                                                                                                                                                                                    | Code                                                                              | Evidence                                                                                                                                                                                                       | Status                                 |
| --- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------- |
| I1  | A draft or future-scheduled post never appears on a public read path (feed, search, archive, RSS, reader bookmarks/history/likes).                                                           | `app/repositories/posts.py`, `search.py`, `reader*` visibility predicates         | `test_exact_two_character_cjk_search_equals_substring`, existing visibility suites                                                                                                                             | Property + tests                       |
| I2  | For a ready sidecar and a two-character pure-CJK term `t`, the candidate set equals `{post : t in title/excerpt/content}`.                                                                   | `app/content/search_index.py:decide_term_route`                                   | `test_exact_two_character_cjk_search_equals_substring`                                                                                                                                                         | Property; exact by bigram construction |
| I3  | A multi-term exact query is the intersection of its single-term exact sets.                                                                                                                  | `app/repositories/search.py`                                                      | `test_exact_multi_term_search_is_the_intersection`                                                                                                                                                             | Property                               |
| I4  | Pagination is a partition: concatenating pages 1..total_pages reproduces the ordered result set once, and a page past the end is empty. Equal timestamps cannot reorder it.                  | `app/repositories/posts.py:get_posts`                                             | `test_pagination_is_a_stable_partition`, `test_pagination_is_stable_when_timestamps_tie` + Z3 `test_pagination_arithmetic_is_total_and_disjoint`                                                               | Property + proof                       |
| I5  | A cache fill that read a pre-invalidation snapshot is never published under the post-invalidation namespace token.                                                                           | `app/infra/shared_cache.py:set_value`                                             | BFS `test_cache_fill_guard_prevents_stale_publication`; counterexample `test_unconditional_cache_fill_reaches_the_stale_publication`; regression `test_a_fill_that_raced_an_invalidation_is_not_published`     | Proof + regression                     |
| I6  | An in-flight L2 version read never overwrites a newer local bump with the older token.                                                                                                       | `app/infra/shared_cache.py:_version`                                              | BFS `test_in_flight_version_read_never_regresses_a_local_bump`; regression `test_an_in_flight_version_read_cannot_regress_a_local_bump`                                                                        | Proof + regression                     |
| I7  | A recovery code is consumed at most once, even when two logins verify the same stored batch concurrently.                                                                                    | `app/auth.py:consume_recovery_code`, admin/reader `login/2fa`                     | BFS `test_recovery_code_compare_and_swap_allows_at_most_one_success`; counterexample without CAS; `test_recovery_code_cas_is_at_most_once`                                                                     | Proof + regression                     |
| I8  | `%`, `_` and `\` in a search term match literally, never as LIKE wildcards.                                                                                                                  | `app/repositories/_base.py:escape_like_pattern` + search ILIKE                    | `test_like_metacharacters_match_literally`                                                                                                                                                                     | Property                               |
| I9  | Full-content feed HTML contains no active content: no `<script>`, no `on*` attributes, no `javascript:`/`data:`/`vbscript:` URL attributes (including entity- and control-split schemes).    | `app/routers/rss.py:_feed_content_html`                                           | `test_feed_html_never_carries_active_content` (alphabet now includes tabs, newlines and numeric/named references)                                                                                              | Property                               |
| I10 | A rate-limit key is the peer address or a canonical IP literal; an untrusted peer's `X-Forwarded-For` never influences it.                                                                   | `app/infra/limiter.py:client_rate_key`                                            | `test_client_rate_key_is_bounded_and_never_trusts_forged_xff`                                                                                                                                                  | Property                               |
| I11 | An empty result set has `total_pages = 0`; a non-empty set has exactly `ceil(total/limit)`.                                                                                                  | `app/routers/posts.py`, search response builders                                  | Z3 `test_pagination_arithmetic_is_total_and_disjoint`; existing API tests                                                                                                                                      | Proof + tests                          |
| I12 | A cache fill for a process-local namespace never survives a local `bump`/clear (the check and the L1 write are synchronous, with no await between them).                                     | `app/infra/shared_cache.py:set_value`                                             | I5 model; `test_a_new_version_misses_the_old_l2_key`                                                                                                                                                           | Proof + regression                     |
| I13 | Heading ids are unique per document even when a generated `-N` suffix equals another heading's literal slug.                                                                                 | `frontend/aura/composables/useToc.ts:uniqueHeadingId`                             | Property `never reuses an id across repeated bases and suffix-shaped headings`; exhaustive BFS `test_heading_ids_are_unique_even_when_a_suffix_is_a_literal_slug`                                              | Property + proof                       |
| I14 | Sanitized `href`/`src`/`action` values never resolve to `javascript:`, `vbscript:` or `data:` after HTML entity decoding and URL control stripping.                                          | `frontend/aura/composables/useMarkdown.ts:sanitizeUrl`/`stripUnsafeUrlAttrs`      | Property `rejects schemes split by controls or hidden in character references`; generated separator mutations                                                                                                  | Property                               |
| I15 | The persisted slug-redirect map is acyclic and one hop: no old slug is also a target, and a reused slug drops its stale redirect.                                                            | `app/repositories/posts.py:record_slug_redirect`                                  | BFS `test_slug_redirect_map_is_acyclic_and_one_hop_after_any_rename_sequence`; DB property `test_slug_redirect_map_stays_acyclic_and_one_hop`; regression `test_reusing_an_old_slug_drops_its_stale_redirect`  | Proof + property + regression          |
| I16 | Device-history import is idempotent, preserves the newest read instant, never moves a read backwards, and skips non-public posts.                                                            | `app/repositories/reading_history.py:import_reader_history`                       | Property `test_history_import_is_idempotent_and_monotonic`; existing HTTP import suite                                                                                                                         | Property + regression                  |
| I17 | A short/stopword-only ASCII query matches the same literal substring set on PostgreSQL and SQLite instead of an empty tsquery.                                                               | `app/repositories/search.py:search_posts`                                         | Regression `test_stopword_only_ascii_query_uses_substring_on_both_dialects` (PostgreSQL parity job)                                                                                                            | Regression (dialect parity)            |
| I18 | A backup restore whose post or comment array exceeds the cap is rejected with 422 before any write.                                                                                          | `app/routers/backup.py:restore_backup`                                            | Regression `test_restore_rejects_too_many_posts`, `test_restore_rejects_unbounded_comment_arrays`                                                                                                              | Regression                             |
| I19 | A CSV cell beginning with `=`, `+`, `-`, `@`, tab or CR is prefixed with a quote and survives a CSV round-trip.                                                                              | `app/routers/export.py:_csv_safe`                                                 | Property `test_csv_formula_prefixes_are_neutralized`                                                                                                                                                           | Property                               |
| I20 | Every generated RSS/Atom feed is well-formed XML for any title/content/slug, including C0 controls, lone surrogates and U+FFFE/U+FFFF.                                                       | `app/routers/rss.py:_xml_text`/`escape`/`_cdata`                                  | Property `test_generated_feeds_are_well_formed_xml`                                                                                                                                                            | Property                               |
| I21 | A password-reset link is redeemable at most once, even when two confirmations read the same `token_version` before either writes.                                                            | `app/auth.py:consume_password_reset`, `services/reader.py:confirm_password_reset` | BFS `test_password_reset_cas_allows_at_most_one_success`; property `test_password_reset_cas_admits_at_most_one_winner`; regression `test_reset_compare_and_swap_allows_one_winner`; counterexample without CAS | Proof + property + regression          |
| I22 | A comment's approval fan-out runs at most once, even when an admin approve and a verified-reader auto-approve race, and never for a comment that is not approved at claim time.              | `app/repositories/comments.py:claim_comment_notification`                         | Property `test_comment_notification_claim_admits_at_most_one_fanout` (pending → no claim, approved → one); regression `test_reapproving_an_approved_comment_does_not_re_fan_out`; same CAS protocol as I21     | Property + regression                  |
| I23 | A duplicate comment flag lost to the unique-pair race reports `is_new=False` and leaves the distinct-source count unchanged; repeated flags from one source are no-ops.                      | `app/repositories/comments.py:flag_comment`                                       | Property `test_comment_flag_idempotency_is_per_source`; regression `test_concurrent_duplicate_reports_not_new`; dedupe suite `test_distinct_sources_count_separately`                                          | Property + regression                  |
| I24 | A scoped-feed proxy path is accepted only as exactly two safe segments `<kind>/<name>` with kind in `{category, series, authors}`; traversal cannot escape the prefix.                       | `server/utils/scopedFeedPath.ts:isScopedFeedPath`                                 | Property `never accepts a scoped-feed path that can escape its two segments`; `tests/server/scoped-feed-path.spec.ts`                                                                                          | Property + tests                       |
| I25 | `withQuery` omits `undefined`/`null`/empty values, keeps `0`/`false`, and round-trips every kept value through `URLSearchParams`.                                                            | `api/transport.ts:withQuery`                                                      | Property `drops empty query values and round-trips the rest`                                                                                                                                                   | Property                               |
| I26 | `parseApiDate` interprets a zone-less timestamp as UTC, preserves explicit offsets, and returns `null` for invalid input.                                                                    | `composables/apiDate.ts:parseApiDate`                                             | Property `parses every naive timestamp as UTC and keeps explicit zones`                                                                                                                                        | Property                               |
| I27 | `commentAuthorName` never falls back to a verified reader's nickname when no `display_name` is set; anonymous comments keep their nickname.                                                  | `utils/commentAuthorName.ts`                                                      | Property `never falls back to a verified reader's nickname when they have no display name`                                                                                                                     | Property                               |
| I28 | `readingMinutes` is a positive integer and counts each CJK character as a word, matching the backend estimate.                                                                               | `composables/useReadingTime.ts`                                                   | Property `keeps reading time whole and positive, including dense CJK`                                                                                                                                          | Property                               |
| I29 | A comment like counter counts distinct sources: repeated likes from one source are no-ops and never inflate the ranking.                                                                     | `app/repositories/comments.py:like_comment`                                       | Property `test_comment_like_idempotency_is_per_source`                                                                                                                                                         | Property                               |
| I30 | A repeated reader post-like is a no-op and the public counter moves exactly once, in the same transaction as the durable like row.                                                           | `app/repositories/bookmarks.py:add_reader_post_like`                              | Property `test_reader_post_like_idempotency_bumps_the_counter_once`                                                                                                                                            | Property                               |
| I31 | A reply attaches only to an approved parent on the same post, so a public reply can never be orphaned under a pending/rejected parent or a different thread.                                 | `app/repositories/comments.py:create_comment`                                     | Property `test_reply_requires_an_approved_parent_on_the_same_post`; existing reply-contract tests                                                                                                              | Property + regression                  |
| I32 | Reply threads are acyclic: a reply may attach only to an existing parent, and increasing node ids mean every edge points to an older comment.                                                | `app/repositories/comments.py:create_comment`                                     | Exhaustive BFS `test_reply_threads_cannot_cycle_when_a_parent_must_already_exist`; counterexample `test_self_parent_model_reaches_a_cycle`                                                                     | Proof                                  |
| I33 | A comment HTML cache hit is byte-identical to a fresh render and never bypasses sanitization; the key includes the sanitizer generation.                                                     | `frontend/aura/composables/useMarkdown.ts:commentMarkdownToHtml`                  | Regression `serves the same sanitized HTML on a cache hit`; benchmark `pnpm bench:comment`                                                                                                                     | Regression                             |
| I34 | Every inline `<script>` receives the request nonce; real `src`/`nonce` attributes and self-closing tags are left alone, and `data-src`/`data-nonce` never suppress the nonce.                | `frontend/aura/server/utils/csp.ts:addNonceToInlineScripts`                       | Regression `does not mistake data-src/data-nonce for the real attributes`; existing nonce suite                                                                                                                | Regression                             |
| I35 | A production CSP never contains `'unsafe-eval'` or script-source `'unsafe-inline'`, and always pins `object-src 'none'`, `base-uri 'self'` and `frame-ancestors 'none'`.                     | `frontend/aura/server/utils/csp.ts:buildCspPolicy`                                | Regression `never leaves a production policy with unsafe script sources`; existing CSP suite                                                                                                                   | Property + regression                  |
| I36 | Every route-local locale namespace is reachable from a path mapping, matching happens on segment boundaries, and the public first screen does not include those bundles.                     | `frontend/aura/composables/routeLocaleBundles.ts`                                 | Property `maps every lazy namespace…`/`matches paths only on segment boundaries`; `pnpm measure:first-screen`                                                                                                  | Property + build                       |
| I37 | Cover art is CSS-only: no data-URI image or `<img>` request, the title is a Vue-escaped text node, and the art is decorative (`aria-hidden`).                                                | `frontend/aura/components/CoverArt.vue`                                           | PostCard/useCoverImage tests; visual check; zero data-URI images in the rendered home                                                                                                                          | Property + regression                  |
| I38 | The server-rendered home feed hydrates only when visible and remains functional after pagination changes the URL.                                                                            | `frontend/aura/app/pages/index.vue`                                               | E2E `home-hydration.spec.ts`                                                                                                                                                                                   | E2E                                    |
| I39 | The public SSR HTML contains no route-chunk prefetch hints; navigation still fetches the target chunk on click, and the home feed pagination remains functional.                             | `frontend/aura/server/plugins/no-prefetch-hints.ts`                               | E2E `home-hydration.spec.ts`                                                                                                                                                                                   | E2E                                    |
| I40 | Route prefetch is opt-in per link: header links prefetch their target chunk on hover/focus, while all other NuxtLinks do not prefetch on visibility; clicking a header link still navigates. | `frontend/aura/app/layouts/default.vue`/`ReaderMenu.vue`                          | Playwright hover/navigation check                                                                                                                                                                              | E2E                                    |
| I41 | Web Vitals route labels are a fixed seven-value vocabulary (no URL/query/identity); CLS uses the 1 s session window, INP counts only interaction entries, and LCP prefers render/load time.  | `frontend/aura/utils/webVitals.ts`                                                | Unit tests `web-vital route buckets`/`CLS session`; backend route-label contract                                                                                                                               | Property + regression                  |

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
- **Duplicate heading id (I13).** The dedupe counter tracked only base slugs.
  Headings `x`, `x`, `x-1` produced `x`, `x-1`, then a literal `x-1` heading
  reused the generated id. Fixed by checking every assigned id before emitting
  a suffix; the exhaustive model keeps the pre-fix sequence as a counterexample.
- **Sanitizer scheme bypass (I14).** The always-on regex fallback matched
  `javascript:` only literally. `java&#9;script:`, `java\tscript:` and
  `&#106;avascript:` were returned unchanged; an HTML parser decodes the entity
  and URL parsing drops the tab, yielding an executable `javascript:` URL in
  SSR markup. Fixed by decoding scheme-relevant character references and
  stripping URL-ignored controls before the whitelist test.
- **Reused slug left a redirect chain (I15).** After `a -> b`, renaming another
  entity to `a` left `a -> b` in place (only edges targeting the renamed slug
  were retargeted). `c -> a -> b` was reachable through the redirect map. Fixed
  by deleting the redirect whose old slug is live again before the upsert; the
  BFS found the state `{a->b, b->a}` in the unguarded model.
- **One control character broke every feed (I20).** A post/comment containing
  `\x01` (or another XML-1.0-forbidden C0 control) was copied verbatim into
  CDATA/escaped text, so `ElementTree.fromstring` rejected the entire RSS/Atom
  document. Fixed by translating XML-invalid characters to U+FFFD before both
  escaping and CDATA wrapping; the property parses RSS, comment RSS and comment
  Atom.
- **Password-reset link replay race (I21).** Two confirmations could both read
  `token_version = 0` before either committed; both then wrote a new password
  and bumped the epoch, so both returned 200 and the last password won. Fixed
  with a conditional UPDATE on the stored epoch; exactly one confirmation can
  match and bump it.
- **Duplicate comment fan-out race (I22).** An admin approval and a concurrent
  verified-reader auto-approval could both load the comment with
  `notified_at = NULL`, both stamp it, and both send the reply/thread/mention/
  follower/guest emails. Fixed with a conditional claim on `notified_at`;
  the loser returns before any channel work. The claim also requires
  `is_approved = TRUE`, so a concurrent reject can win instead of notifying a
  now-hidden comment.
- **Concurrent flag reported as new (I23).** The unique `(comment, ip_key)`
  race caught `IntegrityError` but still returned `existing is None` from the
  pre-insert read, so the loser answered `is_new=True` (201). The handler now
  records that the insert lost and answers `is_new=False`.
- **Inline script skipped the nonce (I34).** The old negative lookahead saw
  `src=` inside `data-src=`, so an inline `<script data-src="…">` never received
  the request nonce and was blocked by CSP. Attribute detection is now per
  script tag and whitespace-bound, so only a real `src`/`nonce` suppresses it.

## Bug-to-property map (representative)

The repository has hundreds of `fix:` commits. The properties above cover the
*classes* those fixes belong to; a single property intentionally subsumes many
one-off examples. Representative mappings:

| Past defect                                           | Commit                              | Property/invariant                                         |
| ----------------------------------------------------- | ----------------------------------- | ---------------------------------------------------------- |
| LIKE `%`/`_` acted as wildcards                       | `issue #20` / escape helper         | I8                                                         |
| Draft/scheduled posts leaked on reader surfaces       | `77d47728`, reader visibility fixes | I1                                                         |
| Non-deterministic pagination on equal timestamps      | feed ordering `id desc` tiebreak    | I4, I11                                                    |
| Stale L2 cache after a write                          | `03077ca4`, `90bf1ddf`              | I5, I6, I12                                                |
| Recovery-code replay                                  | `b939e8bb`, `d9f3357b`              | I7                                                         |
| Feed/comment HTML XSS via fallback paths              | snippet/feed sanitizer fixes        | I9                                                         |
| Forged `X-Forwarded-For` rotated rate-limit buckets   | `3578a8f2`                          | I10                                                        |
| Two-character CJK search fell back to a 4 s scan      | `848b2969`, `e94fddbb`              | I2, I3                                                     |
| Reused slug created a redirect chain                  | formal BFS counterexample           | I15                                                        |
| Query sanitizer accepted entity-encoded schemes       | audit + generated properties        | I14                                                        |
| RSS/Atom broke on an XML-invalid control character    | feed XML property                   | I20                                                        |
| Concurrent password-reset confirmations both won      | formal CAS model + regression       | I21                                                        |
| Concurrent comment approvals duplicated fan-out       | notification claim property         | I22                                                        |
| Concurrent duplicate comment flag answered 201        | unique-race regression              | I23                                                        |
| Reader like row committed without its counter         | `ba86dd49`                          | I30                                                        |
| Reply attached under a pending/foreign parent         | reply validation fixes              | I31                                                        |
| Inline script skipped nonce on a `data-src` attribute | CSP nonce fix                       | I34                                                        |
| API-proxy path traversal                              | `a0da63ad`                          | I24                                                        |
| Verified reader email leaked as comment nickname      | comment identity fixes              | I27                                                        |
| Zone-less API timestamp shifted by local timezone     | `parseApiDate` fixes                | I26                                                        |
| CJK reading time collapsed to one minute              | CJK reading-time fix                | I28                                                        |
| CSV formula injection                                 | `_csv_safe`                         | I19 (`test_csv_formula_prefixes_are_neutralized`)          |
| Slug-change soft-404/redirect ordering                | `07653c00`                          | I15                                                        |
| Duplicate heading ids                                 | `aa058812`, `32be4209`              | I13                                                        |
| Entity/control-split `javascript:` URL                | `1987e05c` sanitizer fixes          | I14                                                        |
| Import-history replay duplicated rows                 | idempotent import retry             | I16                                                        |
| Unbounded backup arrays                               | `7cf1824b`                          | regression `test_restore_rejects_unbounded_comment_arrays` |

CI, dependency, Docker and migration fixes are enforced by their own gates
(`just ci`, Dependabot/Renovate, image scans); they are not behavioral
properties and are not claimed here.

## How to run

```bash
cd backend/nova
uv run pytest -o addopts="" tests/contracts/test_properties.py tests/contracts/test_invariants_formal.py

cd frontend/aura
pnpm test -- tests/properties.spec.ts
```

The backend property tests use a small Hypothesis example budget per property
(shrinks failures); the formal tests have no sampling. The frontend properties
use a fixed-seed PRNG with per-property iteration budgets defined in the test
module so a failure is reproducible. Both suites are part of the normal
coverage runs, so the 80% gates and CI execute them.

## Known relaxed invariants (accepted counterexamples)

Not every invariant is strict. These are deliberately weaker contracts; a
model checker should be expected to produce the counterexample, and the product
decision is to accept it:

- **Rate limiting across a storage outage.** The shared Valkey window and the
  in-process fallback are separate counters. A client can spend the shared
  budget, lose Valkey, and spend the fallback budget in the same wall-clock
  minute (bounded by `amount` per worker). The availability contract is "never
  unthrottled", not "exactly `amount` across failover". See
  `app/infra/rate_limit.py` and `docs/security.md`.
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
