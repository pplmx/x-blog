/**
 * Service worker (offline reading).
 *
 * Registered at /sw.js by usePushSubscription (navigator.serviceWorker.register
 * with the default classic scope "/") and, since then, app-wide by the
 * client plugin for offline reading. Jobs:
 *
 *   - "push": the push service delivered a message the backend encrypted for
 *     this subscription; parse the JSON payload and show a notification.
 *   - "notificationclick": focus the already-open matching tab, else open it.
 *   - "fetch": network-first, bounded runtime cache of successful same-origin
 *     GET responses (HTML documents, /_nuxt assets, images). The cache only
 *     ever serves as an OFFLINE fallback — while online every request still
 *     hits the network, so nothing served is ever stale. Visiting a post
 *     caches its document + chunks + images, so reloading it later without a
 *     connection renders the page. API, admin and feed endpoints are never
 *     cached (auth-heavy, volatile, or cheap).
 *   - "message" (offline bookmarks slice): the signed-in reader asks the SW
 *     to proactively cache their saved posts into a dedicated bookmarks cache
 *     (post document + its assets), so a bookmarked post reads offline even if
 *     it was never visited; unsaving a post prunes it. Only cacheable public
 *     post paths are ever stored — admin/API/feed remain excluded.
 *   - "message" (explicit offline posts): readers can save any post for offline
 *     reading into a separate device-local cache without bookmarking it. Jobs
 *     that carry a MessagePort reply with an { ok, cached/failed/removed } ack
 *     so callers do not guess completion with timers.
 *   - "install"/"fetch" fallback: the static /offline.html page is cached at
 *     install time; offline navigations whose document is not cached anywhere
 *     else are answered with that page instead of a browser network error.
 *   - Update activation: a newly installed worker waits instead of auto-skipping
 *     (first install still activates normally); the page shows an update banner
 *     and sends { type: "skip-waiting" } only after the reader clicks refresh.
 *
 * Kept dependency-free and self-contained (classic service workers cannot use
 * ES module import/export). The pure helpers here are exercised in vitest via
 * `tests/sw.spec.ts`, which loads this file with a fake `self`.
 */

/** Runtime offline cache: name + bounded entry count (LRU-ish via key order).
 *  Must match OFFLINE_RUNTIME_CACHE_NAME in composables/useOfflinePosts.ts. */
// v2: HTML cache keys now retain content-bearing query parameters; activation
// removes the legacy v1 cache whose path-only keys could hold a filtered view.
const OFFLINE_CACHE_NAME = "xblog-offline-v2";
const OFFLINE_CACHE_MAX = 60;

/**
 * Dedicated cache for the signed-in reader's bookmarked posts (PWA offline
 * slice). Unlike the runtime cache — which only stores pages the
 * reader happened to visit — this cache is proactively populated with the
 * reader's saved posts (post document + its assets) so a bookmarked post is
 * readable even if it was never visited. A post is pruned the moment it is
 * un-bookmarked, so the reader's saved set (and only that set) is what stays
 * available offline. Also bounded (LRU-ish via key order) so a large library
 * can't grow without bound; the cap only risks the earliest bookmarks.
 */
const BOOKMARKS_CACHE_NAME = "xblog-bookmarks-v1";
const BOOKMARKS_CACHE_MAX = 200;

/**
 * Explicitly saved offline posts (independent of bookmarks, available to
 * guests too). Kept separate so un-saving a bookmark never drops an explicitly
 * saved offline copy, and vice versa. Bounded like the other caches.
 */
const OFFLINE_POSTS_CACHE_NAME = "xblog-offline-posts-v1";
const OFFLINE_POSTS_CACHE_MAX = 200;

/** Shared static assets (JS/CSS/images/fonts) referenced by cached documents.
 *  Kept out of the post-document caps so a post with ten chunks does not
 *  consume eleven document slots and evict ten saved posts. */
const ASSETS_CACHE_NAME = "xblog-assets-v1";
const ASSETS_CACHE_MAX = 300;

/** Static fallback document for uncached offline navigations. */
const OFFLINE_FALLBACK_CACHE_NAME = "xblog-offline-fallback-v1";
const OFFLINE_FALLBACK_URL = "/offline.html";

