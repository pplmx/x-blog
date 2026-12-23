# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

[English](./CHANGELOG.md) · [中文](./CHANGELOG.zh-CN.md)

## [Unreleased]

### Added

- **Reader experience** — `/start` onboarding page, follow-feed language filtering
  and "since last visit" cursor, public reading lists and shareable highlights,
  comment quote replies with "my discussions", reading comfort/theme preferences,
  bilingual side-by-side reading with glossary terms and footnote previews,
  reference links, copy-as-Markdown and citation cards, reader feedback and
  content-decay reports, private annual/monthly reading reviews with opt-in
  monthly recap email, public newsletter archive, notification filters/clear-read,
  author archive language filters, saved-search feeds with OPML export and
  new-post alerts, and scoped category/series/author/per-post-comment feeds.
- **Content & authoring** — series Markdown/EPUB export, bilingual transparency
  (`ai_assisted` and missing translation languages), default-off public post
  update summaries, page revision history and Markdown import/export, default-off
  AI summary/review suggestions, and default-off WebSub real-time publishing.
- **Accessibility & offline** — expanded axe and mobile-viewport e2e coverage,
  service-worker update banner with explicit refresh, offline post library
  management/search, and offline editor draft recovery.
- **Operations & security** — signed publication manifests and a local
  append-only publication ledger (default-off), monthly reading-recap worker
  task, edge-to-backend `X-Request-ID` correlation, and release image provenance
  plus SPDX SBOM attestations.

### Changed

- Admin search statistics now return `{ top_terms, zero_result_terms }`, and
  reader notification preferences/accounts export the optional monthly recap
  language choice.

### Documentation

- Added the global consistency remediation ledger and refreshed deployment,
  backup, agent-surface, search-router, verification, and release guidance.

## [0.5.1] - 2026-12-16

Feature pack on the 0.5 line: responsive image delivery and portable media
archives, content and translation health checks, bilingual static pages,
editorial authoring tools, admin audit logging, backup previews, and comment
spam protection.

### Added

- **Responsive image delivery** — image uploads now generate width-bounded
  WebP/AVIF derivatives (480/960/1600, never upscaling) beside JPEG/PNG/WebP
  originals with atomic writes and original fallbacks; Markdown renders local
  uploads as `<picture>` with `srcset`/`sizes` and intrinsic dimensions; feeds
  keep absolutized original URLs. The media library shows available variants
  and total storage, and existing uploads can be backfilled with
  `just media-backfill`.
- **Media metadata** — admins can edit alt text and captions for original
  uploads; metadata is validated, returned with media listings, included in
  backup v2 snapshots, cleaned up on deletion, and used when copying Markdown.
- **Portable media archives** — admin-only ZIP export/restore with a
  checksummed v1 manifest containing managed originals and derivatives.
  Restore validates manifest/path/symlink/checksum/size/count constraints,
  stages files, returns 409 on conflicts, skips identical files, and
  invalidates upload-reference caches.
- **Backup restore preview** — `POST /api/admin/backup/preview` runs the same
  validation and plan as restore, returning created/updated/skipped counts,
  warnings, and errors without writing, invalidating caches, notifying
  followers, or revoking preview links. The dashboard previews snapshots before
  confirming restore, and v2 snapshots now carry post templates, comment block
  rules, media metadata, and redirect manual/enabled flags.
- **Content health audit** — admin-only scan for broken internal links,
  missing media, missing alt text, unreferenced uploads, stale drafts, and
  invalid slug redirects, with capped findings and a dashboard page linking to
  affected content. Rules are documented in `docs/content-health.md`.
- **Translation health review** — admin report classifying missing translation
  counterparts, visibility/status mismatches, and 24-hour update drift, plus
  coverage counts and direct actions to create missing drafts or open editors.
  Contract and invariants live in `docs/translations.md`.
- **Bilingual static pages** — pages gain content language and translation
  groups with migration/backfill and uniqueness constraints; admins can filter
  pages and create/link/unlink translation drafts; published pages expose a
  language switcher, self canonical, hreflang/x-default, OG locale, sitemap
  alternates, language-aware search/suggestions, and footer links scoped to
  the UI locale. Backup v2 round-trips page language and translation groups.
- **Reusable post templates** — admins can create, edit, delete, and apply
  Markdown templates from the post editor after an explicit field
  confirmation; duplicate names and cross-admin conflicts are validated, and
  operations are audited and included in backup v2.
- **Revision diff viewer** — the post editor can compare a saved revision
  against the current post or another revision with bounded unified diffs,
  line numbers, added/deleted counts, CRLF/LF normalization, and truncation
  indicators.
- **Manual slug redirect manager** — `/admin/redirects` lists and filters
  automatic and manual redirects, supports create/edit/delete/enable/disable,
  validates slugs, live conflicts, duplicates, chains, and loops, and
  preserves enabled state during public resolution. Redirect flags round-trip
  through backup v2 and participate in content health.
- **Taxonomy merge tools** — admins can merge a tag or category into another
  atomically: posts and follows move with deduplication, notify settings merge
  with OR, caches invalidate, and merged IDs return 404 without silent alias.
  Merge actions are recorded in the audit log.
- **Admin audit log** — security-sensitive mutations record UTC events with
  actor id/role, action key, natural-key target summary, and redacted bounded
  metadata after success. The admin page supports pagination and filters;
  audit rows are excluded from content backups and documented in
  `docs/security.md`.
- **Comment spam blocklist** — admins can manage keyword and domain rules
  with normalization, case-insensitive duplicate detection, length bounds,
  and a rule cap; matching public comments and edits are held for moderation
  even for verified readers, while admin replies and backup imports remain
  unaffected. Rules are included in backup v2.

### Changed

- Added six idempotent migrations: page language/translation groups, media
  metadata, admin audit logs, comment block rules, post templates, and redirect
  manual/enabled flags. The migration chain has a single head.
- Backup v2 naturally keys the new collections, validates all values before
  writing, and remains compatible with v1 and older v2 snapshots.
- Admin navigation and bilingual locale bundles now cover content health,
  translation health, audit log, redirects, templates, media metadata, and
  taxonomy merge.
- Feed/rendering paths keep original images for full-content feeds while
  public post/page/preview payloads expose derivative metadata for responsive
  rendering.

### Documentation

- Added `docs/media-derivatives.md`, `docs/content-health.md`,
  `docs/translations.md`, `docs/backup.md` expansions, and
  `docs/security.md` audit/blocklist contracts.

## [0.5.0] - 2026-12-16

Consolidation release: no new user-facing feature surfaces. Post lifecycle,
translation-group, backup, admin, deployment, and documentation contracts are
unified; obsolete compatibility code is removed and paused CD is explicit.

### Added

- **Backup v2 snapshots** — portable export/restore now includes static pages,
  slug redirects (`kind` + `old_slug`), and site settings (`key`) alongside
  existing posts, taxonomy, comments, translations, and counters. Restore
  validates entries and legacy entity fields before writing, stays idempotent
  and atomic, rejects malformed/conflicting data with 422, remains compatible
  with v1 snapshots, caps collection sizes, and invalidates public/counter
  caches. Snapshot exclusions are documented in `docs/backup.md`.
- **Centralized post lifecycle** — one shared transition service owns
  publish/draft/scheduled `publish_at` normalization, slug redirects,
  preview-link revocation (now bound to status, language, and slug), cache
  invalidation, and publish fan-out across admin/public writes, bulk
  operations, Markdown import, backup restore, revisions, and translation
  pairing.
- **Centralized translation invariants** — group-key validation, duplicate
  language checks, batch assignment validation, and singleton cleanup run on
  every write path; language changes and revision restores conflict with 422,
  and backup restore only normalizes affected groups.
- **Manual-only deployment** — the automatic Test-to-Deploy trigger is removed;
  Deploy is `workflow_dispatch` only, fails fast without all four server
  secrets, and builds from the dispatched commit SHA.
- **Authoritative documentation map** — `docs/README.md` indexes every guide
  with authority and current-vs-historical status; new `docs/architecture.md`
  and `docs/backup.md`; READMEs and `AGENTS.md` link to owning docs.

### Changed

- Admin dashboard data access moved into typed API modules (stats, backup,
  restore, CSV export, role lookup, password); restore summaries report series,
  post updates, pages, redirects, settings, and comments with clear validation
  errors.
- Removed the legacy peer cache-invalidation fallback and dead 0.3/0.4 exports;
  malformed or legacy peer messages are ignored without cache/version mutation.
- Scheduled posts are no longer promoted by partial edits: `publish_at` is
  stamped only on explicit publish transitions, notification stamps clear when
  a post leaves visibility so due scheduled republishes fan out, and newly
  created posts/pages/series purge stale slug redirects for reused slugs.
- Slug-redirect headers are emitted only for publicly visible targets; hidden,
  draft, or scheduled targets return a plain 404.

### Fixed

- Backup restore now rejects invalid page/redirect/setting entries, redirect
  chains/cycles, live-slug collisions, incomplete pages, NUL page content, and
  malformed post/comment/taxonomy values with 422 instead of 500 or partial
  writes; v1 restores ignore v2 sections and preserve existing
  language/translation fields.
- Page PATCH rejects explicit nulls for non-nullable fields, and page content
  rejects NUL characters.
- Restoring a backup no longer clears unrelated singleton translation groups,
  and restores invalidate public and counter caches consistently.
- Restore summaries report updated counts and restored settings accurately.

## [0.4.0] - 2026-12-16

Bilingual Publishing release: per-post content language, explicit translation
pairing, language-aware browsing/search/feeds/SEO, and Markdown frontmatter v2.

### Added

- **Per-post content language** — posts and revisions carry `zh`/`en`;
  `DEFAULT_POST_LANGUAGE` controls new/imported posts and the migration backfill;
  `/api/site` exposes the configured default, and the admin editor/list plus
  public APIs surface each post's content language.
- **Translation pairing and language switcher** — posts in a
  `translation_group_key` form a translation group with at most one post per
  language. Admins can create translation drafts, link existing posts by ID or
  slug, and unlink translations; public article detail and the article page
  expose only published translations.
- **Language-aware browsing** — public post lists, archive, category/tag/series
  detail, category/tag list counts, search, comment search, and suggestions
  accept `language=zh|en` with filtered totals, pagination, localized empty
  states, and isolated caches. Home, archive, categories, tags, series, and
  search pages expose an All / 中文 / English filter that syncs `lang` in the URL.
- **Language-aware SEO** — article title/excerpt/body carry their content
  language; article pages emit self canonical, published `hreflang` alternates,
  and `x-default` (configured default language or the only available
  translation); Open Graph locale/alternates and sitemap `xhtml:link` entries
  follow the same rules without disclosing drafts or scheduled translations.
- **Language-scoped RSS and Atom** — global and scoped feeds accept
  `lang=zh|en` with language-specific caches, ETags, self links, and matching
  feed-discovery links in the active UI locale.
- **Markdown frontmatter v2** — export always writes `language` and writes
  `translation_group` only for paired posts. Import validates both fields,
  keeps v1 files working with the configured default language, joins or creates
  translation groups in either order, returns a 409 on same-language group
  conflicts, and shows the resolved language/group state in the import preview.
  Contract docs live in `docs/markdown-frontmatter.md`.

### Fixed

- Backup snapshots now round-trip `translation_group_key`; restoring older
  snapshots preserves existing pairings, while invalid keys and
  group/language conflicts return 422 instead of an uncaught 500.
- Category/tag list post counts follow the active language filter with
  per-language cache keys, and home/categories/tags pages pass the filter.
- Translation conflict classification uses the resolved group key for
  `translation_of_id` creates; editor translation actions surface the backend
  error envelope and wait for an in-flight autosave before creating a draft.
- Category/tag/series feed subscribe and autodiscovery links keep the active
  language filter; the non-period archive canonical no longer carries a stray
  `page` query; print and token-preview article content carry its content
  language.

## [0.3.0] - 2026-12-15

Content Operations release: shareable draft previews, portable Markdown
import/export, and safe bulk post editing.

### Added

- **Shareable draft previews** — admins can mint 7-day read-only preview links
  for draft or scheduled posts from the editor, view active links with
  creation/expiry times, and revoke one or all links. Preview pages and APIs
  send `no-store`, `noindex, nofollow`, and `no-referrer`; `/preview` is
  excluded from the service-worker cache.
- **Portable Markdown export** — download any post as `<slug>.md` with
  documented YAML frontmatter (`title`, `slug`, `status`, `category`, `tags`,
  `series`, optional `published_at`) and a byte-exact Markdown body.
- **Markdown import** — upload a `.md`/`.markdown` file (2 MB max), preview
  the validated draft, then create it without publishing. Unknown taxonomy or
  fields fail before writes, slug collisions return 409, and media files are
  never copied.
- **Bulk post editing** — select posts in the admin list to publish/draft
  atomically (1–100 per request) or set/clear a category and add/remove tags
  with all-or-nothing validation, cache invalidation, and localized feedback.
- **Frontmatter contract** — `docs/markdown-frontmatter.md` documents the v1
  fields and import/export rules.

### Security

- Preview links are audience-scoped JWTs backed by server-side records:
  revoked, expired, status-changed, or creator-access-lost links return a
  uniform 404; password changes revoke a creator's links and post/user
  deletion purges them.
- Minting is rate-limited per admin and opening per valid preview token
  (invalid/tampered tokens share the client-IP bucket); preview tokens are
  hashed in rate-limit keys and redacted from request logs.
- Bulk payloads and Markdown frontmatter/tag lists are bounded; uploads
  require a Markdown extension and an allowed MIME type; admin/push write
  routes now run behind the SlowAPI per-worker limiter.

### Changed

- GitHub Actions runners upgraded to Ubuntu 26.04 (including arm64), with a
  narrow temporary actionlint ignore for the newer runner label (remove once
  actionlint ships support).
- Backend test env isolation (`scripts/test_env.sh`); refreshed backend and
  frontend dependencies (Python 3.15.3, FastAPI 0.168.0, satori 0.65.0,
  vue-router 5.7.1); updated Oracle ARM64 deployment checklist and compose
  wiring while CD remains paused.
- Release process docs clarify maintainer direct pushes and linear history
  (rebase/squash only).

### Fixed

- Bulk publish now preloads post tags so follower inbox notifications are
  delivered, and clears post/category/tag caches. Status transitions revoke
  preview links permanently; editor saves refresh the active-link list.
- Import preview and import share the same `PostCreate` validation; numeric
  slugs, CRLF files, empty draft bodies, NUL/control/astral characters,
  null/non-string tag entries, and non-string YAML keys are handled
  consistently. Slug derivation matches across the backend and admin editors
  for CJK, emoji, numeric, and underscore titles.
- Preview SSR responses and CSP headers carry
  `no-store`/`noindex`/`no-referrer`; admin rate-limit decorators are ordered
  so the wrapper actually runs.

### Performance

- Test suite rebalanced: e2e reduced from 334 to 88 browser-only journeys
  (~6.5m → ~3m), with display/form cases moved to frontend unit tests;
  PostgreSQL parity suite halved locally (136 s → 62 s), SQLite backend CI
  runs with 8 xdist workers, and coverage is enforced once by the SQLite job.

## [0.2.0] - 2026-12-13

### Added

- 📈 **queue health is scrapeable** — with `METRICS_TOKEN` set, `GET /metrics`
  exposes Procrastinate backlog by queue/status plus worker heartbeat age in
  Prometheus text format; the endpoint is off (404) by default and the compose
  file passes the token through.
- 🗺 **the community feeds are in the sitemap** — `/discussion` and
  `/comments` are public, canonical and indexable, but neither URL was being
  submitted; both now appear so crawlers can find the threads.
- 💬 **long articles jump straight to the thread** — the article meta row now
  links 评论 / Comments, landing on the discussion heading with focus, so a
  reader (or screen reader) no longer scrolls past the whole body to reply.
- 🧗 **the footer carries a back-to-top control** — long archive pages, result
  sets and article footers end far from the header; the footer now scrolls
  back up, jumping instantly when the reader prefers reduced motion.
- 🔗 **each comment timestamp is a permalink** — the date beside a comment or
  reply now links to its own `#comment-<id>` anchor, using the deep-link scroll
  and highlight the thread already had, so a single reply is shareable.
- 📤 **phones can hand an article to the system share sheet** — where
  `navigator.share` exists, the share row now leads with a native share button
  (localized label, 44px target) so readers are not forced through a social
  network; the button is detected after mount and stays absent elsewhere.
- 👁 **password fields can be revealed** — the reader sign-in and reset forms now carry an eye
  toggle (localized `aria-label`, `aria-pressed` state) so a typo on a phone keyboard can be spotted
  before submitting; the value itself is unchanged.
- ✨ **headings get hover/focus permalink anchors** — `MarkdownContent.vue` injects a quiet `#` link
  into every rendered `h1`–`h6` that has an id, after mount and on every content swap. Anchors are
  injected into the DOM rather than emitted by the markdown pipeline, so `useToc`'s id derivation and
  the heading text stay untouched; the glyph is CSS-generated, the aria-label is localized (and
  refreshed on a locale switch), and touch devices show it faintly since they have no hover.
- ♿ **`prefers-reduced-motion` is honoured** — the global stylesheet disables smooth scrolling and
  collapses transition/animation durations to ~0 when the OS asks for reduced motion. Durations
  collapse rather than disappear, so Vue `<Transition>` leave hooks still fire and popover focus
  hand-off keeps working.
- ♿ **keyboard bypass and reading-progress semantics** — every page now starts with an off-screen
  "Skip to content" link that moves focus to `<main id="main-content" tabindex="-1">`, and the
  article progress bar is exposed as a localized `role="progressbar"` (0–100) instead of a
  decorative strip.
- 🔢 **/highlights is now paginated** — the saved-passages page previously
  fetched a hard-coded `limit=100` with no way to reach older highlights. It
  now pages by `?page=` (deep-linkable, windowed+ellipsis buttons, out-of-range
  clamp, load-error retry), matching the follows/liked feed convention. The
  list still narrows to the open post via `post_id` for in-article rendering.
- ✨ **Reader passage highlights with notes** — a signed-in reader
  can select text inside any article and save it (optionally with a short
  private note) as a highlight; saved passages are re-rendered in the article
  and managed (edit note / delete) from a new `/highlights` page, each
  deep-linking back to its post. Backend `reader_highlights` table + migration
  and reader-scoped CRUD (`/api/reader/me/highlights`), frontend API module,
  `useArticleHighlights` composable, in-post toolbar, nav entry, i18n, and
  backend + frontend tests.
- 🧭 **A zero-hit comment search now offers a way out** — posts
  mode got "Did you mean" suggestions for a typo'd term but comment mode
  dead-ended in a bare "No results". Comment-mode zero hits now get the same
  suggestions (the corpus is mode-agnostic) plus a one-click "search these in
  articles" hop back to posts mode.
- 💡 **"Did you mean" search suggestions**: the post search is
  exact substring + tsvector with no fuzzy layer, so a misspelled or
  half-remembered query ("recatvie", a CJK typo like 异步编程实贱) dead-ends on
  an empty page. A zero-hit POST search now calls a new `GET
  /api/search/suggest?q=` that scores a bounded vocabulary — tag/category
  names + recent public post titles — with plain Python edit distance, so a
  one-character CJK typo scores exactly like an ASCII one with no Postgres
  extension involved. The suggestion chips ("你是不是想找：") appear in the
  empty state, and tapping one re-runs the search with the corrected term
  (preserving any active category/tag/date filters). The backend never offers
  a zero-hit topic, bounds the vocabulary, and shares the search rate-limit
  bucket — the client only fires it after a search genuinely returned zero
  hits. Backend 1873 + frontend 2386 unit tests + a Playwright journey
  (publish → typo search → suggestion chip → corrected results) all green
  .
