# PostgreSQL performance baseline

> **Historical snapshot (2026-12-06 – 2026-12-12).** This document records
> point-in-time benchmarks and experiments, not current operating guidance or
> an SLO. Current CJK search behavior lives in
> [search-router-integration.md](./search-router-integration.md); the full
> guide map is [docs/README.md](./README.md).

A local baseline for the hot read paths, measured against the scratch
`xblog_perf` database seeded with representative volume. This is a **point of
comparison**, not an SLO: the numbers are single-host, single-process minima of
five runs, and the seed is synthetic.

## Reproduce

```bash
# The perf scripts require an explicit scratch database whose name ends _perf.
PERF_DATABASE_URL='postgresql://user:password@host:5432/xblog_perf' just perf-seed
PERF_DATABASE_URL='postgresql://user:password@host:5432/xblog_perf' just bench
```

`perf-seed` rebuilds the schema through the real Alembic migration chain
(including the posts tsvector GIN index) before inserting data. It refuses a
database whose name does not end in `_perf` because it drops and recreates the
schema.

## Dataset

| Table            |    Rows |
| ---------------- | ------: |
| posts            |   5,000 |
| post_tags        |  12,604 |
| post revisions   |   3,200 |
| comments         |  14,988 |
| comment_likes    |  44,677 |
| post_likes       | 376,096 |
| post_views_daily |  75,249 |
| reading_history  |   8,155 |
| reader_accounts  |     400 |

Seed time on the dev PostgreSQL 19 host: ~19 s.

## Results (2026-12-06, PostgreSQL 19)

| Path                                | Best of 5 |
| ----------------------------------- | --------: |
| Home feed, 10 posts                 |  14.64 ms |
| Category feed, 10 posts             |   9.19 ms |
| Tag feed, 10 posts                  |  17.11 ms |
| Author feed, 10 posts               |   9.14 ms |
| Deep page (`skip=3000`)             |  21.91 ms |
| Year/month archive feed             |  12.99 ms |
| `get_archive()` year/month buckets  |   4.04 ms |
| Post detail by slug                 |   1.40 ms |
| Search, ASCII `python`              |   2.23 ms |
| Search, CJK `评论`                  | 380.63 ms |
| Comments, post 2500, oldest page 50 |   1.05 ms |

## Findings

- The list count + page queries are dominated by the public-post `Seq Scan`
  plus a small sort on this single-host dataset; 9–22 ms is a comfortable
  baseline at 5k posts.
- Post detail, archive grouping, and comment pages are already sub-5 ms with
  the current indexes.
- **Single-character CJK queries are rejected at the API boundary**: they have
  no bigram/trigram accelerator, still scan ~46k posts (~5.3 s on the 50k
  benchmark), and return an unusably broad result set. `/api/search`,
  `/api/search/all`, and `/api/search/comments` return 422 for one CJK
  character; the search page shows a minimum-length hint without firing the
  request. Exact two-character multi-term intersections are now ~181 ms on
  the 50k corpus; 3+ character/non-exact terms remain a known cost.
- **CJK search is the outlier**: 380 ms versus 2 ms for ASCII. The ASCII path
  uses the tsvector GIN index; the CJK path deliberately falls back to an
  unindexed `ILIKE '%term%'` scan to preserve substring semantics. The bigram
  sidecar and `pg_trgm` migration now cover selective 2-character and
  mixed/long terms respectively. A ready sidecar also makes every
  2-character pure-CJK term exact, so common words such as `评论` no longer
  run the unindexed ILIKE scan. The effective-publish expression index
  (`ix_posts_effective_publish`, migration `e6f7a8b9c0d1`) serves the ordered
  page.
- The benchmark is a guardrail, not a load test. Re-run it after changing the
  public-post filters, search SQL, eager-loading, or the relevant indexes.
- The 50k-post CJK experiments (pg_trgm vs a bigram sidecar, then
  selectivity-aware routing) live in
  [`cjk-search-prototype.md`](./cjk-search-prototype.md) and
  [`cjk-selectivity-router.md`](./cjk-selectivity-router.md); the real-query
  sampler and its data-availability findings live in
  [`search-selectivity-sampling.md`](./search-selectivity-sampling.md). The
  conservative app integration and backfill steps live in
  [`search-router-integration.md`](./search-router-integration.md); the
  integrated 50k benchmark and threshold decision live in
  [`search-router-benchmark.md`](./search-router-benchmark.md).

## Search cache and mixed-term indexes (2026-12-09)

