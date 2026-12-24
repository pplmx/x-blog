/**
 * Service worker behavior tests.
 *
 * Classic service workers cannot import/export, so this loads public/sw.js
 * in a fake `self` scope and drives its registered event handlers directly:
 * push (payload parsing -> showNotification, malformed payloads degrade) and
 * notificationclick (focus the matching tab, else open the URL). The handler
 * registration itself is also the syntax check for the SW file.
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { flushPromises } from "@vue/test-utils";

import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import {
	OFFLINE_BOOKMARKS_CACHE,
	OFFLINE_BOOKMARKS_CACHE_MAX,
} from "~~/composables/useOfflineBookmarks";
import {
	OFFLINE_ASSETS_CACHE_MAX,
	OFFLINE_ASSETS_CACHE_NAME,
	OFFLINE_POSTS_CACHE_MAX,
	OFFLINE_POSTS_CACHE_NAME,
	OFFLINE_RUNTIME_CACHE_MAX,
	OFFLINE_RUNTIME_CACHE_NAME,
} from "~~/composables/useOfflinePosts";

type EventHandler = (event: unknown) => void;

function loadServiceWorker(overrides: Record<string, unknown> = {}) {
	// vitest transforms test files so import.meta.url is not a file:// URL;
	// resolve against the package root (vitest runs from frontend/aura).
	const source = readFileSync(resolve(process.cwd(), "public/sw.js"), "utf8");
	const handlers: Record<string, EventHandler> = {};
	const clients = {
		matchAll: vi.fn(),
		openWindow: vi.fn().mockResolvedValue(undefined),
		claim: vi.fn(),
	};
	const registration = { showNotification: vi.fn().mockResolvedValue(undefined) };
	const self = {
		addEventListener: (type: string, fn: EventHandler) => {
			handlers[type] = fn;
		},
		skipWaiting: vi.fn(),
		clients,
		registration,
		location: { origin: "https://blog.example.com" },
		...overrides,
	};
	// Evaluate the classic SW with `self` bound to the fake scope.
	new Function("self", source)(self);
	return { handlers, clients, registration, skipWaiting: self.skipWaiting };
}

// Capture the promise the handler hands to event.waitUntil so tests can await
// the async matchAll/… callback chain before asserting on it.
let lastWaitUntil: Promise<unknown> | undefined;
const waitUntil = (p: Promise<unknown> | undefined): Promise<unknown> | undefined => {
	lastWaitUntil = p;
	return p;
};
const flushWaitUntil = async () => {
	await lastWaitUntil;
	lastWaitUntil = undefined;
};

describe("service worker (public/sw.js)", () => {
	it("claims clients on activation without auto-skipping a waiting update", () => {
		const { handlers, clients, skipWaiting } = loadServiceWorker();
		handlers.install?.({});
		expect(skipWaiting).not.toHaveBeenCalled();
		handlers.activate?.({ waitUntil });
		expect(clients.claim).toHaveBeenCalled();
	});

	it("activates a waiting update only when the page sends skip-waiting", async () => {
		const { handlers, skipWaiting } = loadServiceWorker();
		handlers.install?.({});
		expect(skipWaiting).not.toHaveBeenCalled();
		handlers.message?.({ data: { type: "skip-waiting" }, waitUntil });
		await flushWaitUntil();
		expect(skipWaiting).toHaveBeenCalledTimes(1);
	});

	it("shows a notification from the push payload with a normalized click URL", () => {
		const { handlers, registration } = loadServiceWorker();
		const event = {
			data: {
				text: () => JSON.stringify({ title: "新文章", body: "快来看", url: "/posts/hello" }),
			},
			waitUntil,
		};
		handlers.push?.(event);
		expect(registration.showNotification).toHaveBeenCalledWith(
			"新文章",
			expect.objectContaining({
				body: "快来看",
				icon: "/logo.png",
				data: { url: "/posts/hello" },
			}),
		);
	});

	it("degrades an empty or malformed payload to a default notification", () => {
		const { handlers, registration } = loadServiceWorker();
		handlers.push?.({ data: { text: () => "not json" }, waitUntil });
		expect(registration.showNotification).toHaveBeenCalledWith(
			"X-Blog",
			expect.objectContaining({ body: "", data: { url: "/" } }),
		);
	});

	it("rejects a protocol-relative click target (falls back to /)", () => {
		const { handlers, registration } = loadServiceWorker();
		handlers.push?.({
			data: { text: () => JSON.stringify({ title: "x", url: "//evil.example.com" }) },
			waitUntil,
		});
		expect(registration.showNotification).toHaveBeenCalledWith(
			"x",
			expect.objectContaining({ data: { url: "/" } }),
		);
	});

	it("rejects backslash-smuggled notification click targets", () => {
		const { handlers, registration } = loadServiceWorker();
		handlers.push?.({
			data: { text: () => JSON.stringify({ title: "x", url: "/\\evil.example.com" }) },
			waitUntil,
		});
		expect(registration.showNotification).toHaveBeenCalledWith(
			"x",
			expect.objectContaining({ data: { url: "/" } }),
		);
	});

	it("notificationclick focuses an already-open matching tab", async () => {
		const { handlers, clients } = loadServiceWorker();
		const focus = vi.fn().mockResolvedValue(undefined);
		clients.matchAll.mockResolvedValue([
			{ url: "https://blog.example.com/about" },
			{ url: "https://blog.example.com/posts/hello", focus },
		]);
		const event = {
			notification: { close: vi.fn(), data: { url: "/posts/hello" } },
			waitUntil,
		};
		handlers.notificationclick?.(event);
		await flushWaitUntil();
		expect(focus).toHaveBeenCalled();
		expect(clients.openWindow).not.toHaveBeenCalled();
	});

	it("notificationclick opens the URL when no tab matches", async () => {
		const { handlers, clients } = loadServiceWorker();
		clients.matchAll.mockResolvedValue([{ url: "https://blog.example.com/about" }]);
		const event = {
			notification: { close: vi.fn(), data: { url: "/posts/hello" } },
			waitUntil,
		};
		handlers.notificationclick?.(event);
		await flushWaitUntil();
		expect(clients.openWindow).toHaveBeenCalledWith("/posts/hello");
	});
});

describe("service worker offline cache ", () => {
	const origin = "https://blog.example.com";
	const location = { origin };
	// Shared fake CacheStorage: put/match/key-sets against a URL-keyed Map, so
	// the SW's open()/keys()/delete() bookkeeping is observable.
	const cacheStore = new Map<string, unknown>();
	const caches = {
		open: vi.fn(async () => ({
			put: vi.fn(async (url: string, resp: unknown) => cacheStore.set(url, resp)),
			keys: vi.fn(async () => Array.from(cacheStore.keys()).map((url) => ({ url }))),
			delete: vi.fn(async (url: string) => cacheStore.delete(url)),
		})),
		match: vi.fn(async (req: unknown) => {
			const url = typeof req === "string" ? req : (req as { url: string }).url;
			return cacheStore.get(url);
		}),
	};

	function okResponse() {
		return { ok: true, clone: () => okResponse() } as unknown as Response;
	}
	function request(url: string, method = "GET") {
		return { method, url, mode: "navigate" } as unknown as Request;
	}
	/** Drive the SW's fetch handler and return the respondWith/waitUntil refs. */
	function driveFetch(
		handlers: Record<string, EventHandler>,
		req: unknown,
		rw: (p: Promise<unknown>) => void,
		wu: EventHandler = vi.fn(),
	) {
		handlers.fetch?.({ request: req, respondWith: rw, waitUntil: wu });
	}

	beforeEach(() => cacheStore.clear());
	afterEach(() => vi.unstubAllGlobals());

	it("keeps query-driven page variants separate in the offline cache", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const home = okResponse();
		const pageTwo = okResponse();
		vi.stubGlobal(
			"fetch",
			vi.fn((request: Request) =>
				Promise.resolve(request.url.endsWith("?page=2") ? pageTwo : home),
			),
		);
		for (const url of [`${origin}/`, `${origin}/?page=2`]) {
			const waits: Promise<unknown>[] = [];
			let served: Promise<unknown> | undefined;
			driveFetch(
				handlers,
				request(url),
				(p) => (served = p),
				(p) => waits.push(p as Promise<unknown>),
			);
			await vi.waitFor(() => expect(waits.length).toBeGreaterThan(0));
			await Promise.all([served, ...waits]);
		}
		expect(cacheStore.has(`${origin}/`)).toBe(true);
		expect(cacheStore.has(`${origin}/?page=2`)).toBe(true);

		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		for (const url of [`${origin}/`, `${origin}/?page=2`]) {
			let served: Promise<unknown> | undefined;
			driveFetch(handlers, request(url), (p) => (served = p));
			await expect(served).resolves.toBe(cacheStore.get(url));
		}
	});

	it("does not serve cached search results for a different query offline", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const alpha = okResponse();
		vi.stubGlobal("fetch", vi.fn().mockResolvedValue(alpha));
		const waits: Promise<unknown>[] = [];
		let served: Promise<unknown> | undefined;
		driveFetch(
			handlers,
			request(`${origin}/search?q=alpha`),
			(p) => (served = p),
			(p) => waits.push(p as Promise<unknown>),
		);
		await vi.waitFor(() => expect(waits.length).toBeGreaterThan(0));
		await Promise.all([served, ...waits]);
		expect(cacheStore.has(`${origin}/search?q=alpha`)).toBe(true);

		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		let beta: Promise<unknown> | undefined;
		driveFetch(handlers, request(`${origin}/search?q=beta`), (p) => (beta = p));
		await expect(beta).rejects.toThrow("Unreachable and not cached");
	});

	it("normalizes post detail query variants without aliasing bilingual or other pages", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const base = okResponse();
		const bilingual = okResponse();
		vi.stubGlobal("fetch", vi.fn().mockResolvedValue(base));
		const warm = async (url: string, response: unknown) => {
			vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
			const waits: Promise<unknown>[] = [];
			let served: Promise<unknown> | undefined;
			driveFetch(
				handlers,
				request(url),
				(p) => (served = p),
				(p) => waits.push(p as Promise<unknown>),
			);
			await vi.waitFor(() => expect(waits.length).toBeGreaterThan(0));
			await Promise.all([served, ...waits]);
		};
		await warm(`${origin}/posts/hello`, base);
		expect(cacheStore.has(`${origin}/posts/hello`)).toBe(true);

		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		let sharedVariant: Promise<unknown> | undefined;
		driveFetch(
			handlers,
			request(`${origin}/posts/hello?utm_source=feed`),
			(p) => (sharedVariant = p),
		);
		await expect(sharedVariant).resolves.toBe(cacheStore.get(`${origin}/posts/hello`));

		let bilingualMiss: Promise<unknown> | undefined;
		driveFetch(handlers, request(`${origin}/posts/hello?bilingual=1`), (p) => (bilingualMiss = p));
		await expect(bilingualMiss).rejects.toThrow("Unreachable and not cached");

		await warm(`${origin}/posts/hello?bilingual=1&utm_source=feed`, bilingual);
		expect(cacheStore.has(`${origin}/posts/hello?bilingual=1`)).toBe(true);
		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		let bilingualHit: Promise<unknown> | undefined;
		driveFetch(handlers, request(`${origin}/posts/hello?bilingual=1`), (p) => (bilingualHit = p));
		await expect(bilingualHit).resolves.toBe(cacheStore.get(`${origin}/posts/hello?bilingual=1`));
	});

	it("caches a successful same-origin GET and serves it when offline", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		vi.stubGlobal("fetch", vi.fn().mockResolvedValue(okResponse()));
		const waits: Promise<unknown>[] = [];
		let served: Promise<unknown> | undefined;
		driveFetch(
			handlers,
			request(`${origin}/posts/hello`),
			(p) => (served = p),
			(p) => waits.push(p as Promise<unknown>),
		);
		expect(served).toBeDefined();
		// The cache write is fire-and-forget via event.waitUntil, so wait for it
		// to be scheduled before asserting the store.
		await vi.waitFor(() => expect(waits.length).toBeGreaterThan(0));
		await Promise.all([served, ...waits]);
		expect(cacheStore.has(`${origin}/posts/hello`)).toBe(true);

		// Network now unreachable: the cached copy is served.
		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		let servedOffline: Promise<unknown> | undefined;
		driveFetch(handlers, request(`${origin}/posts/hello`), (p) => (servedOffline = p));
		await expect(servedOffline).resolves.toBe(cacheStore.get(`${origin}/posts/hello`));
	});

	it("never takes over API/admin/feed/cross-origin/non-GET requests", () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const respondWith = vi.fn();
		const targets = [
			`${origin}/api/posts`,
			`${origin}/admin/posts`,
			`${origin}/preview/some-preview-token`,
			`${origin}/preview/posts/1`,
			`${origin}/reset-password?token=secret`,
			`${origin}/email-change?token=secret`,
			`${origin}/newsletter/confirm?token=secret`,
			`${origin}/newsletter/unsubscribe?token=secret`,
			`${origin}/comment-subscribe/confirm?token=secret`,
			`${origin}/comment-subscribe/unsubscribe?token=secret`,
			`${origin}/comment-manage?token=secret`,
			`${origin}/comment-reply-unsubscribe?token=secret`,
			`${origin}/posts/hello?token=secret`,
			`${origin}/posts/hello?access_token=secret`,
			`${origin}/posts/hello?Token=secret`,
			`${origin}/rss/feed.xml`,
			`${origin}/feed.xml`,
			`${origin}/sitemap.xml`,
			"https://other.example.com/posts/x",
		];
		for (const url of targets) {
			respondWith.mockClear();
			driveFetch(handlers, request(url), respondWith);
			expect(respondWith).not.toHaveBeenCalled();
		}
		respondWith.mockClear();
		handlers.fetch?.({
			request: request(`${origin}/posts/hello`, "POST"),
			respondWith,
			waitUntil: vi.fn(),
		});
		expect(respondWith).not.toHaveBeenCalled();
	});

	it("evicts the oldest entry once the cache cap is exceeded", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		// Pre-seed to the cap via the same CacheStorage the SW writes through.
		const cap = 60;
		for (let i = 0; i < cap; i++) {
			await (await caches.open()).put(`${origin}/seed-${i}`, okResponse());
		}
		vi.stubGlobal("fetch", vi.fn().mockResolvedValue(okResponse()));
		const waits: Promise<unknown>[] = [];
		let served: Promise<unknown> | undefined;
		driveFetch(
			handlers,
			request(`${origin}/posts/new`),
			(p) => (served = p),
			(p) => waits.push(p as Promise<unknown>),
		);
		await vi.waitFor(() => expect(waits.length).toBeGreaterThan(0));
		await Promise.all([served, ...waits]);
		expect(cacheStore.size).toBe(cap); // 61st entry evicted the first
		expect(cacheStore.has(`${origin}/seed-0`)).toBe(false);
		expect(cacheStore.has(`${origin}/posts/new`)).toBe(true);
	});

	it("lets the network error surface when offline with nothing cached", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		let served: Promise<unknown> | undefined;
		driveFetch(handlers, request(`${origin}/posts/never-visited`), (p) => (served = p));
		await expect(served).rejects.toThrow("Unreachable and not cached");
	});

	it("precaches the static offline fallback page on install", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const fallbackUrl = `${origin}/offline.html`;
		const fetchMock = vi.fn().mockResolvedValue(okResponse());
		vi.stubGlobal("fetch", fetchMock);
		const waits: Promise<unknown>[] = [];
		handlers.install?.({ waitUntil: (p: unknown) => waits.push(p as Promise<unknown>) });
		await Promise.all(waits);
		expect(fetchMock).toHaveBeenCalledWith(fallbackUrl, {
			credentials: "same-origin",
			cache: "reload",
		});
		expect(caches.open).toHaveBeenCalledWith("xblog-offline-fallback-v1");
		expect(cacheStore.has(fallbackUrl)).toBe(true);
	});

	it("serves the cached fallback page for uncached navigations when offline", async () => {
		const fallback = okResponse();
		const fallbackUrl = `${origin}/offline.html`;
		const match = vi.fn(async (_req: unknown, options?: { cacheName?: string }) =>
			options?.cacheName === "xblog-offline-fallback-v1" ? fallback : undefined,
		);
		const { handlers } = loadServiceWorker({ caches: { ...caches, match }, location });
		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		let served: Promise<unknown> | undefined;
		driveFetch(
			handlers,
			{ method: "GET", url: `${origin}/never-visited`, mode: "navigate" } as unknown as Request,
			(p) => (served = p),
		);
		await expect(served).resolves.toBe(fallback);
		expect(match).toHaveBeenCalledWith(fallbackUrl, {
			cacheName: "xblog-offline-fallback-v1",
		});
	});

	it("does not serve the HTML fallback for non-navigation asset requests", async () => {
		const match = vi.fn(async () => undefined);
		const { handlers } = loadServiceWorker({ caches: { ...caches, match }, location });
		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		let served: Promise<unknown> | undefined;
		driveFetch(
			handlers,
			{
				method: "GET",
				url: `${origin}/_nuxt/missing.js`,
				mode: "cors",
			} as unknown as Request,
			(p) => (served = p),
		);
		await expect(served).rejects.toThrow("Unreachable and not cached");
		expect(match).not.toHaveBeenCalledWith(expect.anything(), {
			cacheName: "xblog-offline-fallback-v1",
		});
	});
});