/** Parse the notification payload; malformed/empty payloads degrade to {}. */
function parsePushPayload(raw) {
	try {
		return raw ? JSON.parse(raw) : {};
	} catch {
		return {};
	}
}

/** Resolve a same-origin click target, rejecting protocol-relative, backslash,
 *  control-split and cross-origin URLs. Returns a root-relative path. */
function normalizeClickUrl(data) {
	const raw = data && typeof data.url === "string" ? data.url : "/";
	try {
		const url = new URL(raw, self.location.origin);
		if (url.origin !== self.location.origin) return "/";
		const path = `${url.pathname}${url.search}${url.hash}`;
		return path.startsWith("/") ? path : "/";
	} catch {
		return "/";
	}
}

/**
 * Canonical URL for a cached HTML document: no hash, no trailing slash.
 *
 * Most pages render query-driven state (home filters/pagination, search q,
 * archive year/month, author/reader tabs, review month/year), so their full
 * query stays in the cache key and variants never overwrite each other.
 * Post detail pages only vary by the shareable `bilingual=1` toggle (tracking
 * params are noise), page detail has no content-bearing query, and series
 * detail only varies by `lang`; those normalize to the meaningful subset so
 * shared tracking links still hit the saved document.
 */
function canonicalDocumentUrl(url) {
	const canonical = new URL(url.href);
	canonical.hash = "";
	if (canonical.pathname.length > 1 && canonical.pathname.endsWith("/")) {
		canonical.pathname = canonical.pathname.replace(/\/+$/, "");
	}
	const path = canonical.pathname;
	if (/^\/posts\/[^/]+$/.test(path)) {
		canonical.search = canonical.searchParams.get("bilingual") === "1" ? "?bilingual=1" : "";
	} else if (/^\/pages\/[^/]+$/.test(path)) {
		canonical.search = "";
	} else if (/^\/series\/[^/]+$/.test(path)) {
		const lang = canonical.searchParams.get("lang");
		canonical.search = lang === "zh" || lang === "en" ? `?lang=${lang}` : "";
	}
	return canonical;
}

function isDocumentRequest(url) {
	return url.pathname.startsWith("/posts/") || url.pathname === "/" || !isAssetUrl(url);
}

function isAssetUrl(url) {
	if (
		url.pathname.startsWith("/_nuxt/") ||
		url.pathname.startsWith("/static/") ||
		url.pathname.startsWith("/icons/") ||
		url.pathname === "/logo.png"
	) {
		return true;
	}
	return /\.(?:js|mjs|css|woff2?|ttf|otf|png|jpe?g|gif|webp|avif|svg|ico)$/i.test(url.pathname);
}

/** Only cache complete, basic, non-private 200 responses. */
function isCacheableResponse(response) {
	if (!response || !response.ok) return false;
	if (typeof response.status === "number" && response.status !== 200) return false;
	if (response.type === "opaque" || response.type === "error") return false;
	const headers = response.headers;
	if (headers && typeof headers.get === "function") {
		const cacheControl = headers.get("cache-control") ?? "";
		if (/(?:^|,)\s*(?:no-store|private)\b/i.test(cacheControl)) return false;
		if (headers.get("set-cookie")) return false;
	}
	return true;
}

// Per-cache mutation chains. Every put/delete for a cache runs through the
// same queue so parallel precache assets and unbookmark/prune messages cannot
// interleave a key snapshot with a concurrent write and leave the cache over
// cap or resurrect a removed post.
const cacheQueues = new Map();
function runCacheTask(cacheName, task) {
	const previous = cacheQueues.get(cacheName) ?? Promise.resolve();
	const run = previous.catch(() => {}).then(task);
	cacheQueues.set(
		cacheName,
		run.catch(() => {}),
	);
	return run;
}

/**
 * Whether a same-origin URL path belongs in any offline cache: outside the
 * API/admin/feed surface. Shared by the runtime fetch path and the bookmarks
 * precache so a single rule decides what may be stored offline — API JSON,
 * the admin console, and RSS/sitemap (auth-heavy, volatile, or cheap) are
 * never cached.
 */