- 🔎 **Search inside a comment thread**: a long discussion (sorted
  newest/oldest/helpful, arbitrarily paginated) had no way to find "that answer
  that mentioned X" — the global comment search cannot scope to a post. The
  thread now has its own debounced search box beside the sort control: typing
  narrows the list server-side to approved comments whose content matches every
  term (`GET /api/comments/post/{id}?q=`, case-insensitive substring AND, the
  same dialect-agnostic path the global comment search uses, so Chinese terms
  match partial runs). The term resets to page 1, composes with any sort, a
  clear button restores the full thread, and LIKE metacharacters are escaped so
  a `%` query matches literally. Backend 1846 + frontend 2382 unit tests + a
  Playwright journey (seed a marked thread → box narrows → clear restores) all
  green.
- 📝 **Inline Markdown footnotes**: an author citing a source had no
  way to render a footnote — the GFM `[^1]` / `[^1]: ...` marker printed as
  literal raw text mid-article. The frontend marked integration (markdown
  renderer shared by the post body, print/PDF route, and the admin editor
  preview) now ships a zero-dependency footnote extension: the in-text marker
  becomes a backlinked `<sup>`, the definition lines become a compact citation
  list with an id per item and a "↩" backref, and inline markdown (bold, links,
  code) keeps working inside a footnote. The same fix lands in the backend's
  full-content RSS/Atom feeds (the python-markdown `footnotes` extension plus
  the `id`/`class` allowlist the backlink anchors need). One renderer change
  heals every consuming surface. Backend 1844 + frontend 2378 unit tests + a
  Playwright journey (publish → citation renders → raw marker absent) all green
  .
- 🔥 **Trending this week**: the home page's Popular row ranked by
  all-time views, so a brand-new post being read right now had no way to
  surface. The home page now also shows a "Trending this week" row ranked by
  in-window views from the analytics table that already counts every pageview
  by day (`post_views_daily`) — each card carries the weekly read
  count ("N reads this week"), distinct from the all-time counter. Public
  `GET /api/posts/trending/list?days=7&limit=5` (published, effective-live
  posts only; an empty window returns `[]` and the section hides, since fresh
  installs track the daily table forward only). Backend 1843 + frontend 2371
  unit tests + a Playwright journey (publish → view burst → appears in the
  row) all green.
- 👤 **Hide blocked readers' comments**'s reader
  blocking suppressed the notification fan-outs but promised more —
  "a blocked commenter is invisible to them even mid-thread" — which no render
  path honored: a blocked reader's comments kept showing in the post thread,
  the discussion feed, and comment search. Blocking is a receiver-side opt-out,
  so suppression now happens on the blocker's own device: the thread
  (CommentList), the `/discussion` feed and comment search each load the
  viewer's `/me/blocks` list once and drop rows authored by blocked readers,
  while unblocked third-party replies survive via the existing parent-missing
  promote (the blocked author is hidden, their audience is never censored).
  Anonymous visitors and readers with an empty block list see today's exact
  page, and pagination totals stay the server's real count (blocking is a
  per-viewer view, not a global deletion). A Playwright journey covers all
  three surfaces — thread → discussion feed → comment search. Frontend 2367
  unit tests + the e2e journey all green.
