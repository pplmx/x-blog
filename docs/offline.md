# Offline reading and PWA caches

X-Blog's offline reading is a pure client-side PWA experience: no server
synchronization, no account required for explicit saves. The authoritative
implementation is `frontend/aura/public/sw.js`; UI lives in
`/bookmarks` (bookmarked posts + offline full-text search), the article action
bar (`OfflineSaveButton.vue`) and `/offline` (explicit offline library).

## Caches

| Cache                       | Owner                        | Max entries | Population                                                                                     |
| --------------------------- | ---------------------------- | ----------- | ---------------------------------------------------------------------------------------------- |
| `xblog-offline-v2`          | Service worker runtime cache | 60          | Every successful cacheable same-origin GET while online (network-first, offline fallback only) |
| `xblog-bookmarks-v1`        | Signed-in bookmarks          | 200         | Proactively warmed from `/bookmarks`; pruned on unbookmark; feeds offline full-text search     |
| `xblog-offline-posts-v1`    | Explicit offline saves       | 200         | Per-post `离线保存` action on any article (guest or signed-in); independent of bookmarks       |
| `xblog-offline-fallback-v1` | Static offline fallback page | 1           | `/offline.html` fetched and cached during service worker install                               |

- Each cached post stores its rendered HTML document plus referenced
  cacheable same-origin assets (`/_nuxt` chunks, stylesheets, images).
- HTML cache keys keep content-bearing query parameters for query-driven pages
  (home filters/pagination, search, archive, authors/readers, reviews, series
  `lang`), so `/?page=2` cannot overwrite `/` and `/search?q=beta` cannot serve
  cached `?q=alpha` results. Post detail normalizes to the shareable
  `bilingual=1` flag (tracking params are ignored), page detail drops query,
  and trailing slashes are normalized.
- Caches are bounded; the oldest entries are evicted when a cap is exceeded.
- Unbookmarking removes the cached post from `xblog-bookmarks-v1` from every
  surface (article/card button, `/bookmarks` row, or clear-all); pruning is
  centralized in `useBookmarkSync`.
- `/api/*`, `/admin*`, `/preview*`, `/rss/*`, `/feed.xml`, `/sitemap.xml`,
  cross-origin URLs and non-GET requests are never cached.
- While online the fetch handler is network-first, so cached copies are only
  used as an offline fallback. Fallback lookup order is runtime cache →
  bookmarks cache → explicit offline-posts cache.
- When an offline navigation matches none of those caches, the worker returns
  the cached `/offline.html` static page (bilingual message + links to `/` and
  `/offline`) instead of letting the browser show its network error. The HTML
  fallback is only used for `request.mode === "navigate"`; asset requests still
  reject with `Unreachable and not cached`.
- Explicit offline saves only accept `/posts/...` paths (validated again in the
  service worker on every message).
- `/offline` filters the saved library client-side by title or slug (case-
  insensitive, trimmed), shows the matched/total count while searching, and
  offers a clear action when nothing matches; no server or cache changes.
- `/offline` shows the runtime cache entry count separately and offers
  **清理临时缓存 / Clear temporary cache** while `xblog-offline-v2` has entries.
  Clearing deletes only that runtime cache through `CacheStorage.delete`; the
  explicit offline-posts, bookmarks, and static fallback caches are untouched.

## Install affordance

The footer shows **安装应用 / Install app** only when the browser captured a
`beforeinstallprompt` event (Chromium/Edge installable PWAs). The deferred
event is withheld until the reader clicks the button, which calls the native
prompt once; accepting, dismissing, `appinstalled`, or standalone display mode
hides the button again. Browsers without the event (for example Safari/iOS)
keep their native install flow and never see a duplicate banner. The plugin
captures the prompt during client boot without blocking the page.

## Update activation