const TOKEN_PATHS = [
	"/reset-password",
	"/email-change",
	"/newsletter/confirm",
	"/newsletter/unsubscribe",
	"/comment-subscribe/confirm",
	"/comment-subscribe/unsubscribe",
	"/comment-manage",
	"/comment-reply-unsubscribe",
];

function isTokenBearingPath(pathname) {
	const lower = pathname.toLowerCase();
	if (TOKEN_PATHS.some((prefix) => lower === prefix || lower.startsWith(`${prefix}/`))) {
		return true;
	}
	return false;
}

/** Any request carrying a `token` query parameter is never cacheable. */
function hasTokenQuery(url) {
	for (const key of url.searchParams.keys()) {
		if (key.toLowerCase().includes("token")) return true;
	}
	return false;
}

function isCacheablePath(pathname) {
	if (
		pathname.startsWith("/api/") ||
		pathname.startsWith("/admin") ||
		// Preview URLs contain a bearer-like token and render unpublished draft
		// bodies; revoked/expired links must never be served from Cache Storage.
		pathname.startsWith("/preview") ||
		// Password reset, email change, newsletter/comment confirmation,
		// management and unsubscribe routes carry bearer tokens in the path.
		isTokenBearingPath(pathname)
	) {
		return false;
	}
	if (pathname.startsWith("/rss/") || pathname === "/feed.xml" || pathname === "/sitemap.xml") {
		return false;
	}
	return true;
}

function isCacheableUrl(url) {
	return !hasTokenQuery(url) && isCacheablePath(url.pathname);
}

/**
 * Whether a request belongs in an offline cache: a successful-able same-origin
 * GET outside the API/admin/feed surface. Everything else (POSTs, cross-origin,
 * API JSON, admin console, RSS/sitemap) passes straight through untouched.
 */
function isCacheableRequest(request) {
	if (request.method !== "GET") return false;
	let url;
	try {
		url = new URL(request.url);
	} catch {
		return false;
	}
	if (url.origin !== self.location.origin) return false;
	return isCacheableUrl(url);
}

/** Store one response in a bounded cache without re-entering the cache queue.
 *  Deleting before put refreshes key order (LRU-ish) and the loop evicts
 *  however many stale entries are needed to return to the cap. */
async function putBoundedLocked(cache, maxEntries, key, response) {
	if (!isCacheableResponse(response)) return false;
	const copy = response.clone();
	await cache.delete(key).catch(() => {});
	await cache.put(key, copy);
	const keys = await cache.keys();
	while (keys.length > maxEntries) {
		const oldest = keys.shift();
		if (!oldest) break;
		await cache.delete(oldest.url);
	}
	return true;
}

async function putBounded(cacheName, maxEntries, url, response) {
	if (!isCacheableResponse(response)) return false;
	const key = typeof url === "string" ? url : url.href;
	const copy = response.clone();
	return runCacheTask(cacheName, async () => {
		const cache = await self.caches.open(cacheName);
		await cache.delete(key).catch(() => {});
		await cache.put(key, copy);
		const keys = await cache.keys();
		while (keys.length > maxEntries) {
			const oldest = keys.shift();
			if (!oldest) break;
			await cache.delete(oldest.url);
		}
		return true;
	});
}

async function cacheSuccessfulResponse(requestUrl, response) {
	if (!isCacheableResponse(response)) return;
	let url;
	try {
		url = new URL(requestUrl);
	} catch {
		return;
	}
	if (isAssetUrl(url)) {
		await putBounded(ASSETS_CACHE_NAME, ASSETS_CACHE_MAX, url.href, response);
		return;
	}
	const key = canonicalDocumentUrl(url).href;
	await putBounded(OFFLINE_CACHE_NAME, OFFLINE_CACHE_MAX, key, response);
}

/** Read one named cache with optional query/Vary ignoring, tolerating the
 *  older test fake that only implements CacheStorage.match. */
async function matchNamedCache(cacheName, request, options) {
	try {
		const cache = await self.caches.open(cacheName);
		if (cache && typeof cache.match === "function") {
			const exact = await cache.match(request);
			if (exact) return exact;
			if (options) return await cache.match(request, options);
			return undefined;
		}
		if (typeof self.caches.match === "function") {
			return await self.caches.match(request, { ...options, cacheName });
		}
	} catch {
		/* try the next cache */
	}
	return undefined;
}