- ✏️ **Guest comment management**: comment edit/delete was
  signed-in-reader only, so an anonymous commenter who made a typo had no way
  to fix or withdraw it (and every comment is moderated, so it became
  permanent the moment it was approved). A guest who left an email now gets a
  "your comment is live — manage it" email at approval carrying the same
  per-comment secret token the reply email already used; that link
  opens a flat `/comment-manage` page where they can edit the text (it
  re-enters moderation, exactly like a signed-in reader's edit) or delete the
  comment (replies are reparented so the thread stays intact). New token-gated
  GET/PATCH/DELETE `/api/comments/manage` endpoints mirror the reader
  ownership semantics; an unknown token is a 404 so nothing is enumerable.
  Zero-DDL — it reuses the existing token column and delivery path. Backend
  1839 + frontend 2358 unit tests + a Playwright journey (comment with consent
  → approval → emailed link → edit → delete → link spent) all green
  .
- 📴 **Offline reading**: the service worker existed only for web
  push, and only for readers who opted in — everyone else had no offline story
  at all. `/sw.js` is now registered app-wide in production builds and keeps a
  network-first, bounded runtime cache of successful same-origin GETs: visiting
  a post caches its document + JS/CSS chunks + images, so reloading it with the
  connection off still renders the article. While online every request still
  hits the network (the cache is only an offline fallback — nothing is ever
  stale), the cache auto-evicts oldest entries past 60, and API/admin/feeds and
  cross-origin requests pass through untouched. 2351 frontend unit tests + an
  offline-reading e2e (register → visit a post → drop the network → reload →
  article still renders) green.
- 🚫 **Reader blocks**: the blog had reader-to-reader follows,
  public profiles and @-mention fan-out, but no way for a reader to stop a
  barking commenter's mentions, replies and activity landing in their inbox.
  A Block/Unblock toggle on a reader's public profile — one-way and invisible
  (the blocked reader is never told and can keep commenting) — backs onto
  GET/PUT/DELETE `/api/reader/me/blocks`, and every dispatch point drops a
  blocker-of-the-commenter: @-mentions, replies, thread-comment broadcasts and
  follow-activity each suppress a blocked commenter's fan-out, while `/account`
  lists blocked readers for one-click unblock that restores everything. 1799
  backend tests @93.77% (+18, Postgres-verified), 2318 frontend tests (+9), and
  a reader-block e2e journey all green.
- 📧 **Guest thread-follow by email**: comment-thread follow was
  reader-gated, so a visitor wanting to follow ONE discussion by email had no
  on-ramp but registering. A compact form on a post's comment header takes an
  address and double opt-in confirms it (auth-free 202, generic no-oracle
  answer, one confirmation email per new row, mirrored from the newsletter);
  once confirmed, every new APPROVED comment fans out one email — deep-linked
  to the comment and carrying a per-subscription one-click unsubscribe — and
  pending/unsubscribed rows stay silent while a commenter's own address is
  skipped. Never needs an account. 1814 backend tests @93.72% (+15,
  Postgres-verified), 2332 frontend tests (+14), and a guest-thread-follow e2e
  journey all green.
- 📧 **Weekly summary for followed discussions** guest
  thread-follow emails once per approved comment — a follower of several active
  threads is spammed daily with no cadence choice, the same gap the newsletter
  closed. A confirmed follower can now pick "one weekly summary"
  (subscribe-time flag, the confirm-page checkbox, or the token-gated
  `/guest/digest` flip): weekly rows are excluded from the per-comment fan-out
  (one channel per subscriber) and the weekly digest job (same CLI / admin
  trigger as the newsletter + reader digests) sends one summary per followed
  thread aggregating that week's approved comments — deep-linked to each, same
  one-click unsubscribe. 1823 backend tests @93.67% (+9, Postgres-verified),
  2335 frontend tests (+3), and the guest-thread-follow e2e journeys (two tests)
  all green.
- 📧 **Weekly-digest operator console**: the weekly digest (for both
  readers and guests) ran on complete backend machinery with no admin reading
  surface —
  an operator could trigger it by CLI or the superuser endpoint but could not
  see who opted into the weekly cadence, when the last one went out, or what
  the next window held. A new digest panel on `/admin/newsletter`
  (`GET /api/admin/newsletter/digest/overview`: active-reader and confirmed-guest
  digest-subscriber counts, the max `digest_sent_at` as last-sent, and the
  rolling-window public-post count) gives that reading surface, plus a dry-run
  **preview** (`send-weekly?dry_run=true`, reports the summary without sending
  or stamping) and a confirmed **send now** for superusers — the monitoring and
  preview loop that completes the digest feature. 1781 backend tests @93.75%
  (+7, Postgres-verified), 2309 frontend tests (+5), and a digest-panel e2e
  journey all green.
- 📊 **Reading insights on `/history`**: the streak and 52-week
  heatmap showed the *calendar shape* of reading — but a reader
  wondering "how many posts have I read in the last month" or "which topics do
  I actually read most" had no aggregate to look at, only the raw row list. A
  new `GET /api/reader/me/history/insights` returns the *content shape*:
  distinct publicly-visible posts read all-time and in the trailing 30 days,
  plus the most-read categories (top 5 by distinct post count, one row per
  reader-post so repeat visits on the same post count once). The `/history`
  page renders a compact insights panel beside the heatmap — a "read in the
  last 30 days" card and most-read-category chips — for signed-in readers
  only, fetched best-effort in parallel (hidden for guests and on any failure,
  never blocking the list). Same public-visibility invariant as every history
  read path: un-published and scheduled posts neither leak nor count.
  1774 backend tests @93.74% (+7), 2304 frontend tests, and a new
  reading-insights e2e journey all green.
- 💔 **In-place unlike on `/liked`**: every reader-owned list
  surface had a management control except the liked-posts page — bookmarks has
  per-row remove and the To-read/Done toggle, but taking a like back meant
  visiting the post and hitting the heart. Now each `/liked` card carries one:
  a heart-off button that unlikes in place via the existing idempotent
  `DELETE /api/reader/me/likes/{id}` (decrementing the public counter), drops
  the card and its count immediately (single-flight per row, restored with an
  error line if the request fails), and clears the local like marker too — so
  the post-page heart reflects it on the next visit. The card was restructured
  so the button sits outside the link (no interactive-inside-anchor), and a
  drain-clamp reloads when the last page empties. Frontend-only: the backend
  endpoint already existed. 2300 frontend tests and a new liked-unlike e2e
  journey all green.
- 🔍 **Liked-posts recall search**: the last reader-owned surface
  without keyword search finally gets it — bookmarks, `/history`
  and my-comments could all be filtered by term, but the
  `/liked` page only paginated, so a reader who'd liked a lot of
  posts couldn't find the one they now recalled. `/liked` now has a debounced
  (300 ms) search box and `GET /api/reader/me/likes` takes an optional `q` that
  matches the post title or excerpt case-insensitively (escape-aware LIKE),
  composing with the public-visibility gate and pagination. A new search
  restarts at page 1; a term with no match shows a "no liked posts match" empty
  state with a one-click clear-search reset. The filter runs in SQL, so the
  whole liked set is searched, not just the loaded grid. 93.72% coverage;
  1767 backend tests, 2296 frontend tests, and a new liked-search e2e journey
  all green.
- 🔍 **My-comments keyword search**: a reader with a long comment
  history can now find a single comment by what it says — recall-search for the
  comment you left, the last reader-owned surface still without it (bookmarks
  and `/history` gained theirs). The `/comments` page gains
  a debounced (300 ms) search box, and `GET /api/reader/me/comments` takes an
  optional `q` that matches comment content case-insensitively (escape-aware
  LIKE, so `%`/`_` match literally), composes with the status filter, and stays
  scoped to the caller's own comments. A new search restarts at page 1; a term
  with no match shows a "no matching comments" empty state with a one-click
  clear-search reset rather than the misleading "you haven't commented yet".
  The filter runs in SQL, so the whole history is searched, not just the loaded
  page. 93.72% coverage; 1757 backend tests, 28 frontend page tests, and a new
  my-comments-search e2e journey all green.
- **Discussion RSS/Atom**: the conversation is findable
  and browsable — now it's SUBSCRIBABLE too, since the RSS/Atom
  line-up previously covered posts only (site/category/tag/author/series).
  New `/rss/comments.xml` (RSS 2.0) and `/rss/comments.atom.xml` (Atom) stream
  the newest approved comments site-wide: one item per comment carrying the
  commenter (display name/nickname) + post title, with a perma link ON the
  comment (`#comment-{id}`) rather than just the post headline. The
  visibility gate matches the discussion feed/search exactly — pending/rejected
  comments and comments on draft or not-yet-published posts never appear, and
  the content never carries email/ip — and the feeds are cached under scoped
  keys and served with ETags/conditional responses like the post feeds. The
  `/discussion` page now has a "Subscribe to the discussion RSS" link and
  RSS/Atom auto-discovery tags, fronted by dedicated Nuxt proxy routes. 93.72%
  coverage; 1748 backend tests, 7 frontend tests, and 2 discussion-RSS e2e
  journeys all green.
- **Latest discussion feed** made the discussion
  findable, but a visitor who wants to see what the site is talking about right
  now still had no entry point — the thread is the blog's second content
  asset, with no "what's happening" surface beyond each post's comment list and
  the search box. The new public `/discussion` page (also linked from the
  footer) streams the newest approved comments site-wide, newest first: each
  card carries the commenter identity (display name for signed-in commenters),
  the comment content, and the title of the post it lives on, and clicking
  deep-links ONTO that exact comment (`#comment-{id}`) rather than
  just the post headline. The visibility gate matches comment search exactly:
  pending/rejected comments and comments on draft or not-yet-published posts
  never appear; emails/IPs never leave the backend. Public, no auth,
  paginated, SEO'd. 93.71% coverage; 1741 backend tests, 13 frontend tests,
  and 2 discussion-feed e2e journeys all green.
- **Public comment search**: the search box could find articles,
  but the discussion — the blog's second content asset — was unsearchable.
  `/search` now gains a Comments mode (a search-scope tablist, living in the
  URL as `?type=comments` so a comment-search share link lands straight in that
  mode): it matches approved comments by content (every term must hit, newest
  first), and each hit carries a highlighted snippet (escaped before `<mark>`,
  so XSS-safe) plus the post brief, with the card deep-linking ONTO the comment
  (`#comment-{id}`) instead of just the post headline. The
  visibility gate mirrors article search: pending/rejected comments and
  comments on draft or not-yet-published posts never match; emails/IPs never
  leave the backend. Posts-only filters (category/tag/sort/date range) hide in
  comment mode, and paging or refining the term keeps the active mode; LIKE
  metacharacters like `%`/`_` are matched literally (review feedback). 93.69%
  coverage; 1734 backend tests, 58 frontend search tests, and 2 comment-search
  e2e journeys all green.
- **Reader-to-reader follow**: the follow wheel — categories,
  series, tags and authors all already had a "tell me when this speaks" axis —
  finally gains its person-to-person entry: a signed-in reader can follow
  ANOTHER READER (the commenter behind a public profile) from their
  `/readers/{id}` profile header. Every visitor sees the public follower count
  (like an author-follow count); a signed-in non-self reader gets a
  Follow/Following toggle that subscribes them to that reader's approved
  comments. Whenever a moderator approves a comment from someone you follow, a
  deep-linked `reader_comment` inbox row lands under 通知 — replies still
  notify the replied-to reader, and a parent who also follows the commenter is
  never double-pushed for the same comment. Deactivated followers and anyone
  who turned the kind off are skipped, and a notification-write failure can
  never break the approval. `/account` gains a "Followed readers" section for
  one-click unfollow (which stops the fan-out), `reader_comment` is a real
  per-kind opt-out on /notifications like the other inbox kinds, and
  the new follower count + the caller's own follow stance ride the public
  profile payload (no new endpoint, no PII). Self-follow is rejected and an
  unknown/deactivated target is a uniform 404 — no followability oracle.
  Additive `reader_follows` table (unique per pair, `notify` reserved for
  future per-follow control) + a `reader_notification_prefs.reader_comment`
  column (migrations l5n7p9r1t3v5, m7d9f1a3b5c7; round-trip SQLite + Postgres).
- **Reader two-factor authentication**: reader accounts have
  accumulated durable private data over rounds 358–363 — cloud-synced
  bookmarks/likes/history, the GDPR export bundle, email, follows, notification
  prefs and push devices — all behind a single email+password credential, so a
  leaked password exposed the whole surface. A reader can now raise that to
  password + a TOTP code (RFC 6238, works with any authenticator app) from
  `/account`: setup hands back a base32 secret + `otpauth://` provisioning URI
  (rendered as a QR), and enabling requires the current password AND a live
  code — so a stolen session alone can't register a factor the owner can't
  remove (security review MEDIUM). With 2FA on, `POST /api/reader/login`
  returns NO access token — only a short-lived, single-purpose `mfa_token`
  (own `aud=x-blog-reader-2fa` audience, 5-minute expiry, tied to
  `token_version` so a password change kills outstanding challenges) — and
  `POST /api/reader/login/2fa` exchanges code + token for the real session.
  Every failure on that second step is one indistinguishable 401 (no oracle for
  "is my stolen challenge still live?" vs "is the code wrong?"); disabling also
  requires the current password AND a valid code, and the seed is cleared
  (re-enroll from setup). Additive `two_factor_enabled` (`sa.false()`) +
  nullable `two_factor_secret` columns (migration j3l7o9q1s5t3, round-trips
  SQLite + Postgres); the secret is never serialized into any profile or token
  response. `pyotp` added as the TOTP backend.
- **Public "Saved posts" profiles** gave readers an
  opt-in "Liked posts" discovery tab; the companion curation axis is what a
  reader chose to KEEP (save-for-later / done queue) rather than merely
  appreciate. A second `/account` checkbox (off by default, fuchsia, distinct
  from the likes flag) now publishes a "Saved posts" tab on the public
  `/readers/{id}` profile, fed by a public `GET /api/readers/{id}/bookmarks`
  anyone can browse, newest save first. Privacy posture mirrors
  exactly: the flag defaults OFF, a reader who never opts in gets no tab, and
  the endpoint 404s identically for an unknown reader and an opted-out one
  (one indistinguishable answer — no oracle), while the published list is
  filtered to publicly-visible posts only (no draft/scheduled leak). The flag
  rides `/account` PATCH, the `/me` + public profile envelopes, and the
  portable data export; additive `public_bookmarks` column (migration
  i2k4m6n8p0r2, `sa.false()` default like the dialect fix), served
  no-store per-reader.
- **Recommended for you on the post page**: the homepage has had
  an affinity-scored "Recommended for you" row since then, but
  the post page — the single highest-intent "what should I read next?" moment —
  only offered topic-similar Related Posts and person-shaped
  "More from this author", neither keyed to what the reader actually likes.
  A signed-in reader who finishes an article now gets a personalized strip at
  the article end, scored from their own reading-history/bookmark affinity
  (the same `/api/reader/me/recommendations` call the homepage uses). Guests
  and signed-out readers see nothing, and a reader with no affinity (cold
  start) sees no orphaned heading — the strip appears only when there is
  actually something to show.
- **Bookmark To-read vs Done queue**: a saved post used to be a
  single undifferentiated concept — bookmarks were "things to read later" and
  also "things I've already read and want to keep", conflated in one list with
  no way to tell them apart. The `/bookmarks` page now separates them: a new
  All / To-read / Done chip row (with live counts, composing with the folder
  and search filters) and a per-row toggle that marks a saved post Done (pruned
  from the To-read queue) or moves it back To-read, with a green "Done" badge
  on read rows. The state is a first-class reader-owned field: additive
  `reader_bookmarks.done` column (migration g1h3i5k7m9n1, defaults off so every
  existing bookmark reads as To-read), `GET /api/reader/me/bookmarks?done=…`
  filter, idempotent `PATCH /api/reader/me/bookmarks/{id}/done`, per-bookmark
  `done` in the list serializer and the portable data export, and
  cloud-synced for signed-in readers — the flip is PATCHed up immediately and
  the merge preserves a Done mark made while logged out (the PUT push can't
  carry done, so a freshly-pushed server row must not clobber it). Also fixes a
  latent SQLite dialect bug the migration review surfaced: `done`/`public_likes`
  now default via `sa.false()` so pre-existing rows read back `false` on both
  engines (the string form stored TEXT `'false'` that SQLite read back True).
- **Public "Liked posts" profiles** made a reader's
  likes durable cloud rows, but the only surface was the reader's own private
  `/liked` page — the likes were invisible to everyone else. Now a reader can
  opt in on `/account` (a checkbox beside the bio/avatar, off by default) to
  publish a "Liked posts" tab on their public `/readers/{id}` profile, fed by
  a public `GET /api/readers/{id}/likes` that anyone can browse — the first
  reader-to-reader discovery axis. Privacy posture is unchanged: the flag
  defaults OFF, a reader who never opts in has no tab at all, and the public
  endpoint 404s for both unknown readers and readers who chose not to publish
  (one indistinguishable answer — no oracle for "does this reader exist" or
  "what do they like"). The flag rides `/account` PATCH, the `/me` + public
  profile envelopes, and the portable data export (likes + flag join the
  bundle). Additive `public_likes` column (migration f6h8j0l2n4p6),
  no cache interaction (per-reader, served no-store).
- **Cloud-synced likes + liked-posts list**: a like used to be a
  localStorage marker that a reader could only ever add — one-shot, device-
  local, no list, no way back. A signed-in reader's like is now a durable,
  cross-device cloud row: the post-page heart is a real toggle (a second click
  un-likes and decrements the count — the server decrements only on a real
  removal), a like made while signed out is promoted to a cloud row on sign-in
  (the same "local wins for adds" merge bookmarks document), and a new
  auth-gated `/liked` page — the "posts I appreciated" surface joining
  bookmarks (saved to read) and history (read) — merges the server's liked set
  down on mount, newest-like-first and paginated, so a like made on one device
  shows up on the next. Guests keep the anonymous client-deduped like, and a
  stale session surfaces a sign-in warning on `/liked` instead of silently
  losing markers.
- **Writer avatar**: the person-shaped author surface had a
  voice (bio) but no face — every rendering was a generic user
  icon while readers had had avatars since then. A superuser now uploads
  a small profile picture next to the pen name in admin/users (the same
  validated media pipeline + dedicated `static/avatars` storage as the reader
  avatar), and that face renders everywhere the writer appears publicly: the
  post byline chip, the post-page byline, the "More from this author" strip,
  the `/authors` index card, and the archive header. No-oracle posture holds:
  the avatar is a filename-scoped `/static` URL only, and a username-only
  admin still answers 404 with nothing to leak.
- **Writer bio**: the person-shaped author surface (rounds 343-356)
  built bylines, archives, indexes, follow — but never introduced the person.
  A superuser now sets a short public "about this writer" text next to the pen
  name in admin/users (same 500-char plain-text cap as the reader bio), and it
  renders under the writer's name on their `/authors/{id}`
  archive header — the page where a reader decides about them — plus a
  one-line window on the writer's `/authors` index card. The archive envelope
  carries it (a new `AuthorArchive` shape) while per-post bylines stay slim,
  so no list payload repeats the text on every card. No-oracle posture holds:
  a username-only admin still answers 404 with no bio to leak.
- **More from this author**: a reader who just finished and loved
  one post used to have no in-place path to the writer's other work — the
  related-posts block is topic-shaped (category/tags), and the archive was a
  click away but left the article. Every post by a pen-named writer now ends
  with a "More from {author}" strip: up to four of the writer's other recent
  posts (newest-first, the post being read excluded so it never re-links
  under itself) with a "All posts by {author}" door to the archive. Built on
  the existing public author-archive endpoint (no backend change) — the
  person-shaped discovery surface that rounds 353-355 followed, made
  browsable at the very moment of enjoyment.
- **Follow a writer from their archive**: the author follow
  lived on post bylines and in `/account`, but not on the page
  where a reader actually decides about a writer — the public `/authors/{id}`
  archive. Its header already offered an RSS subscribe link; now signed-in
  readers get the same in-app follow (new-post inbox + Web Push + a place in
  the `/follows` feed) right next to it, one click, with the full
  guest-hidden / stale-session / failure semantics the byline control already
  has. Reusing that component also fixes a genuine dead end: a writer with
  nothing published yet has no byline buttons anywhere, so the archive was
  the only place that follow could exist at all.
- **Followed authors enter the follows feed** let a
  reader follow a writer, but that follow had no browsing surface — only the
  mixed notification inbox showed the writer's new posts. Now the author
  follow pays the same discovery payoff as the topic follows: the `/follows`
  feed and the home "Latest from your follows" row (they share the same
  endpoint) include every recent post from a followed writer, deduped with the
  category/series/tag matches, newest-first as always, and authored cards
  carry the writer's pen-name byline (a `lucide:user` chip) so you can see at
  a glance which posts you got for the person and which for the topic.
- **Author follow**: on a multi-editor blog a reader who loved one
  writer's posts wants to follow just that person — a topic-shaped
  category/series/tag follow can't express it. Every post's author byline now
  carries a follow button (signed-in readers only): one click subscribes the
  reader to that writer's new posts; the followed-writers list in `/account`
  shows each author with its own notify toggle and unfollow; and every new
  post from that writer lands in the follower's inbox as a durable row plus a
  Web Push — the same fan-out shape as the topic follows, but scoped to a
  person. Unfollow stops the flow instantly, and only a pen-named writer is
  followable — a username-only admin answers the same 404 as an unknown id
  (the no-oracle posture the rest of the site already keeps).
- **Reader profile bio**: a reader community is only as good as
  the people in it, and a profile made of a name, an avatar and a join date
  has nothing to say. Readers can now write a short "about me" in
  `/account` — plain text, one paragraph, capped at 500 chars — that renders
  under their display name on the public `/readers/{id}` page (alongside
  their approved comments and streak), completing the identity surface of a
  commenter readers actually get to know.
- **Per-post comment control**: a blog lives a long time, and a
  post that draws every comment the internet has to offer — high-noise
  threads, stale evergreen content, a privacy-sensitive piece — now lets the
  operator close the door on that one post without deleting the conversation
  or disabling comments site-wide. A "Comments open / Comments closed" toggle
  in the post editor flips `posts.comments_enabled`; the public post keeps
  rendering its existing thread but replaces the comment form with a
  "Comments are closed" note, and the API refuses new comments with a clear
  403 (existing comments stay readable either way).
- **Slug-change redirects**: when an operator re-slugs a post,
  series or static page, every URL that was already out in the wild — shared
  links, search results, RSS feeds, in-app bookmarks — used to dead-end at a
  404. Re-slugging now records a permanent redirect: the old URL keeps
  answering 404 through the API (the public surface stays no-oracle) but
  carries an `X-Redirect-To` header naming the canonical target, and the
  public site turns that into a true HTTP 301 — crawlers transfer link equity
  instead of wasting it, link-shares and bookmarks land on the new slug, and
  repeated renames never chain: A→B then B→C resolves A→C in one hop.
- **Admin "duplicate post"**: an editor running repeat-shaped
  content (weekly digests, release notes, episode templates) had to hand-copy
  the previous post for every sibling. A "Duplicate" action on the admin posts
  list clones a post into a fresh draft — same content, excerpt, cover,
  category, tags, series membership and author attribution carried over, a new
  unique `{slug}-copy[-N]` slug derived, and every publication-metadata field
  cleared (unpublished, unscheduled, unpinned, zeroed views/likes) so the copy
  is a private draft that can neither leak nor announce itself — then the
  editor jumps straight into the new draft. No comments or notifications are
  copied.
- **Sitemap covers pages & authors**: the sitemap grew with the
  site — `/pages/{slug}` and the pen-named `/authors/{id}`
  archives + `/authors` index (rounds 343/346) are real, indexable pages, but
  the cached `/sitemap.xml` still only listed posts, series, categories and
  tags, so a freshly published privacy policy or writer archive was
  reachable-by-link yet invisible to crawlers. The sitemap now emits every
  published page (with `lastmod`; drafts stay out) and every pen-named
  writer's archive (username-only admins stay out, preserving no-oracle), and
  any page create/update/delete busts the feed cache so a publish reaches the
  sitemap on the next render, not after a TTL expiry.
- **Static pages CMS**: a self-hosted blog is expected to speak
  for itself — privacy policy, terms, contact, changelog — but the only static
  page was a hardcoded `/about`, so a site owner needed a code change +
  redeploy for every such page. Admins can now create, publish and manage
  curated markdown pages from a dedicated `/admin/pages` manager (title +
  CJK-safe auto-slug + markdown body + published toggle, inline edit,
  publish/unpublish row toggle, delete with confirm) and they render publicly
  at `/pages/{slug}` through the same markdown pipeline as posts (code, math,
  mermaid, images). The public surface is no-oracle — an unpublished or
  unknown slug answers the same 404, so drafts can't be enumerated — and
  published pages are linked from the site footer, so a privacy policy or
  terms page is discoverable without a code deploy.
- **Public writers index**: `/authors` was a one-page
  dead end before — a byline or archive link could take you to one writer, but
  there was nowhere listing every pen-named writer, so discovery on a
  multi-editor blog (and the top-level Authors nav item, which previously had
  no destination) fell back to memory. `/authors` is now an index: one card per
  pen-named writer with their published-post count, each card linking to that
  writer's archive — backed by a new anonymous, caching-friendly `GET
  /api/authors` that only ever lists writers with a public pen name (username-
  only admins stay invisible, preserving the no-oracle posture), plus a "All
  writers" back link on the archive page.
- **Per-author RSS feed**: RSS consumers can now follow a
  single writer — `/authors/{id}` emits an autodiscovery `<link>` and a visible
  subscribe link to `/rss/authors/{id}.xml`, which serves exactly that
  pen-named writer's published posts on the same scoped-feed contract as the
  category/series feeds. Unknown ids and username-only admins answer the same
  404 as the archive page, so the feed cannot enumerate admins.
- **Admin post-editor author assignment**: the post editor
  gains an author picker — any admin can attribute a post they wrote to
  another pen-named writer (or keep the default "the writing admin"); the
  editor pre-selects a post's stored author, and the public byline/archive
  follow the assigned writer. A dedicated `/api/admin/authors` endpoint
  (admin-auth, deliberately not superuser-only) exposes only pen names, so
  editors can assign authors without ever touching the credential-adjacent
  `/api/admin/users`.
- **Post author attribution**: a multi-editor blog displayed posts,
  categories, series, tags — but never who wrote them: a post carried no
  author identity, no byline, and there was no way to browse one writer's
  published posts. Posts now carry an author, defaulted at create to the
  writing admin; admins get a public pen name — deliberately separate from the
  login username, which stays private (admin login is no-oracle, so publishing
  usernames would hand out the first half of a credential) — and every
  published post with a pen-named author shows a byline on the post page and
  the list cards, linking to `/authors/{id}`: a paginated archive of exactly
  that writer's published posts, titled by pen name even before they have
  published anything. Unknown ids and username-only admins answer the same 404,
  so the surface cannot enumerate admins.
- **Reader email change**: the login email was immutable with no
  verification flow, so a reader whose address changed was stranded — per-event
  mail and the weekly digest went to the dead address and the only "fix" was
  deleting the account (total data loss). A signed-in reader can now switch
  login email from the account settings: enter the new address + current
  password, get a single-use verification email at the NEW address (60-minute
  expiry, request repeatable — a new request replaces a pending change), and
  open the link to swap the email, revoke every pre-change session (token
  version bump) and auto-sign in under the new address. The old address keeps
  working until the link is opened, a target taken by another account while
  pending is a 409, and no endpoint ever reveals whether an address belongs to
  an account.
- **Newsletter digest cadence**: the guest newsletter had
  exactly one cadence — one email per new post, so a high-volume blog filled a
  subscriber's inbox daily with no lighter option (reader accounts already had
  both per-event mail and a weekly digest). A guest subscriber
  can now choose the weekly digest instead: opt in at the footer form (a
  checkbox) or from the confirm page, and the weekly digest job — the same one
  that serves readers (one advisory lock, one SMTP session, the same rolling
  7-day window, after-delivery idempotency stamping) — sends one aggregated,
  site-language summary per week, deep-linked posts with the subscriber's own
  token unsubscribe footer. A digest subscriber is excluded from the per-post
  fan-out, so they get exactly the cadence they chose, never both. Per-post
  stays the default; the digest is opt-in like the reader schema.
- **Admin newsletter management**: the guest newsletter had
  no operator surface — an admin could not see who was subscribed, how many were
  confirmed vs pending, or remove an address. The admin section now lists every
  subscriber (email, confirmed/pending chip, subscription date) with a status
  filter, case-insensitive email search, pagination, and a per-row remove action
  (row + token gone, so a subsequently posted unsubscribe token is a 404 —
  indistinguishable from never-subscribed, no oracle). A newsletter with no
  management loop cannot serve an address someone else subscribed, a dead
  mailbox, or a subscriber who asked to be removed and lost their token — this
  page closes that loop.
- **Guest email newsletter**: the blog's entire email surface (weekly
  digest, per-event emails, guest reply emails) was gated behind a reader
  account or a comment, so an anonymous visitor who just wanted "email me new
  posts" had no on-ramp other than RSS (a tool for technical readers). A
  footer form is now that on-ramp: any visitor enters an email address, gets a
  double opt-in confirmation link (the address receives NOTHING until it is
  clicked), and a confirmed subscriber is emailed once per new published post —
  deep-linked to the post, carrying a working per-subscriber unsubscribe link,
  in the site's configured language. The email is never an existence oracle
  (subscribe always answers with the same generic message, mirroring reader
  register), confirm/unsubscribe are idempotent with an unknown token 404
  (mirroring reply-notify), scheduled posts that cross publish_at surface the
  same exactly-once email via the fire-on-read sweep, and a mail failure never
  breaks the publish that triggered it (best effort, fail-closed without SMTP).
- **Server-trail "Continue reading" on the home page**: the home
  Continue-reading row was a purely device-local localStorage trail — a signed-in
  reader on a new device saw an empty row even though the server-side reading
  trail held exactly what they left. The row now sources a signed-in reader's
  posts with a saved resume position from the server (newest-first), each link
  opening the post at the restored spot, so continue-reading works across
  devices exactly where the resume trail lives. The server trail wins over the
  device-local row; guests keep the lightweight local trail unchanged.
- **Cross-device resume reading**: the resume position was an
  absolute pixel offset saved against one device's layout — a reader who left
  off at 900px on a desktop returns and instantly finds themselves "900px" is
  a different place on their phone. The post page now also saves the position
  as a 0..1 fraction of the scrollable document height (`scroll_fraction`,
  alongside `scroll_position`) and prefers it on restore, converting it for
  the current viewport — so a phone→desktop (or any size) continuation lands
  at the same spot. Pre-feature rows keep working via the pixel fallback, and
  the back-to-top clear wipes both values.
- **Scheduled-post sweep on every surface**: the fire-on-read
  announcement for crossed scheduled posts covered the post list,
  post detail, and sitewide feeds — but other surfaces that show a just-live
  post (`/follows`, the follower's own aggregate feed; search; category/series
  feeds; the sitemap) did not trigger it, so a follower who watches `/follows`
  could see the post appear with no push/inbox/email. Every such surface now
  fires the same exactly-once fan-out, so no follower loses the notification
  no matter where they look.
- **Site-language guest & recovery emails**: the reader-side emails
  were localized per reader, but the sender-side ones were
  still hardcoded Chinese — the guest reply email (a visitor with no account
  got 有人回复了你的评论) and the password reset email (a bilingual subject with
  a fully Chinese body, and a hardcoded "X-Blog" instead of the site's name).
  Both now render in the site's configured language (`SITE_LANGUAGE`, default
  zh preserves the existing copy) and the reset email uses the configured
  `SITE_TITLE` — an English-configured site now sends English, correctly-named
  guest and recovery emails everywhere.
- **Reader-language reply/thread/mention copy**: the reader-locale
  story covered only new-post notifications — an English reader got
  an English "New post" email while the reply / followed-thread / @-mention
  rows and emails stayed hardcoded Chinese. The remaining kinds are now
  localized per reader too: an English reader gets "Someone replied to your
  comment", "New comment in a thread you follow", and "You were mentioned in a
  comment" (with the commenter's label) inbox rows and emails the moment they
  switch, in the same batch as a Chinese reader keeping 有人回复了你的评论 /
  你订阅的讨论有新评论 / 有人在评论中提到了你. Browser-push payloads stay the
  operator-global copy (a single payload can't vary per reader browser).
- **Reader-language notification copy**: notification copy was
  hardcoded Chinese for every reader — durable inbox titles (系列更新 /
  新文章发布 / 《…》), the per-event email Subject + body, and the weekly digest
  were all zh regardless of the reader's UI language or the site's. A signed-in
  reader's language switcher now persists their locale (new `PUT
  /api/reader/me/locale`), and the fan-out renders each reader's copy in their
  language: an English reader gets English "New post" / "Series update" inbox
  rows, emails, and digest from the moment they switch, while a reader who
  never switches (or any existing reader) keeps the zh copy unchanged — the
  locale column is additive and NULL reads as the site default.
- **Scheduled posts notify followers when they go live**: a post
  written as published-but-future `publish_at` is a first-class editorial-calendar
  affordance, but the new-post fan-out only ran at WRITE time when the post was
  already visible — so the moment the clock crossed `publish_at` and the post
  became public, nobody got a push, durable inbox row, or email for it (there is
  no background scheduler to notice the crossing). A new fire-on-read sweep
  (`crud.maybe_notify_due_scheduled_posts`) announces every crossed-but-unannounced
  post exactly once, on the first public read that surfaces it (post list, post
  detail, RSS/Atom feeds — an external feed poller is the most reliable trigger);
  the same durable `new_post_notified_at` stamp is set by the write-time paths
  (create/update/restore/admin editor), so a post can never be notified twice.
  Exactly-once even under concurrent workers, and retroactive: a scheduled post
  that already crossed before this shipped is announced on its next public read.
- **Complete reader data export**: `GET /api/reader/me/export` is the
  GDPR-style "download my data" bundle, but it shipped only
  account/bookmarks/comments/history — a reader couldn't recover their follows,
  notification preferences, inbox history, or device registrations. The bundle
  now adds `follows` (categories/tags/series with their notify flags),
  `notification_prefs`, `notifications` (the durable inbox rows), and
  `push_subscriptions` (endpoints + created_at — never the cryptographic keys).
  Cross-reader data and draft/scheduled-post leakage invariants unchanged;
  contract tests cover a fully-populated reader through the real API.
- **Guest commenter reply-email**: the comment form REQUIRES an
  anonymous commenter to leave an email, and that email was stored on the
  comment row but never used — the reply-notify guard was
  `parent.reader_id is not None`, so a reply to an anonymous comment notified
  nobody, in every channel. A guest who ticks the new "email me when someone
  replies" consent (default off) now receives one email when a reply to their
  comment is approved, deep-linking to the exact reply and carrying a
  per-comment unsubscribe link; a guest who never opted in (or later
  unsubscribed) is never emailed, and approval still succeeds when SMTP is
  unconfigured (best effort, like every other notification path). Additive —
  `reply_notify_email` + `reply_notify_token` on `comments` — with a
  public `POST /api/comments/reply-notify/unsubscribe` (idempotent; unknown
  token 404; the landing page tells a spent/unknown link apart from a network
  outage, so the holder of a still-valid token isn't told their link is dead)
  and a `/comment-reply-unsubscribe?token=` landing page. Backend contract
  tests (opt-in email fires on approval with deep link + token; no consent /
  no email / reader-parent → reader fan-out only; self-reply skip; unsubscribe
  stops later mail; unknown token 404; unconfigured SMTP no-op; token/consent
  never on the public thread list), CommentForm checkbox unit tests, the
  unsubscribe page test, and an e2e journey through the SMTP sink.
- **Email copy of @-mentions**: the @-mention fan-out only
  reached the durable inbox and the browser push, so a reader who relies on the
  opt-in email channel never heard about the single most personal
  notification — being called out by name. Mention dispatch now also sends the
  email when the reader opted into the new per-kind `email_mention` preference
  (off by default like the other email kinds), gated independently of the
  in-app mention toggle (a reader can mute the inbox row and still get the
  email, or vice versa); the email carries the same title/body/deep link as the
  inbox row. Additive `email_mention` column on `reader_notification_prefs`
  . Backend contract tests (email off by default but inbox still
  lands; email on sends to the registered address; email survives an in-app
  mention opt-out; pref toggle round-trip; prefs surface exposes the new kind)
    - a frontend page test for the new preferences row.
- **@-mention autocomplete**: an approved comment could @-mention a
  reader, but the commenter had to type the exact display name from
  memory — zero discovery, so the capability was near-unusable in practice.
  Typing `@` in the comment box now opens a suggestion list of active readers
  whose display name matches what follows (prefix matches ranked first,
  substring after, bounded to 8 results), served by a new public
  `GET /api/readers/suggest` returning only id + display name + avatar (never
  the email). Arrow/Enter/Escape and click all work; picking a suggestion
  inserts `@<display name>` at the caret so the submitted comment really
  mentions that reader. Backend contract tests (substring + prefix ranking,
  LIKE wildcard escaping, inactive/nameless readers excluded, bounded results,
  no email/PII), CommentForm picker unit tests (open/move/insert/escape/no-
  results), and an e2e (type `@pick` → picker → pick → submit → approve → the
  named reader's inbox gains the mention row). No DDL.
- **@-mention notifications**: when an approved comment names a
  reader's display name (e.g. `@Riki`), that reader now gets an inbox
  notification deep-linking to the exact comment. Before this there was no way
  to call a specific person into a discussion — you could only reply to a
  comment or hope a reader followed the thread/category. The fan-out runs at
  moderation time (a pending comment notifies nobody), skips the commenter
  themselves, respects the reader's per-kind opt-out, and matches names at word
  boundaries (`@Riki` never notifies a reader named `Ri`). The new kind is
  `mention`: an opt-out inbox/`@`-mention preference on by default like the
  other in-app kinds (consistent with), backed by an additive
  `mention` column on `reader_notification_prefs` (DDL-preserving; the
  `ReaderNotification.kind` field is a `String`, so the new kind needs no
  notification-table DDL). Backend contract tests (dispatch, self-mention skip,
  disabled preference, deactivated reader, boundary matching, batched scan),
  frontend page tests (kind label + preference toggle), and an e2e journey (a
  guest comment `@<name>` → admin approve → the named reader's inbox shows the
  `mention` row and its `#comment-<id>` link lands).
- **Sitemap completeness: series + every post, no silent cap**: the
  sitemap omitted series entirely — `/series/[slug]` pages are indexable but
  were unreachable-by-sitemap — and fetched posts with a hard `limit=1000` and
  no pagination, so a blog past 1000 published posts silently lost every older
  post from the sitemap (and thus from search). `sitemap.xml` now page-walks
  ALL published posts (one page per fetch, bounded memory, no cap) and emits a
  `/series/{slug}` entry for every series; creating a series now busts the
  rendered sitemap cache immediately instead of waiting out the TTL. Backend
  contract tests (pagination loop exercised with a paged stub; series entries)
  and an e2e fetching the sitemap through the Nuxt origin after creating a
  series. No DDL.
- **Reader-local reading streak & heatmap**: the `/history` reading
  streak and 52-week activity heatmap used to bucket every read in UTC while
  rendering in the browser's local time, so for any reader outside UTC the
  streak credited the wrong calendar day and the heatmap tooltips / "today"
  column disagreed with the reader's own calendar (an evening read could be
  booked to the next UTC day, and the tooltip showed one local day earlier). The
  stats fetch now declares the browser's IANA timezone and the backend buckets
  reads (and anchors the streak + heatmap window) to the reader's local calendar
  day; the heatmap labels then read those already-local dates as-is instead of
  re-shifting them by the browser offset. Backend contract tests (bucket shift
  across the date line, 422 on an unknown timezone, local-today anchoring),
  frontend tests, and a timezone-pinned Playwright journey that forces the local
  date to differ from UTC (UTC−1) — the today cell's tooltip must show the local
  day and never the UTC-only label; a reverted UTC-only implementation fails it
  deterministically. No DDL; the backend image now pins `tzdata` so IANA zone
  resolution is reliable in production (a missing zone would otherwise reject
  every stats request once the page always declares a timezone).