describe("service worker bookmarks offline cache (PWA slice)", () => {
	const origin = "https://blog.example.com";
	const location = { origin };
	// Same shared fake CacheStorage as the runtime-cache suite: URL-keyed Map.
	const cacheStore = new Map<string, unknown>();
	const caches = {
		open: vi.fn(async () => ({
			put: vi.fn(async (url: string, resp: unknown) => cacheStore.set(url, resp)),
			keys: vi.fn(async () => Array.from(cacheStore.keys()).map((url) => ({ url }))),
			delete: vi.fn(async (url: string) => cacheStore.delete(url)),
		})),
		match: vi.fn(async (req: unknown) => cacheStore.get((req as Request).url)),
	};

	function okResponse() {
		return { ok: true, clone: () => okResponse() } as unknown as Response;
	}
	function request(url: string, method = "GET") {
		return { method, url, mode: "navigate" } as unknown as Request;
	}
	/** A post HTML response whose body references a cacheable /_nuxt asset. */
	function postHtml(assetUrl: string) {
		const body = `<html><head><script src="${assetUrl}"></script></head><body>hi</body></html>`;
		return {
			ok: true,
			clone: () => postHtml(assetUrl),
			text: async () => body,
		} as unknown as Response;
	}

	/** Drive the registered message handler and await its waitUntil promise. */
	async function driveMessage(
		handlers: Record<string, EventHandler>,
		data: unknown,
	): Promise<void> {
		const waits: Promise<unknown>[] = [];
		handlers.message?.({ data, waitUntil: (p: Promise<unknown>) => waits.push(p) });
		await Promise.all(waits);
	}

	beforeEach(() => cacheStore.clear());
	afterEach(() => vi.unstubAllGlobals());

	it("precaches a bookmarked post's document AND its referenced asset on message", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const postUrl = `${origin}/posts/hello`;
		const assetUrl = `${origin}/_nuxt/chunk.js`;
		vi.stubGlobal(
			"fetch",
			vi.fn((url: string) =>
				url === postUrl ? Promise.resolve(postHtml(assetUrl)) : Promise.resolve(okResponse()),
			),
		);
		await driveMessage(handlers, { type: "offline-precache", posts: ["/posts/hello"] });
		expect(cacheStore.has(postUrl)).toBe(true);
		// The /_nuxt asset the post's SSR HTML references is also cached, so the
		// post fully renders offline even though it was never visited.
		expect(cacheStore.has(assetUrl)).toBe(true);
	});

	it("shares cache-first asset downloads across multiple precached posts", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const postA = `${origin}/posts/alpha`;
		const postB = `${origin}/posts/beta`;
		const sharedAsset = `${origin}/_nuxt/shared.js`;
		const fetchMock = vi.fn((url: string) => {
			if (url === postA || url === postB) return Promise.resolve(postHtml(sharedAsset));
			return Promise.resolve(okResponse());
		});
		vi.stubGlobal("fetch", fetchMock);
		await driveMessage(handlers, {
			type: "offline-precache",
			posts: ["/posts/alpha", "/posts/beta"],
		});
		expect(cacheStore.has(postA)).toBe(true);
		expect(cacheStore.has(postB)).toBe(true);
		const assetFetches = fetchMock.mock.calls.filter(([url]) => url === sharedAsset);
		expect(assetFetches).toHaveLength(1);
	});

	it("never precaches admin/API/feed/cross-origin/data: paths via message", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const fetchMock = vi.fn().mockResolvedValue(okResponse());
		vi.stubGlobal("fetch", fetchMock);
		await driveMessage(handlers, {
			type: "offline-precache",
			posts: [
				"/admin/posts",
				"/api/reader/me",
				"/reset-password?token=secret",
				"/email-change?token=secret",
				"/newsletter/confirm?token=secret",
				"/comment-subscribe/confirm?token=secret",
				"/comment-manage?token=secret",
				"/comment-reply-unsubscribe?token=secret",
				"/posts/hello?token=secret",
				"/rss/feed.xml",
				`${origin}/sitemap.xml`,
				"https://evil.example.com/posts/x",
				"data:text/html,hi",
				"//protocol-relative.example.com/a",
			],
		});
		expect(fetchMock).not.toHaveBeenCalled();
		expect(cacheStore.size).toBe(0);
	});

	it("skips admin/API assets referenced inside a precached post (defense in depth)", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const postUrl = `${origin}/posts/hello`;
		const body =
			`<script src="${origin}/_nuxt/ok.js"></script>` +
			`<script src="${origin}/admin/console.js"></script>` +
			`<script src="${origin}/api/posts"></script>`;
		vi.stubGlobal(
			"fetch",
			vi.fn((url: string) => {
				if (url === postUrl)
					return Promise.resolve({
						ok: true,
						clone: function clone() {
							return this;
						},
						text: async () => body,
					} as unknown as Response);
				return Promise.resolve(okResponse());
			}),
		);
		await driveMessage(handlers, { type: "offline-precache", posts: ["/posts/hello"] });
		expect(cacheStore.has(`${origin}/_nuxt/ok.js`)).toBe(true);
		expect(cacheStore.has(`${origin}/admin/console.js`)).toBe(false);
		expect(cacheStore.has(`${origin}/api/posts`)).toBe(false);
		// fetch was called for the post + the allowed asset only.
		expect(cacheStore.size).toBe(2);
	});

	it("prunes an un-bookmarked post from the bookmarks cache on message", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const postUrl = `${origin}/posts/hello`;
		await (await caches.open()).put(postUrl, okResponse());
		await driveMessage(handlers, { type: "offline-unbookmark", posts: ["/posts/hello"] });
		expect(cacheStore.has(postUrl)).toBe(false);
	});

	it("serves a bookmarked post from cache offline even when it was never visited", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const postUrl = `${origin}/posts/hello`;
		await (await caches.open()).put(postUrl, okResponse());
		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		let served: Promise<unknown> | undefined;
		handlers.fetch?.({
			request: request(postUrl),
			respondWith: (p: Promise<unknown>) => (served = p),
		});
		await expect(served).resolves.toBe(cacheStore.get(postUrl));
	});

	it("caches same-origin no-cors image responses but refuses 206 partials", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		vi.stubGlobal("fetch", vi.fn().mockResolvedValue(okResponse()));
		const waits: Promise<unknown>[] = [];
		let served: Promise<unknown> | undefined;
		handlers.fetch?.({
			request: {
				method: "GET",
				url: `${origin}/_nuxt/photo.png`,
				mode: "no-cors",
			} as unknown as Request,
			respondWith: (p: Promise<unknown>) => (served = p),
			waitUntil: (p: unknown) => waits.push(p as Promise<unknown>),
		});
		await Promise.all([served, ...waits]);
		await vi.waitFor(() => expect(cacheStore.has(`${origin}/_nuxt/photo.png`)).toBe(true));

		const partial = {
			ok: true,
			status: 206,
			type: "basic",
			clone: () => partial,
		} as unknown as Response;
		vi.stubGlobal("fetch", vi.fn().mockResolvedValue(partial));
		handlers.fetch?.({
			request: request(`${origin}/_nuxt/partial.png`),
			respondWith: vi.fn(),
			waitUntil: vi.fn(),
		});
		await flushPromises();
		expect(cacheStore.has(`${origin}/_nuxt/partial.png`)).toBe(false);
	});

	it("precaches srcset image variants without following anchors or canonical links", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const postUrl = `${origin}/posts/hello`;
		const otherPost = `${origin}/posts/other`;
		const canonical = `${origin}/canonical-page`;
		const img1 = `${origin}/_nuxt/photo-1.webp`;
		const img2 = `${origin}/static/uploads/photo-2.webp`;
		const body =
			`<html><head><link rel="canonical" href="${canonical}"></head>` +
			`<body><a href="${otherPost}">other</a>` +
			`<picture><source srcset="${img1} 1x, ${img2} 2x"></picture></body></html>`;
		const docResponse = {
			ok: true,
			status: 200,
			type: "basic",
			text: async () => body,
			clone: () => docResponse,
		} as unknown as Response;
		const fetchMock = vi.fn((url: string) => {
			if (url === postUrl) {
				return Promise.resolve(docResponse);
			}
			return Promise.resolve(okResponse());
		});
		vi.stubGlobal("fetch", fetchMock);
		await driveMessage(handlers, { type: "offline-precache", posts: ["/posts/hello"] });
		expect(cacheStore.has(img1)).toBe(true);
		expect(cacheStore.has(img2)).toBe(true);
		expect(cacheStore.has(otherPost)).toBe(false);
		expect(cacheStore.has(canonical)).toBe(false);
	});

	it("keeps SW cache names and caps aligned with the composable constants", () => {
		const source = readFileSync(resolve(process.cwd(), "public/sw.js"), "utf8");
		const readConst = (name: string) => {
			const stringMatch = source.match(new RegExp(`const ${name} = "([^"]+)";`));
			if (stringMatch) return stringMatch[1];
			const numberMatch = source.match(new RegExp(`const ${name} = (\\d+);`));
			return numberMatch ? Number(numberMatch[1]) : undefined;
		};
		expect(readConst("OFFLINE_CACHE_NAME")).toBe(OFFLINE_RUNTIME_CACHE_NAME);
		expect(readConst("OFFLINE_CACHE_MAX")).toBe(OFFLINE_RUNTIME_CACHE_MAX);
		expect(readConst("BOOKMARKS_CACHE_NAME")).toBe(OFFLINE_BOOKMARKS_CACHE);
		expect(readConst("BOOKMARKS_CACHE_MAX")).toBe(OFFLINE_BOOKMARKS_CACHE_MAX);
		expect(readConst("OFFLINE_POSTS_CACHE_NAME")).toBe(OFFLINE_POSTS_CACHE_NAME);
		expect(readConst("OFFLINE_POSTS_CACHE_MAX")).toBe(OFFLINE_POSTS_CACHE_MAX);
		expect(readConst("ASSETS_CACHE_NAME")).toBe(OFFLINE_ASSETS_CACHE_NAME);
		expect(readConst("ASSETS_CACHE_MAX")).toBe(OFFLINE_ASSETS_CACHE_MAX);
	});

	it("queues unbookmark behind an in-flight precache so removed posts stay gone", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const postUrl = `${origin}/posts/hello`;
		const assetUrl = `${origin}/_nuxt/chunk.js`;
		let releaseDocument: (() => void) | undefined;
		vi.stubGlobal(
			"fetch",
			vi.fn((url: string) => {
				if (url === postUrl) {
					return new Promise((resolve) => {
						releaseDocument = () => resolve(postHtml(assetUrl));
					});
				}
				return Promise.resolve(okResponse());
			}),
		);
		const waits: Promise<unknown>[] = [];
		handlers.message?.({
			data: { type: "offline-precache", posts: ["/posts/hello"] },
			waitUntil: (p: Promise<unknown>) => waits.push(p),
		});
		handlers.message?.({
			data: { type: "offline-unbookmark", posts: ["/posts/hello"] },
			waitUntil: (p: Promise<unknown>) => waits.push(p),
		});
		await vi.waitFor(() => expect(releaseDocument).toBeDefined());
		releaseDocument?.();
		await Promise.all(waits);
		expect(cacheStore.has(postUrl)).toBe(false);
	});
});