function offlineFallbackUrl() {
	return new URL(OFFLINE_FALLBACK_URL, self.location.origin).href;
}

/**
 * Cache the static fallback page during install. Failure is non-fatal (the SW
 * still activates; navigations just fall back to the browser error).
 */
async function precacheOfflineFallback() {
	try {
		const url = offlineFallbackUrl();
		const response = await fetch(url, { credentials: "same-origin", cache: "reload" });
		if (!response?.ok) return;
		const cache = await self.caches.open(OFFLINE_FALLBACK_CACHE_NAME);
		await cache.put(url, response.clone());
	} catch {
		/* offline at install time — retry on next SW update */
	}
	try {
		// Precache the offline library shell too: the fallback page links to
		// /offline, and without a cached shell an offline navigation to it
		// would bounce back to the same fallback forever.
		const shellUrl = new URL("/offline", self.location.origin).href;
		const response = await fetch(shellUrl, { credentials: "same-origin", cache: "reload" });
		if (!response?.ok) return;
		const key = canonicalDocumentUrl(new URL(shellUrl)).href;
		await putBounded(OFFLINE_CACHE_NAME, OFFLINE_CACHE_MAX, key, response);
	} catch {
		/* offline at install time — retry on next SW update */
	}
}

/**
 * Network-first with offline cache fallback. While online every request hits
 * the network (so the page is always fresh) and a successful response is
 * written to the cache fire-and-forget; when the network is unreachable the
 * last good copy is served from cache, and uncached navigations get the
 * static offline fallback page.
 */
async function fetchWithOfflineFallback(event) {
	const request = event.request;
	try {
		const networkResponse = await fetch(request);
		if (isCacheableRequest(request) && isCacheableResponse(networkResponse)) {
			event.waitUntil(cacheSuccessfulResponse(request.url, networkResponse.clone()));
		}
		return networkResponse;
	} catch (error) {
		if (error && error.name === "AbortError") throw error;
		if (isCacheableRequest(request)) {
			let url;
			try {
				url = new URL(request.url);
			} catch {
				url = null;
			}
			const isPostDoc = url && isDocumentRequest(url);
			const cacheOrder =
				request.mode === "navigate" && isPostDoc
					? [BOOKMARKS_CACHE_NAME, OFFLINE_POSTS_CACHE_NAME, OFFLINE_CACHE_NAME, ASSETS_CACHE_NAME]
					: url && isAssetUrl(url)
						? [
								ASSETS_CACHE_NAME,
								OFFLINE_CACHE_NAME,
								BOOKMARKS_CACHE_NAME,
								OFFLINE_POSTS_CACHE_NAME,
							]
						: [
								OFFLINE_CACHE_NAME,
								BOOKMARKS_CACHE_NAME,
								OFFLINE_POSTS_CACHE_NAME,
								ASSETS_CACHE_NAME,
							];
			for (const cacheName of cacheOrder) {
				const cached = await matchNamedCache(cacheName, request);
				if (cached) return cached;
			}
			// Trailing slashes and Vary: Accept must not hide a saved document.
			// The canonical key keeps content-bearing query params intact for
			// query-driven pages (and normalizes post/page/series detail), so we
			// must NOT use ignoreSearch here — `/search?q=beta` must never serve
			// the cached `/search?q=alpha` document.
			if (url && isDocumentRequest(url)) {
				const canonical = canonicalDocumentUrl(url).href;
				for (const cacheName of cacheOrder) {
					const cached = await matchNamedCache(cacheName, canonical, { ignoreVary: true });
					if (cached) return cached;
				}
			}
		}
		if (request.mode === "navigate") {
			try {
				const fallback = await matchNamedCache(OFFLINE_FALLBACK_CACHE_NAME, offlineFallbackUrl());
				if (fallback) return fallback;
			} catch {
				/* fall through to the normal offline error */
			}
		}
		throw new Error("Unreachable and not cached");
	}
}

// --- Bookmarked-post offline precache (PWA slice) ----------------------------