- **Delete individual notifications**: the reader notification
  inbox is durable but had no prune path — mark read / mark-all-read
  only clear the badge, so consumed rows accumulated forever for a reader
  following several series/categories. A signed-in reader can now delete any
  single notification from `/notifications` (a per-row trash button beside
  mark-read), and the row leaves the list with an unread-count drop if it was
  still unread. New `DELETE /api/reader/me/notifications/{id}` (reader_id-
  scoped like every reader table: an unknown or another reader's id is a 404,
  never a cross-reader delete). Backend contract tests (delete, isolation,
  404, oversized-id 422), frontend page tests (row removed, failure keeps the
  row, badge stays truthful), and a Playwright e2e journey (seed two rows,
  API-delete one, UI-delete the survivor to empty state).
- **Comment-image lightbox**: clicking an image inside a comment
  opens the same fullscreen viewer that post images use — full
  resolution, Escape/backdrop/close to dismiss, arrow keys browse THAT
  comment's images (its body plus nested replies), focus returns to the
  trigger. The comment body previously rendered markdown images as plain,
  column-width, un-scrutinizable `<img>` (same marked+sanitizer pipeline as
  posts, but no viewer); a commenter pasting a screenshot/diagram had no way
  to zoom. Click delegation on the comment list collects only loadable
  http(s)/relative srcs through the same `sanitizeUrl` safety filter, so a
  `javascript:`/`data:` src can never open the viewer. New unit coverage
  (click opens, dangerous src excluded) and Playwright e2e journeys in
  `comment-lightbox.spec.ts`.
- **Comment live preview**: the comment form advertises
  sanitized-Markdown rendering and every comment waits in the
  moderation queue, but a commenter had no way to see their draft
  render before submitting — a malformed markup draft would burn an approval
  cycle with zero feedback. The form now has a Write/Preview toggle: the
  Preview tab renders the draft through the exact `commentMarkdownToHtml`
  pipeline the comment list ships (same sanitizer, same lazy highlight.js for
  fenced code), so "what you see here" IS "what gets posted". A successful
  submit returns to a clean Write tab; empty drafts show a hint instead of a
  blank box. Net-additive frontend slice (no backend/DDL), with unit tests
  (rendering, XSS-inert preview, draft preserved on toggle, submit-reset) and
  Playwright e2e (markdown render + script/event-handler payloads never reach
  the DOM) and zh/en i18n.
- **Markdown image lightbox**: clicking any image inside a post
  opens it at full resolution in a dark fullscreen viewer — Escape, a backdrop
  click or the close button dismisses it, arrow keys (or on-screen arrows)
  browse the post's images with wrap-around and an "n / total" counter, and
  keyboard focus returns to the image that opened the viewer. Markdown image
  syntax (`![alt](src)`, the way posts are authored) is now extracted into the
  same lazy-loaded segment pipeline as HTML `<img>` tags (it previously sailed
  past the segmenter into a plain inline `<img>`, missing lazy-loading and
  ever reaching a viewer); a `javascript:`/`data:` image src is sanitised out
  of the viewer set so it can never open. The `cursor-zoom-in` affordance,
  removed years ago for promising a viewer that didn't exist, is truthful
  again. New `MarkdownLightbox.vue` (Teleport overlay with focus management
  and body-scroll lock) wired into `MarkdownContent.vue`, plus component,
  composable and Playwright e2e coverage and zh/en i18n.
- **Reader avatars**: a reader can now set a profile picture from
  `/account` (upload or remove), completing the reader-identity surface that
  reader profiles opened. The avatar renders on the public
  `/readers/{id}` profile page and beside the verified reader's name on every
  comment they leave; readers without a picture keep the initial-letter
  placeholder. New `POST /api/reader/me/avatar` (multipart, reusing the media
  uploader's defense-in-depth image validation — content-type whitelist, size
  cap, magic bytes, full Pillow decode, never-larger re-encode) and
  `DELETE /api/reader/me/avatar`, an additive `reader_accounts.avatar_url`
  column (DDL-preserving), and avatar_url threaded through the reader
  profile, public profile and comment-reader schemas. Backend contract tests,
  frontend page/component tests, Playwright e2e and zh/en i18n.
- **Public reader profiles**: a commenter's verified display name is
  now a clickable identity — on a post, an approved signed-in reader's name
  links to `/readers/{id}`, a public (no sign-in) profile page with their
  display name, join date and approved comments on publicly-visible posts,
  paginated. Anonymous commenters stay under their typed nickname; an unknown
  reader id renders a "reader not found" state instead of an empty page. The
  comment-list link keys off the reader identity (not the nickname, which the
  backend stamps with the display name) so it renders for every verified
  commenter. New `GET /api/readers/{id}` route (profile + comment list, no
  email/last-login PII) + backend tests, page + component tests, Playwright
  e2e and zh/en i18n.
- **Dedicated follows-feed page**: a new `/follows` page for signed-in
  readers showing every new post from their followed categories, series and
  tags, paged beyond the 12-post home cap. The follows-feed endpoint
  (`GET /api/reader/me/follows-feed`) is now a paginated `{items, pagination}`
  envelope, the home "Latest from your follows" row gains a "View all" link
  into it, and a stale/expired session drops the reader back to sign-in like
  the notifications inbox. Backend contract tests (incl. page/total/total_pages
  and out-of-range clamps) + frontend page tests + Playwright e2e + zh/en i18n.
- **In-place series-follow**: the post page's in-series nav box gains
  a follow control for signed-in readers — follow/unfollow the current series
  and toggle new-part notifications right where they were reading part N,
  instead of having to leave the post for the `/series/[slug]` page. Mirrors
  the in-place tag-follow on the post footer; the follow persists to
  the account page's Followed-series section.
- **Reading density**: post pages gain an A−/A+ body-text scale
  (three sizes) remembered per device across page loads — long-form reading
  comfort with no account required.
- **Per-post reading trend**: the admin post editor shows a 30-day
  view sparkline for the open post (`GET /api/admin/stats/views/posts/{id}`) so
  the author sees whether a post is gaining or decaying readership at a glance.
- **Reader password recovery**: a reader who forgot their password can
  request a single-use email reset link at `/forgot-password` and redeem it at
  `/reset-password` (new password → all sessions revoked → auto-login). The
  request endpoint is deliberately not an account-existence oracle, and the
  reset token carries its own JWT audience so it can never be replayed as a
  reader or admin credential. Backend endpoints
  `POST /api/reader/password-reset/{request,confirm}` + tests; frontend
  `/forgot-password` and `/reset-password` pages + zh/en i18n + tests.
- ✨ **the bare search page remembers recent queries** — `/search` opened as a blank prompt, so a
  returning reader retyped the same terms. Submitted terms are now kept device-locally
  (`localStorage` key `xblog.search.recent`: newest first, case-insensitively deduped, capped at 5)
  and shown as chips under the prompt; clicking one re-runs it, and one click clears the list.
  Search history never leaves the browser.
- ✨ **the search landing has a visible Search button** — the prompt read "Enter keywords to start
  searching" while the only way to submit was the keyboard's Enter key, easy to miss on phones. The
  input now sits beside a `Search` button (still fits at 320px), and the recent-list `Clear` control
  grew to a 24px tap target.