- On the 50k scratch corpus, the former cold `/api/search?q=评论` full scan
  took 4,099 ms; the second identical request hit the 60-second response cache
  in 26 ms. The exact two-character sidecar route now returns the same result
  set in about **148 ms** paired with the effective-publish index (page plan
  0.416 ms, exact count ~32 ms); the cache still covers repeated requests.
- `pg_trgm` GIN indexes on `title`/`excerpt`/`content` took the mixed-term
  `索引-2714` query from ~5.9 s to ~3.3 ms (SQL plans: 0.24 ms count, 0.33 ms
  page with one matching row). Two-character CJK terms use the exact bigram
  route; trigram indexes remain complementary for mixed/long terms. On the same corpus, a 3 KB
  `INSERT` with all three indexes took 3.2 ms and an `UPDATE` took 0.9 ms.
- Same-process concurrent fills for one search cache key are serialized by
  single-flight plus a Valkey lease; a stale entry is served for up to five
  minutes and refreshed by one background task. The second of two identical
  broad requests measured 26 ms.
- The tag-first lookup index on `post_tags(tag_id, post_id)` reduced the 50k
  tag feed from ~157 ms to ~143 ms in the same benchmark; the remaining cost is
  the post/count path, not the tag join.
- A partial PostgreSQL index on `posts (publish_at, id) WHERE published IS TRUE
  AND new_post_notified_at IS NULL` serves both the due-fanout gauge and the
  worker claim query. With 100 synthetic due rows added to the 50k corpus,
  `EXPLAIN` chose an index-only scan: count 0.035 ms, claim page 0.039 ms.
- Prose-only posts no longer import highlight.js: the grammar chunk is loaded
  only when a fenced code block approaches the viewport. `codeHighlightLanguages`
  registers the 15 languages used by the seed/docs instead of the full common
  set; unknown languages still fall back to escaped text.
- The e2e budget now includes `/posts/prose-only-demo`, a seed post with no
  code, math or Mermaid, so a regression that eagerly imports a renderer fails
  the route budget rather than hiding behind the welcome post's code.
- Markdown images with explicit `?w=`/`?h=` query dimensions (and raw HTML
  `width`/`height`) now emit intrinsic attributes, reserving layout space where
  dimensions are known. New uploads return dimensions and the editor appends
  them to the markdown URL; older uploaded images whose content has no
  dimensions remain the accepted lazy-load CLS case.
- Keyset pagination is deliberately not wired yet: at 50k posts the measured
  `skip=3000` page is ~95 ms, and the existing page-number API is the contract
  the feed/search UI and deep links rely on. Revisit when a 100k+ profile or a
  page-number-free infinite list makes the API change worthwhile.
- KaTeX's stylesheet is imported by `MarkdownContent` instead of the global
  Nuxt CSS array: the home/search entry CSS dropped from 160,936 to 130,948
  bytes, and post/print pages load the 46,881-byte KaTeX chunk only where math
  can exist.
- Caddy marks `/_nuxt/*` immutable (`public, max-age=31536000, immutable`):
  filenames are content hashes, so repeat visits stop revalidating every asset.

## Client bundle (2026-12-08)

`nuxt analyze --json` shows that the largest emitted modules are the lazy
Mermaid/ELK/Cytoscape chunks, not the entry bundle:

- `elkjs` (~2.6 MB raw) and `@mermaid-js/parser` (~1.1 MB) are part of the
  Mermaid rendering path and load only when a diagram is actually rendered.
- KaTeX 0.18 (pulled by Mermaid) was deduplicated onto the app's KaTeX 0.19,
  removing a second ~460 KB copy from the emitted graph.
- Initial route JS (decoded, measured by `e2e/bundle-budget.spec.ts`):
  home ~0.77 MB, search ~0.68 MB, post detail ~1.19 MB, prose post ≤1.0 MB.
  Post detail includes the math renderer; Mermaid chunks load lazily near the
  viewport.

`pnpm test:e2e:budget` guards these route-level numbers. Use
`pnpm exec nuxt analyze --no-serve --json` when investigating a regression; do
not simply raise the Vite 500 KB warning threshold.

## Deferred by design (2026-12-10)

- CJK router thresholds stay provisional until a real query sample exists; see
  [`search-selectivity-sampling.md`](./search-selectivity-sampling.md). Do not
  tune the 40,000 candidate limit against synthetic traffic.
- Keyset pagination waits for a 100k+ profile or a page-number-free API; the
  current deep-page cost and the page-number contract are documented above.
- Initial-route JavaScript stays behind the Playwright budgets; the large
  Mermaid/KaTeX chunks are intentionally lazy, so the Vite 500 KB chunk warning
  is not a reason to raise the limit or eager-load them.