/**
 * Validate a path a message/asset hands us, resolving it to an absolute URL
 * when it is a safe, cacheable, same-origin URL. Returns null otherwise.
 * This is the single gate against accidentally caching admin/API/sensitive
 * pages — even though the client only sends reader post paths, we re-check
 * every candidate here (a compromised/misbehaving client cannot slip an
 * admin or /api URL past us).
 */
function toSafeCacheUrl(raw, baseUrl) {
	if (typeof raw !== "string" || raw === "") return null;
	if (raw.startsWith("data:") || raw.startsWith("//")) return null;
	let url;
	try {
		url = new URL(raw, baseUrl);
	} catch {
		return null;
	}
	if (url.origin !== self.location.origin) return null;
	if (!isCacheableUrl(url)) return null;
	return url;
}

/** Parse attributes from an HTML tag body (quoted or unquoted). */
function parseTagAttributes(source) {
	const attrs = {};
	const re = /\b(src|href|srcset|rel)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/gi;
	let match = re.exec(source);
	while (match !== null) {
		attrs[match[1].toLowerCase()] = match[2] ?? match[3] ?? match[4] ?? "";
		match = re.exec(source);
	}
	return attrs;
}

function collectSrcsetUrls(value, push) {
	for (const candidate of value.split(",")) {
		const first = candidate.trim().split(/\s+/)[0];
		if (first) push(first);
	}
}

/**
 * Discover render-critical same-origin assets from an SSR HTML document.
 * Only real asset tags are consulted: anchors and canonical/alternate links
 * are deliberately ignored so precaching one post never caches other pages.
 */
function extractAssetUrls(html, baseUrl) {
	const seen = new Set();
	const out = [];
	const push = (raw) => {
		const url = toSafeCacheUrl(raw, baseUrl);
		if (!url || seen.has(url.href)) return;
		seen.add(url.href);
		out.push(url);
	};
	const tagRe = /<(script|link|img|source)\b([^>]*)>/gi;
	let match = tagRe.exec(html);
	while (match !== null) {
		const tag = match[1].toLowerCase();
		const attrs = parseTagAttributes(match[2] ?? "");
		if (tag === "script") {
			if (attrs.src) push(attrs.src);
		} else if (tag === "link") {
			const rel = (attrs.rel ?? "").toLowerCase().split(/\s+/);
			const assetRel = rel.some((token) =>
				["stylesheet", "modulepreload", "preload", "prefetch", "icon", "apple-touch-icon"].includes(
					token,
				),
			);
			if (assetRel && attrs.href) push(attrs.href);
		} else if (tag === "img") {
			if (attrs.src) push(attrs.src);
			if (attrs.srcset) collectSrcsetUrls(attrs.srcset, push);
		} else if (tag === "source") {
			if (attrs.src) push(attrs.src);
			if (attrs.srcset) collectSrcsetUrls(attrs.srcset, push);
		}
		match = tagRe.exec(html);
	}
	return out;
}

/**
 * Fetch a bookmarked post document AND its render-critical assets and store
 * them in the bounded document/assets caches. Runs under the target cache's
 * mutation queue so an unbookmark cannot interleave and resurrect the post.
 */