- ✨ **articles carry a breadcrumb trail for search engines** — post pages emitted only the
  `BlogPosting` JSON-LD, so results showed a bare URL. They now also emit a `BreadcrumbList`
  (Home › Category › Article, using the reader's localized Home label), with the category crumb
  linking to `/categories?category_id=…`.
- ✨ **phones get a one-tap search shortcut** — the search box only lived inside the hamburger
  panel, so searching from a phone took a menu open plus a tap. A search icon now sits beside the
  menu button in the mobile header and lands on `/search` directly.
- ✨ **the results page gets the same visible search button** — the landing page had one, but
  refining a query on `/search?q=…` was Enter-only; phones could not see a way to resubmit.
- ⌨️ **⌘K / Ctrl+K opens search** — the docs-site convention, alongside the existing `/` shortcut.
- 🕘 **articles show when they were last revised** — a post edited more than a day after publishing
  now carries an "Updated …" line beside its publish date, so readers can judge freshness; same-day
  typo fixes stay quiet.

### Changed

- 🧪 **more invariants are executable** — properties now cover tied-timestamp pagination, slug-redirect acyclicity, and history-import idempotency; exhaustive BFS models prove the heading-id and redirect algorithms and retain their pre-fix counterexamples.
- 🧪 **bug classes have executable properties** — a Hypothesis suite covers
  public visibility, exact CJK search, multi-term intersection, pagination
  partitioning, LIKE metacharacters, feed XSS safety, trusted-proxy keys and
  one-time recovery codes; finite-state BFS/Z3 models prove the cache-version,
  version-read and recovery-CAS protocols and retain the pre-fix
  counterexamples.
- 🧩 **legacy numeric-id reads announce their alias** — `/api/posts/{id}` still
  serves the same payload as the slug URL, but now carries `X-API-Version`,
  `Deprecation: true` and a canonical slug `Link`; no client breaks.
- 🛡 **PRs build and scan the images** — the Docker build job now runs on pull
  requests too, and CI validates `docker-compose.yml` with `docker compose
  config` before merging.
- 🧪 **e2e can start from zero** — `just e2e-fresh` runs the full suite against
  a throwaway SQLite database, so a long-lived dev database cannot make tests
  order-dependent.
- 🛡 **the edge proxy is Caddy** — the shipped nginx config is replaced by
  `infra/caddy/Caddyfile` carrying the same 6 MB body cap, static-upload
  serving, blocked API docs, per-route timeouts and security headers; nginx's
  one-minute SSR micro-cache has no Caddy core equivalent and is dropped.
- 🚀 **the toolchain runs on Node 26** — CI and the frontend image share
  node 26.13.1 on Alpine 3.24; the image installs pnpm from npm because
  corepack left the Node distribution in v25, and `Test` now builds both
  images (without pushing) so a broken Dockerfile fails before `Deploy`.
- ⚡ **the frontend toolchain is Vite+ end to end** — dependency versions live
  in a single `catalog:` block, tests import the harness from `vite-plus/test`,
  and formatting plus linting run as one `vp check` in the gate.
- 🧭 **the primary menu is a named landmark** — the desktop content nav now
  carries `aria-label="主导航"`, so a screen reader's landmark list says which
  navigation it is instead of an unnamed "navigation".
- 🖼 **shared previews describe their image** — `og:image:alt` now carries the
  page title (Twitter already did), so link previews that read alt text out
  have something meaningful to say.
- 🧭 **the table of contents follows the reader** — each TOC link carries
  `aria-current="location"` while its heading is on screen, and choosing a
  section hands DOM focus to that heading (mobile sheet included) so screen
  readers land on the text instead of staying in the navigation; following a
  heading's own permalink does the same. The desktop list is also a labelled
  landmark.
- 🔗 **shared links carry the site name** — every page now emits
  `og:site_name`, so link previews label the source instead of showing a bare
  title.
- 🗂 **discussion cards match the other reading lists** — the global comment
  feed sat directly on the page background with only a hairline border; it now
  uses the same raised surface and dark-mode fill as search and archive rows.
- 🧭 **the home sidebar counts what the archive holds** — its stats card
  repeated the hero's views and likes verbatim; it now lists posts, categories,
  tags and comments, so the two summaries complement each other.
- 🎴 **series cards lead with a badge and share the card surface** — the series index still used a
  flat hairline box; each card now carries a blue layers badge, a white/gray-900 raised surface and
  the same hover lift as category cards, so the two browse indexes read as one family.
- 🌗 **archive, tag and category post lists share the search card surface** — their filtered result
  rows still used a light-only `gray-100` outline with unthemed excerpts and metadata; they now match
  the raised white/gray-900 card, border and text tones used everywhere else.
- 🌗 **search results read as cards in both themes** — the post, comment and combined result rows
  were a bare `gray-100` outline without dark variants; they now use the same raised surface
  (`bg-white dark:bg-gray-900`, `border-gray-200 dark:border-gray-800`) as the rest of the site,
  with dark snippets, metadata and pagination buttons.
- 🎨 **category cards carry a folder badge** — each card in the categories grid now leads with a tinted
  folder icon, so a sparse grid reads as a deliberate list of sections instead of four empty boxes with
  a distant arrow.
- ✨ **hero stats use an even 2×2 grid on phones** — the four totals used to wrap as three-plus-one
  under the hero, leaving 总评论数 orphaned on its own row. Below `sm` they now sit in two even
  columns, four across above, and the stats-failure notice spans the full width.
- 🧹 **home feed page-turn uses the shared `scrollToPageTop()` helper** — the one page that
  established the smooth-scroll-to-top convention still called raw `window.scrollTo` on page turn
  while every sibling paginated page used the shared helper; now consistent + SSR-safe.
- 🧹 **/highlights uses the shared smooth-scroll helper** — the paginated page
  called a raw `window.scrollTo({ top: 0 })` on page turn while every sibling
  paginated page (archive/follows/search/category) uses the shared
  `scrollToPageTop()` helper — same jump, but consistent and SSR-no-op safe.
- 🧹 **drop dead `or 0` in three count queries** — `list_reader_history`,
  `list_reader_in_progress`, and the admin comment-activity stats each had a
  double `scalar() or 0 or 0` where the second default was unreachable dead
  code; the redundant `or 0` is removed (no behavior change).
- 🧪 **frontend unit suite persists transformed modules** — `fsModuleCache: true`
  caches the module graph across `vp test` runs (transform phase dropped from
  ~65% to ~26% of tracked time); added `Icon.spec.ts` covering offline render
  and updated the CSP spec to assert the iconify CDNs are no longer whitelisted.
- 🔧 **Perf benchmark scripts honor `DATABASE_URL`** — `seed_perf_db.py`
  and `bench_perf_db.py` document running via `DATABASE_URL=...`, but both
  hardcoded the dev-PostgreSQL URL, so a documented invocation on another host
  silently benchmarked the wrong database. `DATABASE_URL` now overrides the
  target when set (the seed derives its database-creating maintenance
  connection from the same host/credentials); the dev defaults are unchanged.
- 🧹 **Backend lint-gate regression fixed** — the CJK search test's
  DBAPI event-listener callback tripped ruff `ARG001` (unused args) and
  reddened `ruff check`; the unused arguments are now underscore-prefixed per
  the repo convention. The CJK/trgm validated-negative decision
  itself was correct.
- 🧹 **E2E TOTP helper no longer uses non-null assertions** — the
  RFC 4226 dynamic truncation in `e2e/reader-2fa.spec.ts` extracted bytes with
  four `h[off]!` assertions; `Buffer.readUInt32BE(off)` expresses the same
  4-byte big-endian read (`& 0x7fffffff` clears the sign bit) and bounds-checks
  the offset, so a bad index throws instead of silently yielding 0. Verified
  behavior-identical over 10k random counters; `pnpm lint` is now fully clean.
- 🔑 **Admin auth fields get proper autocomplete** — the admin-login
  password, the change-password form's current/new/confirm fields, and the
  readonly current-email display in the account email-change form had no
  `autocomplete` attribute, so browsers and password managers could not
  classify them — admin logins never offered the saved credential and
  change-password offered no new-password generation (a usage gap the
  reader-side forms already solved). `current-password`/`new-password` now
  match, and the readonly display is `autocomplete="off"`. A full scan
  confirms all 21 email/password inputs across the app carry a correct value.
- 🧪 **admin-categories delete e2e asserts final state, not a count delta** —
  the delete test derived a live row count then asserted `toHaveCount(count-1)`,
  racing the delete re-render under serial-suite load (the flakiest member of
  the e2e-flaky trio in issue #54 — passed only on retry #1). Rewritten: create
  a uniquely-named category via the API, scope the row to the list container,
  delete it, and assert the final state (the named row leaves the DOM), with
  idempotent cleanup if the UI delete failed. Final-state assertions are immune
  to the count race.
- 🗄️ **PG-parity suite no longer collides on the shared database** —
  running the PG-gated tests against a real PostgreSQL under `-n` exposed two
  parallel-isolation defects SQLite had been hiding. (1) The weekly-digest job's
  Postgres advisory lock is **database-scoped**, but all xdist workers used one
  fixed key: the lock-contention test in one worker made every *other* worker's
  digest send return `reason="locked"`, failing 4+ tests that each passed in
  isolation. The lock key is now worker-salted under `TEST_DATABASE_URL`
  (production keeps the stable base key). (2) The digest and CJK PG
  verification tests did `create_all`/`drop_all` on the shared database's
  **public schema**, so two workers racing wiped each other's tables ("table
  comments does not exist") and touched the operator's real data on a shared
  dev PG; a new `pg_scratch_engine` fixture gives each worker its own
  `xblog_pgscratch_{worker}` schema. Verified vs the dev PG (10.112.9.49): the
  digest+pgconn+cjk mix is now deterministically green (53 passed ×4 runs);
  SQLite path unaffected.
- 🛠️ **Consistent long-form dates site-wide**: the same post's date showed as bare `9/22/2026` on some (ambiguous) pages and `September 22, 2026` on others; every public page, search result, reader profile, and the admin dashboard now render the canonical long form through one `formatPostDate` helper.
- 🧭 **Compact top nav with a "My" avatar menu**: the signed-in
  header had grown to 14 flat links plus search, push, language and theme — it
  needed 1400px+ in English (hidden-scrollbar overflow at xl) and its width
  jumped when a reader signed in. Every reader-personal link (bookmarks,
  history, my comments, liked, follows, notifications, account) now lives in a
  single "我的" avatar dropdown: a mini profile header (→ /account), a public
  profile link (→ /readers/{id}), the unread badge on the avatar itself, and
  sign-out — with the same keyboard/outside-click contract as the language
  switcher. Signing in now just swaps the Sign-in button for the avatar, so the
  bar width is constant across auth states; the mobile panel shows the same
  links in an always-expanded "我的" section. The old "authOnly links must be
  appended last (SSR node reuse)" constraint collapses to a single trailing
  avatar node, and the redundant flat /search link is gone — HeaderSearch is
  ever-present. 2347 frontend unit tests, typecheck and lint all green; the
  my-comments e2e now drives the avatar menu (history, a guest journey,
  navigates directly).
- Deploy fix: pin the frontend Docker build to `node:24.20.0-alpine3.24` — the
  previously pinned `node:24.8.1-alpine3.20` was pruned from Docker Hub, so
  `Build and push frontend` failed in the Deploy workflow.
- 🛠️ **SEO hardening (rounds 397)**: filtered/paginated views canonicalize to
  the content-bearing URL (a `/?category_id=X` or `/tags?tag_id=Y&page=2` link
  is its own page, never the contentless index stub), **indexable feeds emit
  `<link rel=prev|next>`** on multi-page sets, and **`og:locale` + default
  keywords follow the UI language** (an English reader's share preview no
  longer advertises Simplified Chinese). Wired into home, archive, tags,
  categories, discussion, search, comments, pages, series and reader profiles.
- ✨ **tag cloud leads with what readers actually write about** — tags rendered in creation order
  behind identical gradient pills with a `(0)` suffix, so one-off tags looked as important as
  Python. The cloud now sorts by post count (name order on ties), shows the count in a compact
  badge, and mutes tags with no posts.
- ✨ **categories are a browsable grid, not a pill row** — the index was four gradient pills in
  creation order, with the post count as a grey `(n)`. Each category is now a card showing its
  name and "N posts", the grid sorts by post count (name order on ties), and the loading skeleton
  matches the card shape.
- ✨ **the archive reads as a timeline** — months were solid gradient pills with the post count in
  parentheses, so the busiest month looked the same as the quietest. Each month is now a row with a
  bar scaled to the busiest month, the count right-aligned, and the year's total beside its heading.
- ✨ **series show their reading budget** — the detail header listed the episode count but not how
  long the series takes. The header now sums the per-episode estimates ("共约 3 分钟") and each
  episode shows its own reading time next to its views.

### Fixed

- 🔗 **reused slugs cannot leave redirect chains** — re-slugging an entity onto a previously used slug now drops the stale redirect for that slug, so old links resolve in one hop instead of chaining through a live URL.
- 🪪 **heading anchors never collide** — a literal `x-1` heading no longer reuses the `x-1` id generated for the second `x`; every heading in a document gets a distinct anchor.
- 📡 **feeds stay parseable with any post text** — XML-1.0-invalid characters (most C0 controls, lone surrogates, U+FFFE/U+FFFF) are replaced with U+FFFD before escaping/CDATA, so one such character can no longer invalidate the whole RSS or Atom document.
- 🔔 **comment approval fans out once** — the `notified_at` stamp is claimed with a conditional UPDATE, so a moderator approval racing a verified-reader auto-approval cannot send duplicate reply, thread, mention, follower or guest emails/pushes.
- 🚩 **a concurrent duplicate flag is reported as a duplicate** — losing the unique `(comment, source)` race now returns `is_new=False` (200) instead of claiming a new flag (201); the distinct-source count is unchanged.
- 🔎 **short ASCII searches match on PostgreSQL too** — a query that
  `plainto_tsquery` reduces to an empty tsquery (a stopword like `the`, or a
  single letter) matched nothing on PostgreSQL while SQLite found the literal
  substring. The search now checks `numnode()` and falls back to the same
  substring path, so both dialects return the same set.
- 🛡 **a cache fill cannot resurrect pre-write data** — fills capture the
  namespace token before the database read and are rejected if an invalidation
  bumped it; an in-flight L2 version read can no longer overwrite a newer local
  bump with the older token.
- 🔗 **a renamed slug keeps its redirect** — the soft-404 guard added for
  detail pages answered 404 before the slug redirect could set its 301, so
  posts, pages and series whose slug had changed stopped reaching their
  canonical URL; the guard now yields to a redirect.
- 🔗 **shared comment links land on the comment** — opening a comment permalink
  (or a reply notification) now highlights the target comment and moves focus
  into it, so a long thread makes clear which reply the link means and screen
  readers start at its text.
- 🔢 **single items read naturally in English** — header search results, comment
  likes, sidebar views, series views, and the bookmark/like/follow/comment
  counters now use a singular form at count 1 instead of "1 posts".
- 🛡 **blank detail slugs and non-positive ids answer 404** — `/series/%20`,
  `/pages/%20` and `/posts/%20` requested their list endpoints, handing detail
  pages the wrong shape (the post page crashed SSR reading `post.tags`);
  `/authors/-1` and `/readers/0` were forwarded to APIs requiring ids ≥ 1 and
  showed retries that could never succeed. All now skip the request and render
  not-found.
- 🏷 **non-positive taxonomy ids fall back to the index** — `/tags?tag_id=-1`
  and `/categories?category_id=-1` were forwarded to an API that requires ids
  ≥ 1, so the page showed a dead Retry; both now treat them as no selection.
- 🧹 **malformed search filters no longer dead-end** — a shared link with an
  unknown `sort` or an unparsable `date_from`/`date_to` fell through to the API
  and 422'd into a dead Retry; both are now validated against the backend's
  accepted shapes and fall back to the defaults.
- 🔍 **a space-only search link lands on the prompt** — `/search?q=%20`
  rendered an empty results view and could fire a 422; the query is trimmed
  before the landing/results split, so it now shows the prompt with no request.
- 🌙 **login helper links stay readable on dark cards** — the forgot-password,
  2FA-back and back-to-bookmarks links were `text-gray-500` without a dark
  variant; they now add `dark:text-gray-400`.
- 🔎 **the sitemap stops advertising the noindex search page** — `/search` sends
  `noindex, follow`, yet the sitemap listed it; the entry is gone so crawlers do
  not spend budget on a URL they are told to drop.
- 🌙 **home metadata stays readable in dark mode** — trending counts, card
  category/author lines, series progress and the home empty/error states used
  `text-gray-500` without a dark variant (about 4.2:1 on the dark surface);
  they now add `dark:text-gray-400`.
- 👁 **quiet labels stay readable across browse pages** — sidebar group headings,
  the archive year total, series card and episode meta, empty taxonomy notes and
  the comment report action also used `text-gray-400` on white; they now use
  `text-gray-500` in light mode and `dark:text-gray-400`.
- 👁 **article metadata clears WCAG AA in light mode** — reading time, view
  count, publish/update dates and related-post meta used `text-gray-400`
  (≈2.6:1 on white at 12–14px); they now use `text-gray-500` in light mode and
  keep `dark:text-gray-400`.
- 📐 **the 404 numeral fits small phones** — the oversized "404" was 10rem wide
  even at 320px and pushed the document 7px past the viewport; it now starts at
  7rem and still scales up on larger screens. The mobile overflow guard covers
  the catch-all route too.
- 🧭 **not-found pages lead with a real heading** — the 404 states for missing
  posts, series, pages, authors and unknown routes now use an `<h1>`, so the
  page outline and screen-reader heading navigation reach the message instead
  of skipping to nothing (or to a lone `h2`).
- 🔢 **English counts agree with their number** — a numeric `count` now selects
  a `_one` string at 1, so single views, likes, posts, articles, tags and
  categories read "1 view"/"1 post" instead of "1 views"/"1 posts"; Chinese
  keeps its number-neutral wording.
- 🗓 **archive month names follow the active language** — the formatter compared
  the locale *ref* itself with `"zh"` instead of its value, so the Chinese
  archive still listed "October"/"September"; it now shows 十月/九月.
- 🏷 **counts announce what they count** — archive month rows and tag-cloud
  pills expose an accessible name ("十月 · 共 12 篇文章",
  "Python · 共 11 篇文章") instead of a bare number next to the link.
- ✍️ **utility pages stop claiming success before a token works** — the
  follow-confirm, follow-unsubscribe and reply-unsubscribe pages keep a neutral
  heading until their token actually succeeds, so an expired or unknown link no
  longer reads "已订阅该讨论" / "已取消订阅" directly above the line saying the
  link is invalid or already used.
- 🖼 **the generated cover no longer repeats the title to screen readers** — the
  algorithmic cover embeds the H1 text and carried it as its `alt`, so assistive
  tech announced every article title twice; it is now marked decorative.
- 👤 **avatars no longer echo the adjacent name** — every avatar that sits next
  to a display name (byline, card, author header, directory, reader profile,
  comment row) is now decorative instead of repeating the same name to assistive
  tech (comment avatars previously even announced "avatar").
- 📡 **feeds describe the blog with the stack it actually runs** — the default site
  description still said "Next.js", which reached every RSS and Atom channel because no
  site-settings row overrides it. It now names Nuxt.
- 🧭 **a visitor's reading trail no longer leaks into other visitors' pages** — the
  recently-viewed store is a module singleton, and article pages recorded into it during
  server rendering, so the home page could show the last post *someone else* had opened
  and the browser then hit a hydration node mismatch. Recording is now client-only and the
  local continue-reading row appears after mount.
- ♿ **the active header link now announces itself** — the desktop and mobile navs only tinted the
  current section; they also set `aria-current="page"`, so a screen reader hears which page the
  navigation entry points at.
- 🌗 **pagination buttons keep their border in dark mode** — the archive, tag, category, discussion
  and follows pagers used a bare `border` that disappeared on a dark page and a light-only hover fill;
  they now carry a `gray-700` border and `gray-800` hover, matching the search pager.
- 🌙 **loading skeletons stay legible in dark mode** — the archive, tags, categories and search
  placeholders used a light `gray-100` block that flashed near-white on a dark page; they now pair it
  with `dark:bg-gray-800`.
- 🐛 **series cards/detail say "N posts", not "N series"** — `series/index.vue` and
  `series/[slug].vue` passed each series' `post_count` to `series.countLabel` ("{count} series in
  total"), so one series holding 3 posts advertised "3 series in total". Both now use the new
  `series.postsCount` string (the page-level total still uses `countLabel`).
- 🐛 **wide tables scroll inside their own rounded frame instead of widening the page** — GFM tables
  were emitted as bare `<table>` elements, so a table wider than the prose column forced the whole
  article (and everything after it) to pan sideways on a phone. `convertMarkdownToHtml` and
  `commentMarkdownToHtml` now wrap each table in `.md-table-scroll` (`overflow-x: auto`, touch
  momentum, hairline border; print expands it), with the table's vertical margin moved to the
  wrapper.
- 🐛 **the guest comment-follow form no longer pushes post pages sideways on phones** — its
  fixed-width email input plus the 订阅 button could not shrink inside the comment header, widening
  the document to 570px at a 390px viewport. The header row now wraps, and the form stretches
  full-width below the 评论 heading with a flexible input that returns to a fixed width from `sm`
  up.
- ♿ **table scroll ports are labelled, keyboard-reachable regions** — the horizontal wrapper around
  a wide table now gets `tabindex="0"`, `role="region"` and a localized accessible name once mounted
  (refreshed on a locale switch), so keyboard and screen-reader users can enter the region and
  scroll the columns instead of losing the hidden ones.
- 🐛 **the share row wraps on small phones instead of overflowing** — six 44px share targets plus the
  分享到 label could not fit a 320px viewport, so the row ran past the article edge and widened the
  document to 329px. It now wraps with a tighter gap below `sm`, keeping every target on screen.
- 🐛 **Clear-all now prunes the offline cache so cleared bookmarks stop reading offline** — `handleClearAll`
  wiped the local mirror and (when signed in) the cloud copy, but never pruned the service-worker offline
  cache: every cleared post's document stayed cached, so it would still read offline and keep its
  "available offline" cache entry — violating the invariant that the offline set matches the saved set
  (which per-row remove already honours). The clear path now snapshots the saved post paths and prunes them
  from the offline cache after the clear.
- 🧹 **print view's toolbar back link goes home on a dead/stale print URL** — on a re-slugged or
  deleted post, `/posts/[slug]/print`'s toolbar "back to article" link rendered unconditionally at
  the same dead `/posts/{slug}` that just 404'd, alongside the body's Home fallback. It now falls
  back to Home when the post is absent.
- 🐛 **reading-load highlight fetch no longer paints the old post's passages into the next post** —
  `useArticleHighlights.loadExisting` awaited the highlight GET, then wrote the list and
  injected `<mark>`s without re-checking the post id. The reader's post page component is reused
  across SPA navigation, so a slow response resolving after the reader switched articles would drop
  the OLD post's passages into the NEW post's prose. Now guarded by the loaded post id
  (same as the existing save() guard).
- 🐛 **author/series/reader follow buttons no longer stamp the wrong target after a mid-toggle SPA navigation** —
  `AuthorFollowButton`, `SeriesFollowButton`, and `ReaderFollowButton` awaited the follow state change, then
  wrote `following`/`followerCount` without re-checking the target id. These controls survive `authorId`/
  `seriesId`/`readerId` changes un-keyed, so an in-flight toggle resolving after the reader navigated to
  another post/series/profile would flip the NEW target's button to "following" and inflate its count.
  Each now captures the target id at toggle start and bails after the await if it changed (matching the profile/search/badge/highlight seq guards).
- 🐛 **select-to-save highlight no longer pollutes the next post on a mid-save SPA navigation** —
  saving a passage awaited the POST, then wrapped + added the highlight without re-checking the
  post; switching to another article before the save resolved would drop a `<mark>` into the NEW
  post's text and add the old post's highlight to its list. Now guarded by the saved post id
  , matching the profile/search/badge seq guards.
- 🐛 **public liked/bookmarked post lists now carry real comment_count/reading_time (N+1 helper gap)** —
  `list_reader_post_likes` and `list_reader_public_bookmarks` serialized `PostList` without the
  shared `_populate_post_metrics`, so the public profile "Liked"/"Saved" tabs (and `/me/likes`) always
  reported `comment_count=0` regardless of approved comments. Now batch-populated like every other
  PostList path. Same fix for `/api/search` hits, which also always reported 0.
- ✏️ **deleting a highlight refreshes count / steps back from an emptied page** —
  the paginated /highlights page kept a stale `pagination.total` after a delete
  (wrong count label + pager), and deleting the last item on a late page left an
  empty `?page=N` with a misleading "no highlights" empty state. Deletion now
  refetches the page so count/pager settle, and steps back a page when the
  current page is emptied.
- 🛡️ **highlight text can't be whitespace-only** — `min_length=1` counts raw
  characters, so a `"   "` passage passed validation and then stripped to an
  empty saved highlight. `ReaderHighlightCreate.text` now strips before length
  validation (same `_strip_blank` guard as titles/bodies), so whitespace-only
  is a 422 and saved text is trimmed.
- 🧪 **e2e read-after-write flakes fixed: /liked unlike + reading-history trail
  ** — the last two members of the GH #54 flaky trio failed on
  first attempt under serial-suite load. (1) `reader-likes` unliked on the post
  page, then navigated straight to /liked: the unlike button flips
  OPTIMISTICALLY, so the test read a server that still held the like — with the
  empty-state wait timing out (its `toHaveCount(0)` "passed" during the
  pending skeleton). The test now waits for the count to drop back to the
  pre-like value, which only happens after the cloud DELETE lands and the count
  refetches — a deterministic server-visible sync point. (2) `history` clicked
  a post and navigated to /history after only `waitForURL`: the guest trail is
  written by a watch on the *fetched* post, not the URL change, so under load
  the fetch could resolve after the component unmounted and the trail stayed
  empty. It now waits for the article heading to render (the record() write has
  landed). Both verified green across repeated runs.
- 🧪 **guest reply-email e2e no longer false-red: count scoped to the reply
  subject** — a deterministic full-suite failure: the journey's
  "unsubscribe stops future mail" step counted ALL sink emails to the guest's
  address and expected 1, but the guest's own comment-approval ALSO sends the
  "你的评论已发布 — 可管理" manage email to that same address, so the
  count was two by construction and CI's e2e gate was red on HEAD. The check
  now scopes to the reply-email subject, verifying the real contract — no
  second REPLY email after unsubscribe — while acknowledging the manage email
  legitimately shares the address.
- 🐛 **`useLikeSync` first-test flake fixed** — the like-mirror
  assertion raced `vi.waitFor`'s default 1000 ms window against the cold
  dynamic module import under full-suite load (passed in isolation, ~100 %
  flaky in the failing run). The test now awaits the `like()` promise, which
  resolves only after the cloud mirror settles, so it is deterministic.
- 🖼️ **Wide mermaid diagrams no longer clip their left edge on mobile** —
  the diagram container was `flex justify-center overflow-x-auto`: a diagram
  wider than the viewport overflows to *both* sides and `scrollLeft` can't go
  negative, so the start of a wide flowchart was permanently unreachable on
  small screens (the flex-overflow clip trap). Now `[&>svg]:ml-auto` — fitting
  diagrams stay centered by the auto margin, and an overflowing one collapses
  to a reachable left edge.
- ♿ **Auth a11y + link contrast + live counts + modal focus traps** —
  a reader/auth-focused a11y pass fixed four concrete gaps. (1) The auth
  inputs (login/register, 2FA code, forgot/reset-password, admin login) had
  sibling labels with no `for`/`id` binding, so a screen reader announced bare
  "edit text" for every field — the least-accessible surface of the product
  is now the most-tested one. (2) Back-home / print-PDF / footer / discussion
  links rendered `text-gray-400` (~2.5:1) on white — below the 3:1 floor for
  interactive text — and visually read as disabled; bumped to AA gray-500.
  (3) Like/follower counts mutate after a server round-trip but nobody heard
  them: added persistent `sr-only role=status` live regions that re-announce
  the settled count (post likes, comment/reply likes, follower count), and the
  search page's live region now announces the settled result count and the
  empty state, not just the pagination page. (4) The markdown lightbox and the
  mobile TOC sheet leaked focus on the very first Shift+Tab: focus lands on
  the `tabindex="-1"` dialog root, which the trap did not treat as a wrap
  boundary, so a keyboard user fell out behind the `aria-modal` overlay on the
  first keypress.
- 🔠 **KaTeX webfonts now actually ship in the production build** —
  main.css's `@import "katex/dist/katex.min.css"` was inlined by the repo's
  postcss-import, which copied the stylesheet's relative `url(fonts/…)`
  verbatim into the bundle so Vite could never rebase them against
  `node_modules/katex/dist/fonts` — zero KaTeX font files landed in `.output`
  and every math block 404'd its webfonts (rendering with broken fallback
  glyphs; the math e2e only asserted `.katex` elements exist, so it never
  caught it). The stylesheet is now a direct Vite `css` entry, which resolves
  and emits all 59 font assets with hashed names.
- 🖼️ **Shared `ReaderAvatar` component with broken-image fallback**
  — the img-if-set-else-initial-letter avatar pattern was copy-pasted across
  the header menu, comment thread and reader profile, and every copy rendered
  a broken-image icon when the referenced static file was gone (out-of-band
  deletion or a DB restore without its static dir). The new component
  consolidates the pattern and swaps to the letter glyph on `@error`, with the
  size/glyph tuned per site.
- 🧭 **Admin surfaces: expired-session 401 routing + localized error messages
  ** — the dashboard's analytics loaders, CSV/backup download,
  restore and pending-comments refresh called raw `$fetch` with `authHeaders()`,
  bypassing the transport's session-expiry handler, so a dead admin token
  stranded the operator with a raw ofetch 401 and no re-auth path; a local
  `adminFetch` now routes those 401s to `/admin/login?next=` (the
  `useUpload.ts` pattern). List-load failures on tags/categories/series/
  posts/users rendered the raw ofetch technical string (internal API URL, wrong
  language) — they now show page-localized messages; action failures on
  readers/newsletter/dashboard/media route through `apiErrorMessage`. The post
  editor's slug/cover placeholders are localized, calendar chips use NuxtLink
  (SPA nav instead of a full reload), and taxonomy create buttons show a busy
  spinner while in flight.
- 🐛 **e2e: /discussion no longer 500s in production, stale prefs schema
  corrected, delete-confirm dialog accepted** — (1) the
  /discussion page returned a fixed 500 in the production build ("Cannot access
  'X' before initialization"): the `useSeo` reactive getter read `page`/`feed`
  before their top-level `await` declared them (their TDZ); hoisted the SEO
  call below the data refs (the index/search pattern). (2) The
  notification-preferences e2e pinned a stale 7-kind schema while the
  authoritative prefs have 10 fields — updated with the mention/reader_comment
  kinds documented. (3) The inbox delete e2e never deleted its row because
  `window.confirm` was auto-dismissed (a cancel) — the click now accepts the
  dialog. (GH #52/#53/#55)
- 🗣️ **Reader login, 2FA code-step and registration now surface localized
  error messages with a correct fallback chain (rounds 441/442)** — a failed
  sign-in showed the backend's raw English envelope text to the reader (e.g.
  "Incorrect email or password"), but worse, the reader-auth composables
  *dropped the HTTP status* when they rethrew the failure, so the login page
  could not tell a wrong-password 400 from a network error — every real
  rejection read as a misleading generic failure. `useReaderAuth` now preserves
  the status code on the thrown Error (mirroring `resetPassword`), and the
  login page maps the known 400s — wrong email/password, an invalid
  authenticator code, an already-registered email — to localized lines, falling
  back to the backend's human envelope message, then to any meaningful
  non-technical message, then to a generic network line. The raw ofetch
  technical string (`[POST] "...": 400 ...`) is never shown to a reader.
- 🐛 **Backup restore now rejects unbounded comment arrays** — the
  restore guard capped the post count but a single post's `comments` array was
  otherwise unbounded, so one crafted snapshot could smuggle an arbitrary
  number of comment rows into a single import. The acceptance guard now also
  caps total comments (100k, the same order as the CSV export cap; real blogs
  never get close) and 422s before any write.
- 🐛 **Guest thread-subscriber mail is delivered over a single SMTP session
  ** — approving a comment on a post with N confirmed anonymous
  subscribers opened a fresh SMTP connection per address in a serial loop, so a
  popular thread blocked the approval request for N sequential connects —
  unbounded by any cap (unlike push subscriptions) and uninterruptible by the
  request-timeout middleware. The fan-out now builds every recipient and sends
  them in one session; any per-message refusal is best-effort isolated.
- 🛠 **Backend env loading is now the single, consistent point** —
  pydantic-settings reads `.env` but never exports those values to
  `os.environ`, so `is_development()` (APP_ENV) and the emailer's language
  switch (SITE_LANGUAGE) silently read nothing when a value lived only in
  `.env` — crashing dev startup (no JWT fallback key) and mixing English RSS
  with Chinese email copy (or vice versa). `load_dotenv()` now populates the
  process env (without clobbering set vars), and undeclared `.env` keys are
  ignored instead of crashing `Settings()` with `extra="forbid"`.
- 🐛 **Admin surfaces read raw-import NULL counters as false/0 too**
  — review follow-up to the admin posts list and editor detail
  emitted a raw-import `pinned`/`views` NULL as `null` while every public page
  read the same row as `false`/`0`, so an editor could misread pin state from
  its own management page. The admin emissions now coalesce to the same
  documented defaults (post-merge review finding).
- 🐛 **A raw-import NULL counter no longer 500s the whole public feed (round
  431)** — `Post.views`/`likes`/`pinned` are nullable with only Python-side
  defaults, so a row imported by raw SQL/COPY can carry NULL. Round 428
  self-healed such counters on increment and coalesced their sort order, but
  the read schemas still declared them non-NULL — so a single NULL row made
  `GET /api/posts`, `/popular/list`, `/trending`, `/related`, `/adjacent`,
  series details and search all reply 500 (Pydantic rejected `None`). Read-side
  serialization now coalesces to the documented default (0 / false), and the
  `pinned` ORDER BY coalesces in the list, adjacent window and admin list too
  (earlier version of this test was vacuous: an ORM `pinned=None` stores 0,
  never NULL — only a raw import lands one).
- 🔒 **JSON-LD/OpenGraph article dates now carry an explicit UTC marker (round
  431)** — `effectivePublishAt`/`updated_at` were emitted into
  `datePublished`/`dateModified` and `og:article:published_time`/
  `modified_time` without the "Z" that every other consumer appends:
  a crawler in UTC+8 rendered a late-UTC-day post a full calendar day early on
  share cards / Rich Results. The SEO path now appends the zone marker
  idempotently.
- ♿ **The media picker releases background scroll when the editor navigates
  away with it open** — the body-scroll lock was only released on
  close; if the admin pressed Back while the picker was up, the next page stayed
  unscrollable until a reload. Unmounting while open now restores it (mirrors
  MarkdownLightbox).
- ♿ **Search mode tabs drop `aria-pressed`** — `role="tab"` state
  is `aria-selected`; the redundant/supported-incompatible `aria-pressed` was
  also bound, so screen readers got a contradictory toggle state.
- ♿ **More informative small text reaches WCAG AA** — remaining
  `gray-400` metadata rows on the my-comments, series and reader-profile pages
  bumped to `gray-500` on the light theme.
- 🐛 **NULL view/like counters now self-heal and rank at 0** —
  `Post.views`/`likes` carry a Python-side default only, so a raw-SQL/COPY row
  can land a NULL; the counter then stayed NULL forever (NULL+1=NULL) and
  ranked FIRST on PostgreSQL's popular list while LAST on SQLite. Increments
  and rankings now COALESCE the NULL to 0, making the counter self-heal and
  the ordering dialect-parity.
- 💬 **English author post-count no longer leaks ICU plural syntax (round
  428)** — the en `authors.postCount` key used `{count, plural, one {post}
  other {posts}}`, which the custom translate engine cannot render; English
  readers saw the raw syntax (`3 {count, plural, one {post} other {posts}}`).
  Split into `postCountOne`/`postCountMany` like the follower count.
- ♿ **Reader profile tabs are keyboard-navigable; informative text hits AA
  contrast** — the profile tablist now roves on Arrow/Home/End
  like the search page and comment editor (before, only click moved tabs and
  a keyboard user could only ever reach the Comments tab), and the systemic
  gray-400/500 informative text across home/post/notifications/admin pages
  plus the liked-page heart control were bumped to WCAG AA.
- ♿ **Media picker and the admin password modal lock background scroll (round
  428)** — both dialogs claimed aria-modal but never pinned `body.overflow`,
  so the page wheeled/scroll behind the overlay; they now lock on open and
  restore on close (the contract MarkdownLightbox already followed).
- ♿ **Admin off-canvas sidebar links drop out of the Tab order when closed
  ** — on mobile with the drawer shut, its links were translated
  off-canvas but still focusable, so Tab landed on invisible Dashboard/Posts
  links; the closed drawer is now `inert`.
- 🐛 **Admin writer-bio Save honors the shared single-flight flag (round
  428)** — `saveBio` set the shared `penBusy` guard without checking it (its
  pen-name sibling did), so both inline editors could fire PATCHes in the same
  tick; both now consult the guard.
- 🐛 **Search tab roving scoped to its own tablist** — the
  Arrow-key handler used a document-wide tab selector (the exact anti-pattern
  CommentForm already fixed: multi-tablist pages teleport focus between
  forms); it now scopes to the fired tablist.
- 🐛 **Author-identity writes now invalidate the public caches** —
  renaming a writer's pen name or changing/removing their avatar left the old
  name/face rendered from cached post lists, series detail and feeds for up to
  5 minutes; those writes now clear like every other post/taxonomy write.
- 🐛 **Editing your own approved comment no longer leaves a stale comment
  count** — the edit resets the comment to pending (it drops off
  the public surface), but the cached posts list kept the old higher approved
  count until the TTL. The edit now invalidates the cache like create/approve
  do.
- 🐛 **Account: the avatar-removal confirm dialog shows real copy, not a key
  ** — it used the nonexistent `account.avatar.removeConfirm` key,
  so before destructive avatar removal the browser's native confirm showed the
  raw string `account.avatar.removeConfirm`. Now uses the existing localized
  `account.profile.avatarRemoveConfirm`.
- 🐛 **Notifications: each failed action has its own error message and retry
  ** — a failed mark-read / mark-all / delete collapsed into the
  same generic "network error" as a failed initial load, so a reader couldn't
  tell whether their action landed. Each failure now names itself and retries
  its exact target.
- ♿ **History/Liked informative labels now meet WCAG AA contrast (round
  427)** — section headers, counts and per-entry metadata used `text-gray-400`
  (~2.5:1) / dark `text-gray-500`; bumped to AA-compliant shades for
  informative text (decorative icons keep the lighter gray).
- 🐛 **Admin dashboard: the Pending-comments card's header now shows the real
  backlog, not a capped slice** — the quick card's
  header counted `pendingComments.length`, the length of the newest pending
  5-row slice fetched at load, so a blog with more than 5 pending comments
  showed "N pending" where N was stuck at ≤5 while the stat card beside it said
  the true total — two contradicting moderation signals on one dashboard. The
  header now uses the authoritative `pending_count` (the same number the stat
  card uses and adjusts on approve/reject), with the 5-row slice reserved for
  the list body.
- ♿ **Admin a11y labels**: the media library's search box
  and the tags/categories create-name fields now carry aria-labels (they were
  placeholder-only), and the comment-moderator's author-reply textarea gains an
  accessible name plus keyboard/screen-reader focus moves into it the moment
  the reply box opens (no more Tab-ing through the row's controls to reach the
  new editing surface).
- 🐛 **Bookmarks: every recently-removed bookmark stays independently undoable
  ** — the row-removal Undo used a single slot: removing
  bookmark A then bookmark B within the 6s window overwrote A's undo target, and
  since the one-click removal's cloud DELETE had already gone out, A was
  permanently gone with no recovery. Each removal now pushes its own undo entry
  (a shared sweeper prunes each 6s window independently, no timer per row), so a
  reader tidying up several bookmarks can undo each in turn, and undoing one
  leaves the others intact.
- ♿ **Reader a11y/i18n cleanups**: the comment Write/Preview
  tablist's accessible label is now localized (was a hardcoded English
  "Comment markdown preview"), the fullscreen image lightbox dialog names itself
  "Image viewer" instead of reusing its Close button's label, and decorative
  avatar images across the reader menu and account page now carry empty alt text
  (their names render as adjacent text) instead of hardcoded English
  "avatar of …".
- 🐛 **Round-422 audit fixes — three stale-response / timer races**:
  **resume-reading** no longer applies an old post's saved offset after an SPA
  post switch: an in-flight restore for the article you just left could resolve
  against the NEW article's (different) scroll height, teleporting you down the
  wrong post and lighting a lying "resume at ~N%" chip — quick hops between
  long posts (including A→B→A round-trips) are now generation-guarded. The
  **reader profile's Liked/Saved tabs** gained the same monotonic guard the
  comment list already had: a fast page-click can't let an older page paint
  under the newer page's pagination. And the post page's like-failure banner
  timer is now cleared on unmount like every other timer in the file.
- 🛠️ **Unmount-safety sweep**: every one-shot / debounced timer across
  the app now cancels on unmount — the admin media library's search debounce and
  copy-flash, header search's debounce + blur-close, admin posts list search
  debounce, the admin readers list search debounce, bookmarks' assign-failure
  notice, the comment-manage saved flash, the markdown copy buttons, the admin
  layout's password-success auto-close, the category/tag/series follow-error
  flashes, and all nine follow/subscribe/bookmark/share/notification buttons'
  error flashes. A timer armed right before an SPA navigation no longer fires on
  a dead component (and leaked real timers no longer poison later fake-timer
  tests); a repo-wide scan confirms no app-code file holds an uncancelled timer
  any more.
- 🛠️ **Comment/account interaction fixes from the 419 reader audit**: the
  **Write/Preview tab arrows** stay inside the tablist you typed in (the post page's
  bottom form and the inline reply form share a label, so roving used to hop focus
  to the *other* form's tab); editing a comment then clicking **Edit** on a different
  comment asks before discarding your unsaved draft; **removing your avatar** now
  confirms (irreversible) and avatar upload/remove are single-flight against a
  double-click; header search's **blur→refocus** no longer closes the just-reopened
  dropdown; bookmarks' assign-failure notice + header-search timers are cleaned up
  on navigation away.
- 🛠️ **Notification feed polish from the audit**: marking a notification
  read (or all) while an older "load more" page request was still in flight could
  let that stale response **resurrect the just-cleared unread count** until the
  next poll — the page now drops any load-more unread snapshot superseded by a
  read/delete. The media picker, reopened after its library shrank, used to
  **remember the old page** and land on an impossible one (e.g. "3 / 2") — it now
  resets to page 1 on every open, the admin media library's pager gained the same
  single-flight guard as its picker sibling (a rapid double-click can't skip two
  pages), and the search-debounce + copy-flash timers are cleaned up on
  navigation away.
- 🛠️ **Reader like count can no longer drift from the durable like rows **: a like/unlike on the post page committed the per-reader row and the public badge counter in **two separate transactions** — a crash between them could leave a liked post with an unbumped count (or a vanished row still counted) and no re-sync path. Both paths now bump the counter inside the same transaction (the comment-like fix pattern), so the badge always matches the rows.
- 🛠️ **Bashed/empty deep links no longer break the home feed or reader profile**: a `?page=-3` / `?page=abc` home URL previously parsed to a negative page → API 422 → permanent dead retry; now invalid page/filter params clamp to a clean first page. A quick page-click + tab-switch on a reader profile could also let a slow stale response overwrite newer tabs — the load now ignores superseded responses.
- 🛠️ **Admin moderation/list touch-ups**: typing a comment-search term without pressing Enter then paging no longer silently switches to the new term's result set (paging uses the applied filter snapshot); the newsletter row-delete and post-editor notify are single-flight so a double-click can't fire a duplicate DELETE / duplicate broadcast; a failed admin pages list now offers a retry button like its sibling lists.
- 🛠️ **Accessibility & narrow-phone polish from the audit**: the
  Write/Preview and Posts/Comments tablists now support **ArrowLeft/Right/Home/End
  roving navigation** (the standard `role="tab"` keyboard contract, previously
  Tab+Enter only); the **verified-reader badge** is no longer title/hover-only —
  it gains sr-only text so screen readers announce it; the **tag/category action
  headers, post byline, and comment sort toolbar** wrap (`flex-wrap`, search box
  `max-w-full`) instead of overflowing a 375px phone; and the **share buttons and
  A−/A+ density keys** meet the 44px minimum tap target.
- 🛠️ **Mobile nav no longer clips its bottom items on short screens**:
  a signed-in reader's full "我的" menu (8–9 rows) exceeded the mobile nav's
  `max-height:500px` slide-transition end state, so the last links and sign-out
  rendered but scrolled out of reach behind the sticky header with no way to reach
  them (the panel had no overflow scroll). The panel is now a real scroll container
  clamped to the viewport below the header (`max-h-[calc(100dvh-4rem)] overflow-y-auto`),
  and the slide animates opacity/translateY instead of max-height — every item is
  reachable at any screen height.
- 🛠️ **Home & browse-page failure polish + form shortcut safeguards**:
  the home feed's **site stats and browse-by sidebar no longer masquerade as
  empty** on a transient fetch failure. A `/api/stats` hiccup previously rendered
  the hero totals and sidebar card as all-zeros (reading "this blog has 0 posts"),
  and a `/api/taxonomy` failure rendered "No categories/tags yet" — indistinguishable
  from a genuinely empty blog. Both now surface a distinct load-failed message with
  an in-place retry button. The **tags and categories pages distinguish "your filter
  matched nothing" from "none exist"**: a non-matching cloud filter shows "no … match
  your filter" instead of the genuinely-empty "No tags/categories yet". And **comment
  shortcuts are hardened**: Ctrl+Enter on an incomplete guest comment form now
  validates first (the previous version bypassed the browser's `required` check and
  silently no-op'd), Ctrl+Enter on the admin comment-manage textarea saves the guest
  edit, the edit-save button shows a "Saving…" pending state and disabled cursor while
  the request is in flight, and the saved-flash gains an ARIA status role.
  Frontend 2455+ unit tests green, typecheck/lint green.
- 🛠️ **Post-page reading polish**: the reader-facing article page now
  cleans up its table-of-contents observer properly. **The mobile TOC's heading
  scan can no longer fire after you've left the post**: `setupTocObserver` deferred
  its heading scan with a 500 ms settle timer that was never tracked — SPA-navigating
  to the next/previous post (or closing the tab) within that window let the straggler
  timer run against the *next* article's DOM (double-observing its headings) or
  against a dismantled document. The pending scan is now cancelled at every re-setup
  and on unmount (same hygiene as the like-failure and resume-chip timers), and the
  scan itself skips once the observer is already disconnected. And **leaving a
  comment thread no longer leaves stray work behind**: the thread-search debounce
  (350 ms) is cancelled on unmount, so a query typed just before navigating away can
  no longer fire a whole-thread re-fetch for a reader who isn't on the page anymore,
  and the comment code-highlighter no longer dereferences a nulled list ref if the
  thread unmounts while the highlight bundle is still loading (it was an unhandled
  rejection). Frontend 2455 unit tests.
- 🛠️ **Detail & reader-auth polish rounds (rounds 403–409)**: six rounds of
  verification-first polish across both stacks, closing the full reader-auth
  review backlog. **Invalid deep links no longer loop**: discussion, search and
  reader-profile pages clamp a `?page=0` / `?page=abc` query to page 1 instead
  of firing a request the backend rejects with 422 (then reloading into the
  same failure). **Post updates validate their references**: setting an author
  or tag that no longer exists on the admin edit form now fails fast with a
  clear error instead of silently dropping the association (both the editor and
  the bare CRUD path). **Pagination and formatting follow the site language**:
  the follows feed's current-page highlight reads the URL instead of the lagging
  server payload, and admin media/post tables plus home stats render dates and
  numbers in the site locale (zh-CN / en-US) rather than the browser's. Backend:
  **bulk comment delete no longer runs ~300 queries** — the orphan-repair pass
  (rehome replies, walk parents, drop flags/likes) batches into three bulk
  statements; **liking a comment is atomic** — the like row and the counter bump
  persist in one transaction, so a crash can no longer leave a like with no
  count visible; and the **guest thread-follow consent-restart gate** (the
  newsletter parity): replaying the original double-opt-in link after
  an unsubscribe can no longer silently re-subscribe — the confirm now 400s into
  a re-subscribe state, and the confirm pages map a deliberate 400 / unknown
  token 404 / reachability failure to distinct, honest states (no more "invalid
  link" for a network hiccup, no more retrying a dead link for an unsubscribed
  address). **Reset-password shows success even if the redirect to /account
  hiccups** — an already-signed-in reader never lands on a blank page. **Sign-in
  returns you where you started**: liked, follows and notifications now carry
  `?redirect=/<route>` to /login, so a reader who hits a login prompt lands back
  on the page that prompted it instead of /bookmarks (the login page's
  open-redirect guard only honors same-origin relative paths, so the new values
  are safe by construction). And the **copyright foot line renders the current
  year** rather than a hardcoded 2026. Backend 1898 @ 97.26%, frontend 2452
  unit tests, typecheck/lint/migration-on-Postgres green (rounds 403–409).
  the comment form, the likes page, pagination and a four-findings backend
  pass. **Comment submit no longer leaks ofetch's technical error string**
  (`"[POST] …: 429 Too Many Requests"` with the internal URL) into the form's
  red alert — a **429 and a closed-post 403 get localized lines**, and any
  other rejection shows the backend's human envelope message with a clean
  fallback. **Unliking on /liked is now honest**: the page is the SERVER's
  liked set, so when the cloud DELETE misses (offline/5xx) the card is kept and
  a retry notice shown instead of a card that silently reappears on the next
  visit — `unlike()` rolls the local marker back and reports whether the
  removal persisted. **Pagination highlights the page you clicked**: home,
  archive, category and discussion pages now derive the current-page marker
  from the URL/click target instead of the lagging in-flight server payload,
  so the highlighted button no longer reads 1 while the address bar says 3.
  Backend side: **approving a comment is once-only** — a moderator who rejects
  and re-approves a comment no longer re-fires the whole multi-channel fan-out
  (duplicate pushes, duplicate inbox rows and duplicate emails to the
  replied-to reader, @-mentions, followers and every guest subscriber);
  `Comment.notified_at` stamps the first approval like `Post.new_post_notified_at`.
  The **guest weekly thread-digest no longer echoes a follower's own comments**
  back at them (the per-comment channel already skipped self). And **newsletter
  cancellation is real**: replaying the old confirmation link after an
  unsubscribe can no longer silently re-activate the address — re-activation
  requires a fresh subscribe with a fresh double-opt-in email
  (`unsubscribed_at`), and **email-change now persists before sending**, so a
  transient DB failure can't mail a verification link that can't be redeemed.
  And the account page's **wrong-current-password 401 is no longer mistaken for
  a dead session** — the session-staleness detector now reads the backend's
  `{"error":{"message"}}` envelope, so entering a wrong current password during
  a password change/delete shows the form error instead of quietly signing you
  out. Backend 1879 + 10 skipped @ 93.7%, frontend 2405 unit tests,
  typecheck/lint/migration-on-Postgres green.
- 🛠️ **Reader-auth polish round**: a deep-dive across the sign-in
  surface found the auth forms were showing ofetch's **technical error strings**
  (`"[POST] ...: 401 Unauthorized"`) instead of the backend's human message — a
  wrong password, a bad 2FA code or a rejected registration now surface the real
  reason ("Incorrect email or password", "Email already registered", …), read
  from the `{"error":{"message":…}}` envelope with fallbacks (login, 2FA,
  register, password-reset). The session store is also **hardened against a
  throwing localStorage write**: private-mode quota or Safari's storage block no
  longer fails an auth call that already succeeded server-side — the in-memory
  session carries the tab. **Sign-in redirect can no longer be abused**:
  `?redirect=/\evil.com` passes the old same-origin check but WHATWG URL
  normalization folds the backslash into `//`, turning it into an external-origin
  navigation — backslash-bearing values now fall back to /bookmarks. The
  **register display-name field** carries the backend's 50-char cap as a
  client-side `maxlength`, so an over-long name fails fast instead of a
  post-submit 422. And the **password-reset "← Back to login" link now actually
  goes to /login** — with a token present it was mislabeled navigation to
  /forgot-password. Frontend 2399 unit tests (+10), typecheck/lint green (round
  392).
- 🛠️ **Bug-fix & polish round**: five verified defects fixed across
  the stack. **Account deletion now truly total**: `delete_reader_account` left
  post-likes, author-follows and both directions of reader follows/blocks
  behind, so on SQLite (no AUTOINCREMENT) a future account could inherit a
  recycled id with another reader's data or a grafted relationship — these rows
  are now reaped too. **Reply-notification deep-links land on the new reply**
  instead of your own parent comment (the promised "tap and get taken to the
  reply" of was pointing at the wrong anchor).**Upload storage
  directory** is keyed on the same naive-UTC clock the media library uses, so a
  non-UTC server can no longer write files a month ahead of their listed
  timestamp. On **search**, a zero-hit comments-mode query no longer says
  "adjust your filters" with a dead "clear all" button (the search mode was
  miscounted as a filter), and **"did you mean" chips refresh when you correct
  one typo into another** instead of lingering on the old term. An
  **admin-frontend pass** on the same round fixed four more: **"Notify
  subscribers" no longer broadcasts the unsaved form** (it flushes the editor
  first and refuses with a "save first" message if the save didn't land — an
  unsaved slug edit used to push a 404 deep-link to every subscriber), the post
  editor's **Cancel now confirms** before discarding unsaved changes (it sat
  silently beside Save), the three raw-fetch admin flows (image upload,
  change-password, the moderation-alert push toggle) now **route expired
  sessions to login** instead of stranding the operator with a generic error,
  and the dashboard's **pending-comment counters stay in sync** after
  approve/reject (the big stat card used to contradict the quick card, and the
  quick card went empty despite server backlog). Backend 1873 + 10 skipped,
  frontend 2389 unit tests, typecheck/lint all green.
- 🕳️ **Naive-UTC hardening**: `comments.reviewed_at/edited_at` and
  `reading_history.viewed_at` are naive-UTC DateTime columns, but four write
  sites (crud approve/edit/record/import + the admin bulk-approve stamp + the
  viewed_at ORM default) assigned aware `datetime.now(UTC)` — a latent trap if
  a row is cached or serialized above the DB. Writes now use the `utc_now_naive`
  helper consistently.
- **Comment-history deep links**: the /comments page and public reader
  profiles linked each comment back to its post's HEADLINE, so a reader hunting
  their own (or a profile's) comment landed at the top of the thread. The "on
  post" jump now carries the `#comment-<id>` anchor — the post page's comment
  list landing machinery (already proven by reply-notification deep links)
  scrolls the reader to the exact comment. Frontend-only: two `NuxtLink`
  targets (`app/pages/comments.vue`, `app/pages/readers/[id].vue`); page unit
  tests + an e2e journey (comment → approve → `/comments` → click → lands on
  `#comment-<id>`).
- **Tag-scoped RSS works through the Nuxt proxy**: the tags page
  scopes its feed as `/rss/feed.xml?tag_id={id}` (autodiscovery + subscribe
  button), but the Nuxt origin's feed proxy stripped the query string — in the
  default compose/`nuxt preview` stack (no nginx in front) a reader who
  subscribed to one tag silently received the GLOBAL feed with no error. The
  sibling scoped feeds (category/series, path-form) always proxied correctly,
  making the tag feed the one broken scope. `proxyConditionalFeed` now forwards
  the inbound query to the backend (mirroring the API proxy), so a tag-scoped
  subscribe stays scoped; the backend's per-body ETag keeps 304 revalidation
  correct across scopes. Covered by a server unit test (the proxied URL carries
  `tag_id`, and the plain global URL stays query-less) and a Playwright e2e
  that fetches the tag-scoped feed THROUGH the Nuxt origin (where the browser
  actually goes) and verifies only that tag's posts appear.
- **Moderated-comment surfacing fix**: on a moderated deployment
  (auto-approve off — the default) the create endpoint returns the pending
  comment but the list only serves approved rows, so after submitting, the
  thread surfacing code used to jump pages and walk the whole thread hunting a
  comment that structurally could not render — silent scroll flailing that read
  as a failed post and invited double-submitting. The comment list now sees
  `is_approved === false` from the create response and skips the jump/page-walk
  entirely, keeping the truthful "awaiting review" confirmation; an approved
  comment (auto-approve reader tier) still surfaces and scrolls as before.
  Frontend-only; the pending comment's moderation result appears when the
  reader revisits the post. Covered by unit tests (pending skips fetch/scroll,
  approved still surfaces) and an e2e asserting no post-submit paging requests.
- 🛠️ **"Chrome stays mounted" refetch fix (rounds 397–399)**: tags, categories
  and archive pages flickered the whole page to a skeleton on a
  filter→filter SPA navigation (an in-progress `pending/error` gate unmounted
  the header, back link and follow/notify controls mid-interaction) — the
  cloud/index view now gates on its own fetch and the filtered posts region on
  the posts fetch, and the my-comments page no longer unmounts its status
  filter bar + keyword search box on a refetch (no more dropped focus).
- ♿ **Screen-reader pagination announcements**: the home feed
  announced page changes but every other paginated feed (tags, categories,
  archive, discussion, search, comments, follows, liked, reader profiles)
  swapped lists invisibly to assistive tech. A shared `common.state.pageAnnounce`
  live region now announces the landed page on all of them; paginated posts
  regions keep a single `role=status` source.
- 🛠️ **Backend delete-orphan audit (rounds 400–402)**: the additive
  tables (plain-integer FKs, no ORM cascade) once cleaned only around post
  deletes now purge on every delete path they reference. Guest thread
  subscriptions now die with their post (a deleted post could otherwise
  re-deliver another post's email to a follower who never opted in), and
  category/tag/series/user deletes purge their reader-follow rows (stale
  follows could otherwise re-point at an unrelated later row on SQLite id
  reuse). Regression tests cover each path.
- 🐛 **a deleted or renamed series says "not found" instead of "load failed"** — `/series/<slug>`
  rendered the generic failure state with a Retry button for a 404, so a dead link could be retried
  forever. It now mirrors the post page: a 404 (or an empty body) shows the not-found copy with links
  back to the series index and home, while real network errors keep the retry path.
- 🐛 **out-of-range archive links show "no posts this period", not a load failure** — `/archive?year=1900`
  (the API accepts years 2000–2100 and months 1–12) rendered the generic failure state with a Retry
  button that could never succeed. The period is now validated before fetching, so a stale or
  hand-edited link lands on the empty-period copy with the existing back-to-archive link.
- 🐛 **month-only archive links are validated too** — `/archive?month=13` skirted the period guard
  (it only ran when a year was present) and hit the API's 1–12 range check, so the page showed
  "load failed" with a pointless Retry. Month is now validated on its own and lands on the
  empty-period copy.
- 🐛 **tag and category views name the selection** — both detail headers read the generic "Tag posts"
  / "Category posts", so a reader arriving from a link could not tell which tag or category they
  were browsing. The heading now shows the selected name (`#React`, `技术分享`) with its article
  count underneath, falling back to the generic label while the taxonomy loads.
- 🐛 **the sitemap lists the archive and series indexes** — only their child URLs were submitted, so
  crawlers could reach `/archive` and `/series` solely by following links from other pages. Both
  browse indexes now appear in `/sitemap.xml` alongside the existing static entries.
- 🎨 **auth cards get a hairline separator instead of a black rule** — the footer link row on
  `/login`, `/forgot-password`, `/reset-password`, `/email-change` and the admin sign-in used a
  bare `border-t`, which inherited the card's near-black text colour and read as a heavy rule. It
  now uses the same light grey (and dark-mode) border as the rest of the site.
- 🐛 **deleted posts, series, pages, authors and readers answer a real 404** — these detail pages
  rendered their friendly "not found" state with HTTP 200, which search engines index as soft 404s.
  SSR now writes 404 and the response carries `robots: noindex` for the missing view.

### Security

- 🛡 **entity-encoded URL schemes are sanitized** — the always-on regex fallback now decodes numeric/named character references and strips URL-ignored controls before the scheme check, closing `java&#9;script:` and `&#106;avascript:` bypasses in SSR markup.
- 🔑 **a password-reset link is single-use even under concurrency** — redemption is now a compare-and-swap on the stored `token_version`; two confirmations that read the same epoch cannot both return a session and overwrite each other's password.
- 🛡 **CSP nonce detection ignores `data-*` lookalikes** — an inline `<script data-src="…">` now receives the request nonce instead of being treated as an external script and blocked.
- 🔒 **one-time recovery codes stay one-time under concurrency** — consuming a
  code is now a compare-and-swap on the stored hash batch, so two logins that
  verified the same code cannot both receive a token.
- 🔒 **dependency advisories are clear** — pillow 13.0.0, certifi 2026.11.20
  and psycopg 3.3.9 in the backend lock, plus overrides pinning fflate 0.8.3,
  glob 14.0.2, minimatch 11.0.1, shell-quote 1.12.0 and node-forge 1.4.3 in
  the frontend graph; the registry reports no open alerts.
- 🔒 **private and token pages stay out of search** — notifications, bookmarks,
  history, likes, highlights, follows, and the newsletter/comment token pages
  now send `noindex, follow`; crawlers only ever saw their signed-out shells.
- 🔒 **API proxy rejects `..`/backslash path traversal (defense-in-depth)** —
  `server/routes/api/[...path].ts` concatenates the incoming path into
  `${BACKEND_URL}/api/${path}` without validating it; the HTTP client resolves
  dot-segments, so a crafted `..`/`\` could escape the `/api/` prefix and
  forward a request (with the browser's credentials) to arbitrary backend
  paths. Now rejected up front — legitimate proxied paths only ever contain
  `/`. Complement to the scoped-feed proxy fix.
- 🔒 **scoped RSS feed proxy bound to the true feed shapes (path-traversal hardening)** —
  the frontend catch-all `server/routes/rss/[...path].ts` validated only the FIRST path
  segment (`category|series|authors`) before forwarding `/rss/{path}` to the backend, but
  the HTTP client resolves `..`/dot-segments and normalises extra `/`/`\` when it parses the
  constructed URL — so `category/../../admin/...` escaped the `/rss/` prefix and forwarded a
  GET to arbitrary backend paths. Now the path must be exactly two safe segments
  (`category/{name}` etc.) with no `..`/backslash, else 404.
- 🔒 **Every admin write route now carries the WRITE rate-limit bucket** —
  five admin routes were missing `@limiter.limit` while every sibling write used it:
  `DELETE /comments/{id}/flags`, `PUT /settings/{key}`, reader
  deactivate/activate, and the on-demand `POST /digests/send-weekly`. A
  compromised admin session or a fault-looping digest send was unthrottled. A
  registry-presence regression guard covers all five; a sweep of every mutating
  router route confirmed no other gaps.
- 🚢 **Compose exposes the newsletter rate-limit override** — the
  per-endpoint limit list in `docker-compose.yml` documents each as
  "independently overridable" but omitted `RATE_LIMIT_NEWSLETTER` (the tight
  5/min bucket on the unauthenticated subscribe entry that fires an outbound
  email per fresh address — the same spam/abuse class as register). Its code
  default matched; the override line now lives where an operator tuning limits
  would look.
- 🔒 **Reader self-service writes throttled; analytics path param bounded** —
  a backend edge-case audit found four authenticated write routes silently
  missing the `@limiter.limit` their sibling writes carry: PUT/DELETE
  `/posts/{id}/subscription` (each toggle writes a `CommentSubscription` row
  that later fans out push/email on every approved comment), PATCH
  `/me/notification-preferences` and PUT `/me/locale` (per-reader account
  writes). All four now share the WRITE bucket. One admin stats route bound its
  `post_id` path param as a bare `int` — an out-of-range path value reached the
  DB and threw psycopg2 OverflowError behind a catch-all 500, the exact defect
  class `IdInt` exists to prevent; it now binds `IdInt` like its sibling routes
  (422 over uncaught 500). Regression guards appended to the rate-limit suite
  mirroring the admin write-endpoint introspection test. All four are
  authenticated routes, so this is consistency + robustness, not a live
  exploit.
- 🤖 **robots.txt now Disallows private/auth/API paths so crawlers stop
  fetching them** — the served robots.txt was effectively “crawl
  everything” (`Allow: /` with no Disallow). The `noindex` meta
  stops private pages being *indexed*, but crawlers still download
  `/api/*`, `/admin/*`, login/reset/account, email-token and newsletter pages
  — wasted crawl budget against surfaces that can never rank. robots.txt now
  Disallows those paths (the sitemap/RSS/posts/discussion stay crawlable) and
  the `Sitemap:` line continues to resolve from the configured site URL.
- 🔒 **Reader auth and all admin pages now send robots `noindex`** —
  only search/print pages were excluded from search indexes; the reader
  login/register, forgot-password, reset-password, email-change and account
  pages (public auth surfaces) and the whole `/admin/*` tree (login, dashboard,
  editor, users, media…) were indexable, so crawlers could collect login
  shells and admin page URLs for credential probing. Reader auth pages now opt
  out via `useSeo({ noindex: true })` (the established robots `noindex, follow`
  path), and the admin layout emits one robots meta at the layout level so
  every `/admin/*` page is covered without per-page edits.
- 🔒 **Backend feed/sitemap/email links no longer silently default to a
  loopback origin in production** — RSS/Atom item `<link>`s,
  sitemap `<loc>`s and email URLs are all built from the backend's
  `settings.site_url` (routers/rss.py, emailer.py), which defaults to
  `http://localhost:3000`. The compose deployment never set `SITE_URL`, so
  every feed item and sitemap entry shipped with a loopback link only the
  server itself could open — the backend side of the og:url origin
  bug. Compose now wires the backend `SITE_URL` to the same public origin as
  the frontend (`NUXT_PUBLIC_SITE_URL` default), the deployment doc documents
  both together, and a non-development backend that still has the loopback
  default logs a loud startup warning instead of failing silently. Verified
  live: with `SITE_URL=https://feed.test` the served feed `<link>` and sitemap
  `<loc>`s resolve to that origin.
- 🔒 **Site-default share metadata resolves the site URL at runtime, not at
  image build** — `og:url` / `og:image` / `twitter:image` and the
  WebSite JSON-LD lived in the nuxt.config global head, which is evaluated when
  the image is *built*. `NUXT_SITE_URL` is set only at container runtime, so a
  deployment without a build-time URL served every page's share tags pointing
  at `http://localhost:3000`. These tags now come from the app root at
  runtime (`useSiteUrl` → `runtimeConfig.public.siteUrl`), so a deployed image
  honors the runtime `NUXT_PUBLIC_SITE_URL` (compose updated to set it — the
  plain `NUXT_SITE_URL` env is inert in a built image; Nuxt only overrides
  runtimeConfig at runtime via the `NUXT_PUBLIC_<key>` convention). Verified
  live: SSR HTML renders `og:url` from the runtime URL.
- 🔒 **Unsubscribing a never-confirmed newsletter address now really revokes it
  ** — clicking "unsubscribe" in a double-opt-in confirmation email
  BEFORE confirming reported `{"unsubscribed": true}` but changed nothing, so
  the same email's confirm link could still flip the address to subscribed —
  the exact opposite of the message the user saw. Revocation is now stamped
  even while pending, so the confirm gate (re-activation needs a
  fresh subscribe) covers both states.
- 🔒 **The Nuxt API proxy forwards the real client IP through a trusted proxy
  ** — behind nginx the socket peer is nginx itself, so forwarding
  the peer alone collapsed every visitor into one loopback IP and the backend's
  per-IP rate-limit buckets all shared a single slot. The proxy now resolves
  the client IP through the same trust model the frontend's own limiters use
  (`FRONTEND_TRUSTED_PROXIES`): a trusted peer's XFF yields the real client; a
  bare/compose peer still discards client-forged XFF.
- 🔒 **All-digit post slugs are now rejected** — the public post
  route resolves a plain-digit segment as a post ID first, so a post slugged
  `"1"` was shadowed: its canonical URL (`/posts/1`, emitted by RSS/Atom/
  sitemap) served whichever post owned that numeric id, and deleting that row
  silently flipped the article at the URL. Slugs must now contain a non-digit,
  at create and update, so a numeric slug can never be reachable as written.
- 🔒 **Frontend image endpoints harden their rate-limit client IP (round
  428)** — the resolver behind the CPU-heavy cover/OG generators validated the
  X-Forwarded-For leftmost node far less strictly than the backend: a
  port-carrying or forged entry became a fresh rate-limit bucket, so a caller
  behind the trusted proxy could rotate the header and bypass the per-IP
  limit. It now mirrors the backend `_xff_client` (IP-literal validation +
  port strip + fallback to peer), closing the exact hole the backend closed in
  its own limiter.
- 🔒 **A reader's account email can no longer become their public comment
  nickname** — `create_comment` stamped
  `display_name or email` into the comment's nickname column, so a reader who
  registered without a display name had their address published on every
  comment surface (thread, comment feeds, search, reader profile, RSS/Atom).
  New comments store a deterministic non-PII `reader-{id}` handle instead, a
  read-time schema guard also normalizes legacy rows that still hold an email,
  and the RSS/Atom comment-label fallback refuses to echo a stored nickname for
  a nameless reader. The admin moderation queue still shows the real account
  email via an explicit admin-only `reader_email` field (batched, no N+1) — a
  moderator's ability to identify the account survives the public-surface fix.
- **Reader privacy fix**: a signed-in reader who never set a display
  name was shown on the public comment list under their stored email (the
  comment nickname falls back to the account email). Those comments now render
  a generic "Reader" identity instead — the email never appears as a public
  name on the post's comment list (existing rows included), while the
  verified-reader badge stays.

### Performance

- 📊 **field Web Vitals are route-bucketed** — `/api/vitals` now labels LCP/INP/CLS/TTFB with a fixed route bucket (no URL/query), CLS uses the standard session window, INP ignores non-interaction events, and LCP prefers render/load time. Initial-JS budgets are tightened to measured +15%.
- 🧭 **header links prefetch on intent only** — global NuxtLink visibility prefetch stays off; header links opt in with `prefetch-on="interaction"`. Initial scripts drop 49 → 29, hovering `About` preloads its route chunk, and Lighthouse stays 100/60 ms/3.3 s.
- ⚡ **static assets compress and route prefetch hints are gone** — Nitro serves gzip/brotli siblings and a server hook drops the 44 deferred prefetch links; Lighthouse mobile TTI drops 5.4–5.5 s → 3.0–3.4 s, total JS transfer 719 → 305–315 KiB, TBT stays 60–70 ms; route chunks still load on click.
- ⚡ **home post feed hydrates on visibility** — the server-rendered feed's Vue hydration is deferred until it enters the viewport; Lighthouse mobile TBT drops 190 ms → 40–70 ms, performance 94 → 97, TTI 5.7 s → 5.4–5.5 s, with pagination still verified end to end.
- 🖼 **covers are CSS art instead of image data** — no data-URI SVG or `<img>` decode per card; the home HTML drops by ~6 KB and the rendered page carries zero image requests. Print/CJK code-theme CSS is route-local/non-blocking; Lighthouse mobile stays 94 performance, SEO 92 → 100, TBT 190 ms.
- ⚡ **first-screen JS drops by ~12%** — admin/account/page-specific translations now load only on the routes that use them; home gzip JS 168 KB → 148 KB, entry chunk −19.5%.
- ⚡ **comment lists re-render from a bounded HTML cache** — repeated reactive updates no longer re-run marked + the sanitizer for every visible comment; the 2,000-body benchmark drops from ~195 ms to ~1.5 ms (about 130x).
- ⚡ **common CJK search is over 100x faster** — a ready bigram sidecar makes a
  two-character term exact, and the route now reuses that count as the search
  total, hash-joins the sidecar instead of probing `ANY(ARRAY(...))`, and lets
  the ordered effective-publish index serve the page. On the 50k corpus `评论`
  drops from 4,147.89 ms with routing disabled to 38.34 ms (108.2x); the
  two-`ANY` multi-term regression that took 134 s now takes 60.66 ms.
- ⚡ **shared caches survive a worker** — posts lists, series detail and rendered
  feeds now read through to Valkey L2; invalidation bumps a per-namespace
  version instead of deleting keys, so every worker switches immediately and
  old entries age out by TTL. A short circuit breaker keeps L1-only behavior
  when Valkey is down.
- ⚡ **author + series eager-loaded in public bookmarks list (N+1)** — the
  reader profile's public "Saved posts" tab serialized `PostList.author`
  (+`series`) but `list_reader_public_bookmarks` only eager-loaded
  category/tags, so each row fired a lazy `SELECT`. Now `joinedload`s author
  and series with the rest (completing the reader-profile discovery tables).
- ⚡ **author + series eager-loaded in search / liked / recommendations lists (N+1)** —
  three reader-visible list queries serialized `PostList.author` (and `series`)
  but only eager-loaded category/tags(/series), so every uncached page fired one
  extra lazy `SELECT` per row. `/search` (both tsvector and CJK paths), the
  `/liked` reader list, and reader recommendations now `joinedload` author and
  series with the rest (finishing the author wave + its series gap that
  covered the public post lists).
- ⚡ **merged search (/search/all) batches Postgres snippet highlight** — the
  combined search over posts/series/pages/authors built each post's snippet via
  a per-post `ts_headline` call, so a Postgres+ASCII merged query did one DB
  round-trip per result (up to ~50). It now reuses the same one-query batch as
  `/search`, with an identical inline escaped-excerpt fallback for
  posts ts_headline doesn't match.
- ⚡ **highlight list narrows to the open post — no whole-list fetch, and no
  duplicate JOIN** — the article page used to load the reader's first 100
  highlights across every post and filter client-side, which both wasted the
  request and silently dropped this post's passages once it had more than 100
  highlights elsewhere. `/api/reader/me/highlights?post_id=` now filters
  server-side (repo + router + frontend API/composable), and the list query
  dropped its redundant `joinedload` (the explicit `select(…, Post)` join
  already fetched the post), removing a duplicate `LEFT OUTER JOIN` per row.
- ⚡ **Icons render on first frame — lucide is now bundled offline (no iconify
  CDN round-trips)** — `Icon.vue` switched from the online `@iconify/vue` build
  to the offline one, pre-registering only the lucide icons the app actually
  uses (a reduced set generated by `scripts/generate-lucide-icons.mjs`).
  Previously every `<Icon icon="lucide:…">` fetched its SVG from
  `api.iconify.design` (+ unisvg/simplesvg fallbacks) at render time, so a
  page's icons trickled in across dozens of cross-origin round-trips on first
  paint. Now they're inline `<svg>` immediately, the iconify CDNs are dropped
  from the strict CSP, and two dead icon names (`lucide:mail-reply`,
  `lucide:mail-at`) that silently rendered blank are pointed at real icons.
- ⚡ **public post-list queries eager-load `author` (N+1 fixed)** — `PostList`
  serializes `post.author.display_name`, but `get_posts`/popular/trending/
  related/adjacent only joined `category`/`tags`/`series`, so every uncached
  list render fired one extra lazy `SELECT` per row. `author` is now joined with
  the rest (the homepage list is already TTL + ETag cached on top).
- ⚡ **Image-endpoint rate limiter stops paying an O(table) sweep per request
  ** — the in-memory sliding-window limiter behind `/api/cover` and
  `/api/og` ran a full-table prune pass on EVERY call once the bucket table
  crossed 10,000 keys — including the very calls it was about to reject, so a
  burst of distinct IPs turned the limiter itself into a CPU amplifier at
  exactly the load it exists to absorb. The sweep is now interval-gated (at
  most once per 60 s); per-key freshness is still enforced on every access.
  Cadence covered by a new test via a test-only `__lastPruneAt()` hook.
- ⚡ **Post search no longer rebuilds the tsvector per query** — the
  ASCII search path in `crud.search_posts` matched `@@` against a
  `to_tsvector(...)` computed inline, so every search did a full-table scan +
  dictionary pass over all posts. Measured on a seeded 5k-post PostgreSQL
  (`scripts/seed_perf_db.py` + `bench_perf_db.py`, kept for reproducibility):
  2.8–5.7 s per warm search. A new migration adds a functional **GIN index**
  (`a8c9d0e1f2a3`, `CONCURRENTLY` on PG, no-op on SQLite) on the exact query
  expression — the planner now does a Bitmap Index Scan and the same ORM query
  returns in ~2 ms. The index is migration-only (a model `__table_args__`
  expression would break SQLite `create_all`) and autogenerate ignores index
  diffs, so the alembic drift gate stays green. A PG-gated regression test
  applies the migration DDL to the scratch schema and asserts the ORM search
  SELECT plans an index scan, locking expression-equivalence against future
  drift. Verified: SQLite 1927 passed (93.54 %), PG-parity 1938 passed
  (93.83 %), fresh-PG bootstrap migrates to head with the index present.
- 🚀 **Admin CSV exports stream row-by-row instead of materializing everything
  in memory** — the posts/comments exports loaded every ORM row
  (`.all()`, up to 100k) and built the whole CSV in one `StringIO` before
  sending a single chunk: tens of MB of models + a buffer on an admin endpoint,
  and no bytes until every row was serialized. The posts export now pages the
  query by id keyset (its tags eager-load is a collection, which `yield_per`
  refuses), the comments export iterates its scalar query with `yield_per`,
  and both stream CSV chunks that concatenate byte-for-byte identical to the
  old single pass. A consumer (or a browser tab close) that stops early saves
  all the tail serialization.
- 🚀 **Feed cache resized 8 → 64 entries** — the RSS/Atom/sitemap
  cache had fewer slots than the distinct key shapes (full + every category/
  tag/author/series scope), so a modest crawl (sitemap + a couple of feed
  subscriptions) evicted everything and forced a DB re-query + full markdown
  re-render on every poll.
- 🐎 **Bounded reading-summary aggregation**: `/me/history/stats`
  used to scan a reader's entire history and materialize every post row —
  including `content` — to compute reading-minutes in Python (multi-MB per
  /history pageview for heavy readers). A denormalized
  `reading_history.reading_minutes` column (maintained by the record/import
  write paths, backfilled for existing rows so totals don't jump) lets the
  summary aggregate in SQL: COUNT/SUM/MAX plus narrow viewed_at timestamps for
  the streak heatmap; no post content ever leaves the database in that endpoint.
  The estimate tracks the content as last READ, so editing a post afterwards no
  longer mutates a reader's total. Migration verified on SQLite and
  PostgreSQL 18.

## [0.1.0] - 2026-09-09

First tagged release of X-Blog — a modern full-stack blog built on FastAPI +
Nuxt. This release captures the complete feature set that has landed on `main`
since the project began in April 2026 (1381 commits; 1243 backend + 1317 frontend
tests, 93.5% backend coverage).

### Added

#### Reader experience

- **Markdown publishing** with Mermaid diagrams, KaTeX math, and code
  highlighting (backend `markdown` pipeline + Nuxt renderer).
- **Full-text post search** with a search page, query highlighting, and
  snippet escaping.
- **RSS & Atom feeds** — site-wide and per-category/tag scoped feeds with
  autodiscovery.
- **Tags & categories** — post organization, browse pages, sidebar chips, and
  filtered home feeds.
- **Series** — ordered multi-part sequences with in-series prev/next
  navigation.
- **Nested comments** with reply support, threaded rendering, and moderation
  status.
- **Reader accounts** — register/login with a reader JWT, plus an account page
  (email, display name, password change).
- **Cloud bookmark sync** — local bookmarks merge to the cloud on sign-in and
  stay synced across devices.
- **Resume reading** — the post page remembers a signed-in reader's scroll
  position server-side and drops them back on return.
- **Reading streaks & activity heatmap** — `/history` shows current/longest
  consecutive-day streaks and a 52-week heatmap.
- **Reader notification inbox** — durable in-app read/unread list of new posts
  in followed series/categories, replies, and followed-thread comments
  .
- **Per-kind notification preferences** — silence any notification type from
  `/notifications`.
- **Tag follow** — follow a topic tag for new-post push + inbox rows
  .
- **Email notifications + weekly digest** — per-event emails and an optional
  weekly summary.
- **New-post Web Push** — category/all-new-posts browser push subscription
  .
- **Comment-thread subscription** — push when a comment is approved on a
  followed discussion.

#### Admin

- **Admin dashboard** with live/scheduled/draft post buckets, pending-comment
  queue, top-posts-by-views chart, and site-wide stats.
- **Post editor** with cover image, category/tag assignment, Markdown preview
  via MarkdownContent, schedule/draft/publish states, unsaved-changes guard,
  and autosave with 401 handling.
- **Media library** — browse every uploaded image (grid, preview, copy URL,
  in-use badge), delete unreferenced uploads, insert into the editor.
- **Editorial calendar** — publishing plan on a month grid with click-through
  to the editor.
- **Comments moderation** — pending/approved/rejected management with push
  alerts on new comments.
- **Backup & restore** — one portable JSON snapshot (categories, tags, series,
  posts, comments), restorable into an empty instance.
- **Data export** — posts/comments as CSV.
- **Series management** and **post_count** on categories/tags lists.
- **Reader management** and **reading analytics** with per-day readership
  trend + hot posts.

#### Platform

- **REST API** with typed Pydantic schemas, OpenAPI docs, and a consistent
  envelope (data + error + pagination metadata).
- **PostgreSQL support** as the production dialect (tsvector full-text search,
  advisory locks, naive-UTC storage) with a SQLite default for local dev.
- **Alembic migrations** auto-applied at startup (`alembic upgrade head`) with
  a drift-check gate in CI.
- **Rate limiting** on all endpoints (read/write/auth/register/search/comment/
  export) with per-endpoint overridable limits and trusted-proxy client IP
  recovery.
- **Full-text search, pinned posts, SEO** — Open Graph, JSON-LD, sitemap.
- **Docker Compose deployment** (PostgreSQL + backend + frontend behind a
  Nuxt proxy with nginx), GHCR image build + SSH deploy via GitHub Actions.
- **Dark mode** (system-preference aware), **TypeScript + Pydantic type
  safety**, and **i18n** (zh/en with locale-aware dates).

### Fixed

- Import history is idempotent under unique-key race conditions (retry once
  instead of 500).
- Reading-history clear can no longer be resurrected by a stale in-flight
  response.
- TOC anchors and heading deep links land on the correct section; modified
  clicks open in new tabs.
- Push subscribe is single-flight so a double-fired flow cannot paint a false
  "denied" app-wide.
- Search snippets/excerpts keep the XSS-safety contract on every fallback path
  .
- Reader write endpoints are rate-limited; dead-session follow controls drop
  the token and offer sign-in.
- Admin dashboard pending-comments card and header show the real global queue,
  not a page-local slice.
- Series episode reorder is single-flight.
- Stale unread-badge polls are dropped after a newer refresh.
- Media delete-path reference lookup is bounded with a targeted probe
  , and the media picker pager is disabled + single-flight during a
  page refetch.
- Thread-comment notification fan-out is batched — one flush+prune+commit, not
  O(followers) transactions.
- Bookmark folder re-assign failures surface instead of silently losing the
  folder.
- A stale in-flight unread-badge poll no longer overwrites a newer refresh.
- CI gates tightened: branch coverage gate is now actually enforced
  (previously latent), and the full backend suite runs against PostgreSQL.

### Security

- All authenticated reader mutations are rate-limited.
- Admin create/update write endpoints rate-limited.
- API proxy request body size bounded server-side and at the nginx edge.
- Numeric `post_id` bound to 64-bit range.
- FastAPI `/docs`, `/redoc`, `/openapi.json` not exposed at the public edge.
- Web Push / VAPID endpoints fail closed (503) when unconfigured; throwaway
  keys in CI so e2e never ships real credentials.
- Sendgrid/SMTP and Web Push credentials live strictly in environment
  variables.

### Performance

- Media reference map cached with post-write invalidation.
- Thread-comment fan-out batched to a single transaction.
- Feed cache keyed by full/excerpt flag to avoid body collisions.
- Static Nuxt SSR caching behind nginx (`proxy_cache`).
- Optimized queries for pending-count, feed, and dashboard stats.

[0.5.1]: https://github.com/pplmx/x-blog/releases/tag/v0.5.1
[0.5.0]: https://github.com/pplmx/x-blog/releases/tag/v0.5.0
[0.4.0]: https://github.com/pplmx/x-blog/releases/tag/v0.4.0
[0.3.0]: https://github.com/pplmx/x-blog/releases/tag/v0.3.0
[0.2.0]: https://github.com/pplmx/x-blog/releases/tag/v0.2.0
[0.1.0]: https://github.com/pplmx/x-blog/releases/tag/v0.1.0