## Exact CJK search: 100x (2026-12-12)

On the 50k scratch corpus, the common two-character term `评论` now completes
in **38.34 ms** with the exact sidecar route versus **4,147.89 ms** with the
router disabled — **108.2x** end to end, best of three, same session. The
synthetic buckets improve by 129x–1117x (the 100-row bucket is 4.75 ms).

What changed:

- the route's exact count is the search total for a single exact term with no
  narrowing filter, so the repository no longer repeats the count (the second
  `COUNT` was 25–70 ms);
- the exact count uses a hash join on `post_search_bigrams` instead of
  `posts.id = ANY(ARRAY(subquery))` (24 ms vs 71 ms for `评论`);
- the page uses `EXISTS` and, for a common single exact term, a
  statement-scoped planner setting that walks `ix_posts_effective_publish` and
  stops at `LIMIT` (3–4 ms vs 101 ms).

Multi-term exact search (`评论 缓存`) dropped from 134,135 ms (two `ANY`
predicates scanned the cross product) to 60.66 ms, a 66.6x improvement.

Scope: this is the slowest documented hot path, not an all-endpoint claim.
ASCII search, post detail and feed queries were already single-digit
milliseconds and are unchanged. The benchmark's best-of-three reports warm
steady state; a cold first request is ~170 ms (compilation/planning).

## Reproduction (2026-12-12, PostgreSQL 16.14)

The 100x claim was re-measured on a freshly seeded 50k corpus on this host:
PostgreSQL 16.14, synthetic dataset from `scripts/seed_perf_db.py`
(`PERF_POSTS=50000`, 45,928 publicly visible posts), sidecar fully backfilled
(`scripts/backfill_search_bigrams.py`), `scripts/bench_search_router.py`
best-of-three in one session, `limit=10`.

| Case       |  Router off |    Router on | Speedup |   Rows |
| ---------- | ----------: | -----------: | ------: | -----: |
| bucket 100 | 5,423.63 ms |  **4.97 ms** | 1091.1x |     94 |
| bucket 1k  | 5,878.49 ms |  **9.64 ms** |  610.1x |    926 |
| bucket 5k  | 5,883.37 ms | **33.12 ms** |  177.7x |  4,606 |
| bucket 10k | 5,878.81 ms | **36.26 ms** |  162.1x |  9,192 |
| bucket 20k | 6,020.69 ms | **38.69 ms** |  155.6x | 18,396 |
| bucket 40k | 6,006.42 ms | **45.23 ms** |  132.8x | 36,733 |
| common     | 4,296.39 ms | **37.48 ms** |  114.6x | 45,928 |
| multi-term | 4,164.71 ms | **61.51 ms** |   67.7x | 41,362 |
| one-char   | 5,164.41 ms |  5,141.54 ms |    1.0x | 45,928 |
| mixed      |     1.47 ms |      1.54 ms |    1.0x |      0 |
| ascii      |     2.60 ms |      2.68 ms |    1.0x |      0 |

The common-term result is **114.6x** end to end on PostgreSQL 16.14; the
synthetic buckets range from 132.8x to 1091.1x. The one-character and mixed
terms are unchanged (the former is rejected at the API boundary, the latter
uses `pg_trgm`), and ASCII stays single-digit milliseconds. This reproduces
the >100x claim across the supported PostgreSQL major version.

## Frontend: comment body render cache (2026-12-12)

Comment rows call `commentMarkdownToHtml` from the template, so a list re-render
(opening the lightbox, toggling a reply form, ...) re-runs marked + the
sanitizer for every visible comment. The renderer now keeps a bounded
256-entry LRU keyed by the sanitizer generation and the body.

Reproduce with **`pnpm bench:comment`** (Vitest + happy-dom, 2,000 bodies,
same host); the range is from repeated runs, the latest measured 129.6x.

| Path                    |       Time |
| ----------------------- | ---------: |
| 2,000 cold renders      |  195.03 ms |
| 2,000 cache-hit renders |    1.43 ms |
| Speedup                 | **136.0x** |

Scope: repeated renders of the same body; the first render is unchanged and
the cache is bounded. A cache hit returns byte-identical sanitized HTML (see
`serves the same sanitized HTML on a cache hit`), and the key includes the
DOMPurify/regex-fallback generation so fallback output is never reused after
the client sanitizer loads.

## First-screen JS: route-local locale bundles (2026-12-12)

