/** useOfflineBookmarks tests: cache inspection and SW message lifecycle. */

import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

const bookmarkState = vi.hoisted(() => ({
	value: [] as { slug: string }[],
}));

vi.mock("~~/composables/useBookmarks", () => ({
	useBookmarks: () => ({
		bookmarks: {
			get value() {
				return bookmarkState.value;
			},
		},
	}),
}));

import { OFFLINE_BOOKMARKS_CACHE, useOfflineBookmarks } from "~~/composables/useOfflineBookmarks";

function installCaches(available: Set<string>) {
	const match = vi.fn(async (url: string) => {
		const path = new URL(url).pathname;
		return available.has(path) ? new Response("cached") : undefined;
	});
	const open = vi.fn(async () => ({ match }));
	Object.defineProperty(window, "caches", {
		value: { open },
		configurable: true,
	});
	return { open, match };
}

function installServiceWorker(
	controller: { postMessage: ReturnType<typeof vi.fn> } | null,
	active = controller,
) {
	const ready = Promise.resolve({ active });
	Object.defineProperty(navigator, "serviceWorker", {
		value: { controller, ready },
		configurable: true,
	});
	return ready;
}

beforeEach(() => {
	bookmarkState.value = [];
	vi.useRealTimers();
});

afterEach(() => {
	bookmarkState.value = [];
	vi.useRealTimers();
	Reflect.deleteProperty(window, "caches");
	Reflect.deleteProperty(navigator, "serviceWorker");
});

describe("useOfflineBookmarks", () => {
	it("reports only saved posts that are actually in the bookmarks cache", async () => {
		bookmarkState.value = [{ slug: "cached-post" }, { slug: "online-only" }];
		const { open, match } = installCaches(new Set(["/posts/cached-post"]));
		const offline = useOfflineBookmarks();

		await offline.refreshOfflineStatus();

		expect(open).toHaveBeenCalledWith(OFFLINE_BOOKMARKS_CACHE);
		expect(match).toHaveBeenCalledTimes(2);
		expect(offline.isAvailable("cached-post")).toBe(true);
		expect(offline.isAvailable("online-only")).toBe(false);
	});

	it("clears availability when CacheStorage is unavailable or fails", async () => {
		bookmarkState.value = [{ slug: "cached-post" }];
		Object.defineProperty(window, "caches", {
			value: {
				open: vi.fn(async () => {
					throw new Error("quota blocked");
				}),
			},
			configurable: true,
		});
		const offline = useOfflineBookmarks();

		await expect(offline.refreshOfflineStatus()).resolves.toBeUndefined();
		expect(offline.isAvailable("cached-post")).toBe(false);
	});

	it("treats a client without CacheStorage as having nothing offline", async () => {
		bookmarkState.value = [{ slug: "cached-post" }];
		Reflect.deleteProperty(window, "caches");
		const offline = useOfflineBookmarks();

		await offline.refreshOfflineStatus();

		expect(offline.isAvailable("cached-post")).toBe(false);
	});

	it("quietly skips SW messages when service workers are unavailable", async () => {
		vi.useFakeTimers();
		bookmarkState.value = [{ slug: "a" }];
		installCaches(new Set(["/posts/a"]));
		Reflect.deleteProperty(navigator, "serviceWorker");
		const offline = useOfflineBookmarks();

		await expect(offline.precache(["/posts/a"])).resolves.toBeUndefined();
		await expect(offline.prune(["/posts/a"])).resolves.toBeUndefined();
	});

	it("survives a rejected serviceWorker.ready and still refreshes later", async () => {
		vi.useFakeTimers();
		Object.defineProperty(navigator, "serviceWorker", {
			value: { controller: null, ready: Promise.reject(new Error("not installed")) },
			configurable: true,
		});
		const offline = useOfflineBookmarks();

		await expect(offline.precache(["/posts/a"])).resolves.toBeUndefined();
	});

	it("does nothing for an empty precache list", async () => {
		const postMessage = vi.fn();
		installServiceWorker({ postMessage });
		const offline = useOfflineBookmarks();

		await offline.precache([]);

		expect(postMessage).not.toHaveBeenCalled();
	});

	it("posts precache paths and refreshes after the SW fetch window", async () => {
		vi.useFakeTimers();
		bookmarkState.value = [{ slug: "a" }];
		installCaches(new Set(["/posts/a"]));
		const postMessage = vi.fn();
		installServiceWorker({ postMessage });
		const offline = useOfflineBookmarks();

		await offline.precache(["/posts/a", "/posts/b"]);

		expect(postMessage).toHaveBeenCalledWith({
			type: "offline-precache",
			posts: ["/posts/a", "/posts/b"],
		});
		await vi.advanceTimersByTimeAsync(1500);
		await flushPromises();
		expect(offline.isAvailable("a")).toBe(true);
	});

	it("falls back to the ready registration when the page has no controller", async () => {
		const postMessage = vi.fn();
		installServiceWorker(null, { postMessage });
		const offline = useOfflineBookmarks();

		await offline.precache(["/posts/a"]);

		expect(postMessage).toHaveBeenCalledWith({
			type: "offline-precache",
			posts: ["/posts/a"],
		});
	});

	it("prunes the SW cache and immediately refreshes availability", async () => {
		bookmarkState.value = [{ slug: "a" }];
		const available = new Set(["/posts/a"]);
		const { match } = installCaches(available);
		const postMessage = vi.fn();
		installServiceWorker({ postMessage });
		const offline = useOfflineBookmarks();
		await offline.refreshOfflineStatus();
		expect(offline.isAvailable("a")).toBe(true);

		match.mockImplementation(async () => undefined);
		available.clear();
		await offline.prune(["/posts/a"]);

		expect(postMessage).toHaveBeenCalledWith({
			type: "offline-unbookmark",
			posts: ["/posts/a"],
		});
		expect(offline.isAvailable("a")).toBe(false);
	});
});
