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

interface FakePort {
	onmessage: ((event: { data: unknown }) => void) | null;
	close: () => void;
}
let lastPort: FakePort | undefined;
class FakeMessageChannel {
	port1: FakePort;
	port2 = { id: "port2" };
	constructor() {
		this.port1 = { onmessage: null, close: vi.fn() };
		lastPort = this.port1;
	}
}

function installServiceWorker(
	hasController: boolean,
	respond?: (message: Record<string, unknown>, port: FakePort) => void,
) {
	const postMessage = vi.fn((message: Record<string, unknown>, _transfer?: unknown[]) => {
		if (respond && lastPort) respond(message, lastPort);
	});
	const worker = { postMessage };
	Object.defineProperty(navigator, "serviceWorker", {
		value: {
			controller: hasController ? worker : null,
			ready: Promise.resolve({ active: worker }),
		},
		configurable: true,
	});
	return postMessage;
}

beforeEach(() => {
	bookmarkState.value = [];
	lastPort = undefined;
	vi.stubGlobal("MessageChannel", FakeMessageChannel);
	vi.useRealTimers();
});

afterEach(() => {
	bookmarkState.value = [];
	vi.useRealTimers();
	Reflect.deleteProperty(window, "caches");
	Reflect.deleteProperty(navigator, "serviceWorker");
	vi.unstubAllGlobals();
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
		const postMessage = installServiceWorker(true);
		const offline = useOfflineBookmarks();

		await offline.precache([]);

		expect(postMessage).not.toHaveBeenCalled();
	});

	it("posts precache paths and refreshes when the SW acks completion", async () => {
		bookmarkState.value = [{ slug: "a" }];
		installCaches(new Set(["/posts/a"]));
		const postMessage = installServiceWorker(true, (_message, port) =>
			port.onmessage?.({ data: { ok: true, cached: [], failed: [] } }),
		);
		const offline = useOfflineBookmarks();

		await offline.precache(["/posts/a", "/posts/b"]);

		expect(postMessage).toHaveBeenCalledWith(
			{
				type: "offline-precache",
				posts: ["/posts/a", "/posts/b"],
			},
			[expect.anything()],
		);
		await flushPromises();
		expect(offline.isAvailable("a")).toBe(true);
	});

	it("falls back to the ready registration when the page has no controller", async () => {
		const postMessage = installServiceWorker(false, (_message, port) =>
			port.onmessage?.({ data: { ok: true } }),
		);
		const offline = useOfflineBookmarks();

		await offline.precache(["/posts/a"]);

		expect(postMessage).toHaveBeenCalledWith(
			{
				type: "offline-precache",
				posts: ["/posts/a"],
			},
			[expect.anything()],
		);
	});

	it("prunes the SW cache and refreshes after the unbookmark ack", async () => {
		bookmarkState.value = [{ slug: "a" }];
		const available = new Set(["/posts/a"]);
		const { match } = installCaches(available);
		const postMessage = installServiceWorker(true, (message, port) => {
			if (message.type === "offline-unbookmark") {
				available.delete("/posts/a");
				port.onmessage?.({ data: { ok: true, removed: ["/posts/a"] } });
			}
		});
		const offline = useOfflineBookmarks();
		await offline.refreshOfflineStatus();
		expect(offline.isAvailable("a")).toBe(true);

		match.mockImplementation(async () => undefined);
		await offline.prune(["/posts/a"]);

		expect(postMessage).toHaveBeenCalledWith(
			{
				type: "offline-unbookmark",
				posts: ["/posts/a"],
			},
			[expect.anything()],
		);
		expect(offline.isAvailable("a")).toBe(false);
	});
});