Admin/account/page-specific translation JSON was part of the eager i18n table,
so every public page paid for strings only `/admin`, `/account`, `/search`,
`/bookmarks`, `/notifications`, `/history`, `/liked`, `/highlights`, `/follows`
or `/comments` render. Those namespaces are now loaded by a global route
middleware before the page that needs them.

Measured with **`pnpm build && pnpm measure:first-screen`**; the baseline column
is the same build with the locale split stashed (identical command, same host):

| Home first-screen JS | Baseline | Current |            Delta |
| -------------------- | -------: | ------: | ---------------: |
| modulepreload files  |       29 |      29 |                0 |
| raw bytes            |  505,784 | 434,680 | -71,104 (-14.1%) |
| gzip bytes           |  168,461 | 148,337 | -20,124 (-11.9%) |
| entry chunk (raw)    |  364,344 | 293,206 | -71,138 (-19.5%) |

Scope: the `/` SSR first screen; lazy namespaces still load (and were SSR-
verified) on their own routes. The admin login page renders its Chinese
strings through the middleware, and `tests/properties.spec.ts` proves every
route-local namespace is reachable from the path map with segment-boundary
matching.

## Lighthouse: home first screen (2026-12-12)

Mobile Lighthouse 13.8, production Nuxt build + FastAPI on localhost, default
throttling. Baseline is the same app before the CSS-cover/print-CSS changes;
final is after them. Command:

```bash
CHROME_PATH=/root/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome \
npx lighthouse http://127.0.0.1:3999/ --output=json --output-path=/tmp/lh.json \
  --only-categories=performance,accessibility,best-practices,seo --quiet \
  --chrome-flags='--headless=new --no-sandbox --disable-gpu'
```

| Metric          |  Baseline |     Final |
| --------------- | --------: | --------: |
| Performance     |        94 |        94 |
| Accessibility   |       100 |       100 |
| Best practices  |        96 |        96 |
| SEO             |        92 |       100 |
| FCP             |     2.1 s |     2.1 s |
| LCP             |     2.1 s |     2.1 s |
| CLS             |         0 |         0 |
| TBT             |    200 ms |    190 ms |
| Speed Index     |     2.1 s |     2.1 s |
| TTI             |     5.7 s |     5.7 s |
| Total transfer  |   726 KiB |   717 KiB |
| Home HTML       | 152,874 B | 146,578 B |
| Data-URI images |        10 |         0 |
| Entry CSS (raw) | 131,372 B | 130,386 B |

What changed:

- Algorithmic covers are CSS gradients with a text node instead of a
  800×450 SVG data URI per card; the `<img>` and its decode work are gone.
- Print rules moved to `public/print.css` with `media="print"` (494 B, 333 B
  gzip), and the highlight.js theme moved to the route-local
  `MarkdownContent` CSS chunk. Entry CSS is 986 B smaller.
- Avatar `<img>` tags are `loading="lazy"`, `decoding="async"` with a 40×40
  intrinsic box.

Rejected experiment: `features.inlineStyles: true` inlined the 130 KB entry
CSS into every HTML document; Lighthouse dropped to 92 with TBT 260 ms, so it
was reverted. Remaining headroom is the 157 KiB of unused JS reported by
Lighthouse (framework/entry code), not CSS or images.

## Lazy hydration: home post feed (2026-12-12)

The latest-posts feed is rendered on the server for SEO and wrapped in
`LazyHydration` (`when-visible`) with one slot root. Vue 3.5 defers the
subtree's hydration until it enters the viewport, while the pagination and
cards remain real HTML. The pagination e2e test scrolls to the feed, clicks
page 2, and observes `?page=2` with 10 articles.

Lighthouse (mobile, healthy FastAPI + production Nuxt, same command as above;
two runs):

| Metric         |  Before |         After |
| -------------- | ------: | ------------: |
| Performance    |      94 |            97 |
| TBT            |  190 ms |  **40–70 ms** |
| TTI            |   5.7 s | **5.4–5.5 s** |
| FCP / LCP      |   2.1 s |         2.1 s |
| CLS            |       0 |             0 |
| Accessibility  |     100 |           100 |
| SEO            |     100 |           100 |
| Total transfer | 717 KiB |       719 KiB |

An interaction-only variant was also measured: pagination still worked, but
TBT rose to 90 ms and TTI to 5.7 s, so visibility is the retained strategy.
The remaining ~112 ms long task at ~5.45 s is the feed's deferred hydration;
the rest of TTI is route/prefetch network work, not unused CSS.

## Compression + header-only intent prefetch (final, 2026-12-12)