async function precachePostLocked(
	path,
	cacheName,
	maxEntries,
	{ postsOnly = false } = {},
	shared = { seenAssets: new Set(), assetCache: null },
) {
	const url = toSafeCacheUrl(path, self.location.origin);
	if (!url) return false;
	if (postsOnly && !url.pathname.startsWith("/posts/")) return false;
	const docUrl = canonicalDocumentUrl(url);
	let resp;
	try {
		resp = await fetch(docUrl.href, { credentials: "same-origin" });
	} catch {
		return false;
	}
	if (!isCacheableResponse(resp)) return false;
	let cache;
	try {
		cache = await self.caches.open(cacheName);
	} catch {
		return false;
	}
	try {
		await putBoundedLocked(cache, maxEntries, docUrl.href, resp.clone());
	} catch {
		return false;
	}
	let text = "";
	try {
		text = await resp.clone().text();
	} catch {
		return true;
	}
	const assets = extractAssetUrls(text, docUrl.href);
	// Bounded fan-out: four asset requests at a time, each isolated. Public
	// content-hashed /_nuxt chunks are checked cache-first and shared across the
	// whole precache list so N saved posts never re-download the same chunk N
	// times.
	for (let i = 0; i < assets.length; i += 4) {
		await Promise.all(
			assets.slice(i, i + 4).map(async (assetUrl) => {
				if (shared.seenAssets.has(assetUrl.href)) return;
				const immutable = assetUrl.pathname.startsWith("/_nuxt/");
				if (immutable && shared.assetCache) {
					try {
						if (await shared.assetCache.match(assetUrl.href)) {
							shared.seenAssets.add(assetUrl.href);
							return;
						}
					} catch {
						/* fall through to network */
					}
				}
				try {
					const assetResp = await fetch(assetUrl.href, { credentials: "same-origin" });
					if (isCacheableResponse(assetResp)) {
						await putBounded(ASSETS_CACHE_NAME, ASSETS_CACHE_MAX, assetUrl.href, assetResp);
						shared.seenAssets.add(assetUrl.href);
					}
				} catch {
					/* skip un-fetchable asset */
				}
			}),
		);
	}
	return true;
}

/** Precache every requested post path, serialized per target cache. */
async function precachePostList(paths, cacheName, maxEntries, options) {
	const result = { cached: [], failed: [] };
	if (!Array.isArray(paths)) return result;
	const shared = { seenAssets: new Set(), assetCache: null };
	const seenDocs = new Set();
	await runCacheTask(cacheName, async () => {
		// Open the assets cache *inside* the mutation queue so a later
		// unbookmark queued behind this precache always runs after the writes.
		try {
			shared.assetCache = await self.caches.open(ASSETS_CACHE_NAME);
		} catch {
			/* cache-first lookup disabled; network fetch still caches via putBounded */
		}
		for (const path of paths) {
			const url = toSafeCacheUrl(path, self.location.origin);
			if (url) {
				const docKey = canonicalDocumentUrl(url).href;
				if (seenDocs.has(docKey)) continue;
				seenDocs.add(docKey);
			}
			const ok = await precachePostLocked(path, cacheName, maxEntries, options, shared);
			if (ok) result.cached.push(path);
			else result.failed.push(path);
		}
	});
	return result;
}

async function precacheBookmarks(paths) {
	return precachePostList(paths, BOOKMARKS_CACHE_NAME, BOOKMARKS_CACHE_MAX, { postsOnly: true });
}

async function saveOfflinePosts(paths) {
	return precachePostList(paths, OFFLINE_POSTS_CACHE_NAME, OFFLINE_POSTS_CACHE_MAX, {
		postsOnly: true,
	});
}

/** Remove unsaved post documents, matching canonical query/trailing-slash variants. */
async function removePostsFromCache(paths, cacheName) {
	const removed = [];
	if (!Array.isArray(paths)) return removed;
	const drop = new Set();
	for (const path of paths) {
		const url = toSafeCacheUrl(path, self.location.origin);
		if (url) drop.add(canonicalDocumentUrl(url).href);
	}
	await runCacheTask(cacheName, async () => {
		let cache;
		try {
			cache = await self.caches.open(cacheName);
		} catch {
			return;
		}
		const keys = await cache.keys();
		for (const key of keys) {
			let keyUrl;
			try {
				keyUrl = new URL(key.url);
			} catch {
				continue;
			}
			if (drop.has(canonicalDocumentUrl(keyUrl).href)) {
				await cache.delete(key.url);
				removed.push(keyUrl.pathname);
			}
		}
	});
	return removed;
}

async function unbookmarkPosts(paths) {
	return removePostsFromCache(paths, BOOKMARKS_CACHE_NAME);
}

async function removeOfflinePosts(paths) {
	return removePostsFromCache(paths, OFFLINE_POSTS_CACHE_NAME);
}

/** Reply on the transferred MessagePort when the caller supplied one. */
function ackMessage(event, payload) {
	const port = event?.ports && event.ports[0];
	if (!port || typeof port.postMessage !== "function") return;
	try {
		port.postMessage(payload);
	} catch {
		/* client navigated away */
	}
}