Service worker updates wait instead of auto-activating: the `install` handler
precaches `/offline.html` but no longer calls `skipWaiting()`. On first install
the browser activates the worker normally (no banner). When a newer worker is
installed while an older controller is active, the app detects the waiting
worker (on boot, via `updatefound`/`statechange`, and on visibility changes
throttled to once per 30 minutes) and shows an app-wide, localized banner
(`ServiceWorkerUpdateBanner`).

- The banner never auto-reloads or activates the worker without an explicit
  click; **稍后 / Later** dismisses it until the next update signal.
- **立即刷新 / Refresh now** posts `{ type: "skip-waiting" }` to the waiting
  worker; the worker calls `skipWaiting()`, and the page reloads once on the
  next `controllerchange` so old page assets never mix with new responses.
- The banner uses `aria-live="polite"` (not `role="status"`), matching the
  app-wide notice convention.
- Manual update activation is a pure client change; the existing offline
  caches, message acks, and network-first fetch semantics are unchanged.

## Message protocol and acks

`useOfflinePosts` and `useOfflineBookmarks` talk to the service worker through
`postMessage`; requests that need a result transfer a `MessageChannel` port and
wait for the worker to reply `{ ok, cached, failed }` / `{ ok, removed }`
(20s timeout) instead of guessing completion with timers.

- `offline-save-posts` / `offline-remove-posts`: explicit offline library.
- `offline-precache` / `offline-unbookmark`: bookmark cache (pre-existing).
- `skip-waiting`: activate a waiting update after explicit user confirmation.

Explicit save metadata (slug, title, path, saved timestamp) lives in
`localStorage` under `xblog_offline_posts_v1`; the rendered content lives in
Cache Storage. Clearing browser data removes both. Removing an entry deletes
its metadata and cached post document from the explicit cache; shared hashed
`/_nuxt` assets stay until bounded eviction because they may serve other cached
posts.

## Failure and UX rules

- Saving requires network access to fetch the document; failure or offline
  save shows a localized inline error and leaves the post unsaved.
- `/offline` lists locally saved posts, distinguishes `已离线` from
  `需要重新保存` (metadata present but cache document missing/evicted), and
  offers refresh, re-save, remove and synthetic refresh-status actions. It also
  shows a best-effort storage summary: entry count across `xblog-*` caches plus
  `navigator.storage.estimate()` usage when available (hidden when neither is
  readable). On browsers without Service Worker/Cache Storage it shows an
  unsupported notice and disables save actions.
- `/bookmarks` automatically warms saved posts for signed-in readers and
  continues to offer offline full-text search over `xblog-bookmarks-v1`.
- Offline navigation must be a full document navigation (SW fallback serves the
  cached HTML); API JSON is intentionally never cached, so client-side SPA data
  fetches are not available offline. The offline management page hydrates its
  list from `localStorage` and the explicit cache on mount.

## Verification

- `frontend/aura/tests/sw.spec.ts` drives `public/sw.js` in a fake worker scope:
  bounded caches, path guards, message acks, cache order, routing and the
  install/navigation offline fallback.
- `tests/composables/useServiceWorkerUpdate.spec.ts` and
  `tests/components/ServiceWorkerUpdateBanner.spec.ts` cover waiting-worker
  detection, first-install suppression, visibility check throttling,
  `skip-waiting` activation/reload, apply disabling, dismiss/reset and
  accessible announcement.
- `tests/composables/useOfflinePosts.spec.ts`,
  `tests/components/OfflineSaveButton.spec.ts` and
  `tests/pages/offline.spec.ts` cover metadata filtering, timeouts, save/remove
  flows, resave states and UI failure feedback.
- `tests/sw.spec.ts` / `tests/composables/useOfflineBookmarks.spec.ts` cover the
  bookmark cache and existing offline search/draft slices.
- E2E: `e2e/offline-reading.spec.ts`, `e2e/pwa-bookmarks-offline.spec.ts` and
  `e2e/offline-saved-posts.spec.ts` plus `e2e/offline-fallback.spec.ts` run
  against the production preview build and the real service worker, including
  offline reload/reopen, removal, storage info and uncached-navigation fallback.