`nitro.compressPublicAssets` now emits gzip/brotli siblings for static JS/CSS,
and a server `render:html` hook removes Nuxt's deferred prefetch template.
Global `NuxtLink` visibility prefetch is off; only header links opt back in
with `prefetch-on="interaction"`. The initial page loads 29 scripts instead of
49; hovering `About` fetches exactly its route chunk before the click.

Final Lighthouse run against the Node server (healthy FastAPI, production
build, mobile defaults):

| Metric          | Baseline | After lazy feed |       Final |
| --------------- | -------: | --------------: | ----------: |
| Performance     |       94 |              97 |     **100** |
| TBT             |   190 ms |        40–70 ms |   **60 ms** |
| TTI             |    5.7 s |       5.4–5.5 s |   **3.3 s** |
| FCP / LCP       |    2.1 s |           2.1 s |   **1.5 s** |
| CLS             |        0 |               0 |       **0** |
| Accessibility   |      100 |             100 |     **100** |
| SEO             |      100 |             100 |     **100** |
| Total transfer  |  717 KiB |         719 KiB | **305 KiB** |
| Prefetch links  |       44 |              44 |       **0** |
| Initial scripts |       49 |              49 |      **29** |

The remaining 111–120 ms long task is entry-script evaluation at ~2.9 s, not
the feed hydrate; splitting Vue/Nuxt with `manualChunks` moved it to a 149 ms
task and TBT 90 ms, so that experiment was reverted. The feed hydrate itself
is already below the long-task threshold after the lazy-hydration change.

## SSR-only home upper bound (experiment, not shipped)

A temporary `render:html` hook stripped every `<script>`/modulepreload from
`/?ssr=1` while keeping the server-rendered body and head metadata. Lighthouse
(mobile, production build, healthy backend):

| Metric                                             |                  SSR-only |
| -------------------------------------------------- | ------------------------: |
| Performance / Accessibility / Best practices / SEO | **100 / 100 / 100 / 100** |
| FCP / LCP                                          |         **1.4 s / 1.4 s** |
| TBT                                                |                  **0 ms** |
| TTI                                                |                 **1.4 s** |
| Total transfer                                     |               **148 KiB** |
| Scripts / prefetch links                           |                 **0 / 0** |

This is the theoretical ceiling, but it is **not shippable as-is**: pagination,
bookmark/like buttons, search suggestions, the reader menu and theme/language
switches depend on Vue. Keeping them requires native forms/links/progressive
enhancement (full-page navigation, different auth flows) or Islands for static
subtrees while retaining the header runtime. The shipped build stays on the
lazy-hydration + compression + no-prefetch path (performance 99, TBT 60–70 ms,
TTI 3.0–3.4 s).

## Islands experiment: hero block (not shipped)

`HomeHero.server.vue` rendered through `<NuxtIsland>` (header/feed still
client-owned) measured:

| Metric                                             |                Value |
| -------------------------------------------------- | -------------------: |
| Performance / Accessibility / Best practices / SEO | 100 / 100 / 96 / 100 |
| TBT                                                |                60 ms |
| TTI                                                |                3.4 s |
| Total transfer                                     |              310 KiB |
| Entry long task                                    |     109 ms at ~3.3 s |

Compared with the shipped path (99, 60–70 ms, 3.0–3.4 s, 305 KiB), the island
did not reduce the entry long task: it removes child hydration only, while the
Vue/Nuxt bootstrap remains in the entry script. The added island runtime and
request bookkeeping even nudged TTI/transfer slightly. The experiment was
reverted; islands are a reasonable direction only for a wholesale
server-first page architecture, not as a bolt-on for the home hero.

## Field RUM: route-bucketed Core Web Vitals

The existing privacy-safe `POST /api/vitals` beacon is now route-bucketed:
the client maps a pathname to `home`, `post`, `search`, `admin`, `reader`,
`content` or `other`, never sending the full URL or query string. Prometheus
series therefore expose `rating` and `route` labels:

```promql
histogram_quantile(
  0.75,
  sum by (le, route) (
    rate(xblog_web_vital_lcp_milliseconds_bucket[1h])
  )
)
```

Measurement fixes in the same pass:

- CLS uses the standard 1 s session window / 5 s gap instead of summing every
  layout shift for the page lifetime.
- INP only counts `PerformanceEventTiming` entries with an `interactionId`.
- LCP prefers `renderTime`/`loadTime` over the element's `startTime`.

Sampling is intentionally not enabled yet; with low traffic, collecting all
beacons is more useful than guessing a 10–20% rate. The endpoint and fixed
route vocabulary are ready for a sample-rate env var once volume justifies it.