async function runOfflineTask(event, task) {
	try {
		ackMessage(event, { ok: true, ...(await task()) });
	} catch {
		ackMessage(event, { ok: false });
	}
}

/**
 * Handle a page → SW message.
 *  - { type: "offline-precache",  posts: string[] } — cache each saved post.
 *  - { type: "offline-unbookmark", posts: string[] } — drop unsaved posts.
 *  - { type: "offline-save-posts", posts: string[] } — cache explicit offline posts.
 *  - { type: "offline-remove-posts", posts: string[] } — drop explicit offline posts.
 *  - { type: "skip-waiting" } — activate a waiting update on explicit user action.
 * All tasks ack on event.ports[0] when the sender transfers a MessagePort.
 */
function handleMessage(event) {
	const data = event?.data;
	if (!data || typeof data !== "object") return;
	if (data.type === "skip-waiting") {
		const activation = Promise.resolve(self.skipWaiting());
		if (typeof event?.waitUntil === "function") event.waitUntil(activation);
		return;
	}
	if (data.type === "offline-precache") {
		event.waitUntil(runOfflineTask(event, () => precacheBookmarks(data.posts)));
	} else if (data.type === "offline-unbookmark") {
		event.waitUntil(
			runOfflineTask(event, async () => ({ removed: await unbookmarkPosts(data.posts) })),
		);
	} else if (data.type === "offline-save-posts") {
		event.waitUntil(runOfflineTask(event, () => saveOfflinePosts(data.posts)));
	} else if (data.type === "offline-remove-posts") {
		event.waitUntil(
			runOfflineTask(event, async () => ({ removed: await removeOfflinePosts(data.posts) })),
		);
	}
}

if (typeof self !== "undefined") {
	self.addEventListener("install", (event) => {
		if (typeof event?.waitUntil === "function") {
			event.waitUntil(precacheOfflineFallback());
		}
	});

	self.addEventListener("activate", (event) => {
		// Delete any stale xblog-* cache (including old runtime/asset schema
		// versions) while retaining the current set. Guarded so an unavailable
		// CacheStorage cannot fail activation and strand an update.
		event.waitUntil(
			(async () => {
				try {
					const names = await self.caches?.keys?.();
					if (!names) return;
					const current = new Set([
						OFFLINE_CACHE_NAME,
						BOOKMARKS_CACHE_NAME,
						OFFLINE_POSTS_CACHE_NAME,
						ASSETS_CACHE_NAME,
						OFFLINE_FALLBACK_CACHE_NAME,
					]);
					await Promise.all(
						names
							.filter((name) => name.startsWith("xblog-") && !current.has(name))
							.map((name) => self.caches.delete(name)),
					);
				} catch {
					/* cleanup is best-effort; activation must still complete */
				}
			})(),
		);
		event.waitUntil(self.clients.claim());
	});

	self.addEventListener("message", handleMessage);

	self.addEventListener("push", (event) => {
		const data = parsePushPayload(event.data ? event.data.text() : null);
		const title = typeof data.title === "string" && data.title ? data.title : "X-Blog";
		const options = {
			body: typeof data.body === "string" ? data.body : "",
			icon: "/logo.png",
			badge: "/logo.png",
			data: { url: normalizeClickUrl(data) },
		};
		event.waitUntil(self.registration.showNotification(title, options));
	});

	self.addEventListener("notificationclick", (event) => {
		event.notification.close();
		const url = normalizeClickUrl(event.notification.data || {});
		event.waitUntil(
			self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clientList) => {
				for (const client of clientList) {
					try {
						const clientUrl = new URL(client.url);
						if (
							clientUrl.origin === self.location.origin &&
							`${clientUrl.pathname}${clientUrl.search}${clientUrl.hash}` === url
						) {
							return client.focus();
						}
					} catch {
						/* malformed client URL */
					}
				}
				return self.clients.openWindow(url);
			}),
		);
	});

	// Offline reading: take over cacheable requests. Requests we
	// do not respondWith here (API/admin/feeds/external) flow to the browser
	// network untouched.
	self.addEventListener("fetch", (event) => {
		if (!isCacheableRequest(event.request)) return;
		event.respondWith(fetchWithOfflineFallback(event));
	});
}