describe("service worker explicit offline posts cache", () => {
	const origin = "https://blog.example.com";
	const location = { origin };
	const cacheStore = new Map<string, unknown>();
	const caches = {
		open: vi.fn(async () => ({
			put: vi.fn(async (url: string, resp: unknown) => cacheStore.set(url, resp)),
			keys: vi.fn(async () => Array.from(cacheStore.keys()).map((url) => ({ url }))),
			delete: vi.fn(async (url: string) => cacheStore.delete(url)),
		})),
		keys: vi.fn(async () => []),
		delete: vi.fn(async () => true),
		match: vi.fn(async (req: unknown) => cacheStore.get((req as Request).url)),
	};

	function okResponse() {
		return { ok: true, clone: () => okResponse() } as unknown as Response;
	}
	function postHtml(assetUrl: string) {
		const body = `<html><head><script src="${assetUrl}"></script></head><body>hi</body></html>`;
		return {
			ok: true,
			clone: () => postHtml(assetUrl),
			text: async () => body,
		} as unknown as Response;
	}
	function request(url: string, method = "GET") {
		return { method, url, mode: "navigate" } as unknown as Request;
	}
	async function driveMessageWithPort(
		handlers: Record<string, EventHandler>,
		data: unknown,
	): Promise<unknown> {
		const waits: Promise<unknown>[] = [];
		const replies: unknown[] = [];
		const port = { postMessage: vi.fn((payload: unknown) => replies.push(payload)) };
		handlers.message?.({
			data,
			ports: [port],
			waitUntil: (p: Promise<unknown>) => waits.push(p),
		});
		await Promise.all(waits);
		return replies.at(-1);
	}

	beforeEach(() => {
		cacheStore.clear();
	});
	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it("caches an explicit offline post document and assets in its own cache with an ack", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const postUrl = `${origin}/posts/hello`;
		const assetUrl = `${origin}/_nuxt/chunk.js`;
		vi.stubGlobal(
			"fetch",
			vi.fn((url: string) =>
				url === postUrl ? Promise.resolve(postHtml(assetUrl)) : Promise.resolve(okResponse()),
			),
		);
		const ack = await driveMessageWithPort(handlers, {
			type: "offline-save-posts",
			posts: ["/posts/hello"],
		});
		expect(ack).toEqual({ ok: true, cached: ["/posts/hello"], failed: [] });
		expect(caches.open).toHaveBeenCalledWith("xblog-offline-posts-v1");
		expect(cacheStore.has(postUrl)).toBe(true);
		expect(cacheStore.has(assetUrl)).toBe(true);
	});

	it("rejects non-post and sensitive paths for explicit offline saves", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const fetchMock = vi.fn().mockResolvedValue(okResponse());
		vi.stubGlobal("fetch", fetchMock);
		const ack = await driveMessageWithPort(handlers, {
			type: "offline-save-posts",
			posts: [
				"/about",
				"/admin/posts",
				"/api/reader/me",
				"/preview/secret",
				"/rss/feed.xml",
				`${origin}/sitemap.xml`,
				"https://evil.example.com/posts/x",
			],
		});
		expect(fetchMock).not.toHaveBeenCalled();
		expect(ack).toMatchObject({ ok: true, cached: [] });
		expect((ack as { failed: unknown[] }).failed).toHaveLength(7);
		expect(cacheStore.size).toBe(0);
	});

	it("removes an explicit offline post and acks the removed path", async () => {
		const { handlers } = loadServiceWorker({ caches, location });
		const postUrl = `${origin}/posts/hello`;
		await (await caches.open()).put(postUrl, okResponse());
		const ack = await driveMessageWithPort(handlers, {
			type: "offline-remove-posts",
			posts: ["/posts/hello"],
		});
		expect(ack).toEqual({ ok: true, removed: ["/posts/hello"] });
		expect(cacheStore.has(postUrl)).toBe(false);
	});

	it("offline: serves a post from the explicit offline cache when runtime/bookmarks miss", async () => {
		const match = vi.fn(async (_req: unknown, options?: { cacheName?: string }) =>
			options?.cacheName === "xblog-offline-posts-v1" ? okResponse() : undefined,
		);
		const { handlers } = loadServiceWorker({ caches: { ...caches, match }, location });
		vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
		let served: Promise<unknown> | undefined;
		handlers.fetch?.({
			request: request(`${origin}/posts/hello`),
			respondWith: (p: Promise<unknown>) => (served = p),
		});
		await expect(served).resolves.toBeDefined();
		// Post navigations prefer saved copies over a potentially stale visited
		// runtime snapshot; the explicit offline cache is consulted before runtime.
		expect(match).toHaveBeenCalledWith(expect.anything(), { cacheName: "xblog-bookmarks-v1" });
		expect(match).toHaveBeenCalledWith(expect.anything(), {
			cacheName: "xblog-offline-posts-v1",
		});
	});
});
