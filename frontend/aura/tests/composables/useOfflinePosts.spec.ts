/** useOfflinePosts tests: device-local metadata, SW acks, cache availability and failure paths. */

import { flushPromises } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

import {
	OFFLINE_POSTS_CACHE_NAME,
	OFFLINE_POSTS_STORAGE_KEY,
	OFFLINE_RUNTIME_CACHE_NAME,
	clearOfflineRuntimeCache,
	offlineSaveSupported,
	readOfflineStorageInfo,
	useOfflinePosts,
} from "~~/composables/useOfflinePosts";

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

function installCaches(available: Set<string>) {
	const cache = {
		match: vi.fn(async (url: string) => {
			const path = new URL(url).pathname;
			return available.has(path) ? new Response("cached") : undefined;
		}),
	};
	const open = vi.fn(async () => cache);
	Object.defineProperty(window, "caches", {
		value: { open },
		configurable: true,
	});
	return { open, cache, available };
}

function installServiceWorker(
	respond?: (message: Record<string, unknown>, port: FakePort) => void,
): ReturnType<typeof vi.fn> {
	const postMessage = vi.fn((message: Record<string, unknown>) => {
		if (respond && lastPort) respond(message, lastPort);
	});
	Object.defineProperty(navigator, "serviceWorker", {
		value: {
			controller: { postMessage },
			ready: Promise.resolve({ active: null }),
		},
		configurable: true,
	});
	return postMessage;
}

beforeEach(async () => {
	vi.useRealTimers();
	localStorage.clear();
	Reflect.deleteProperty(window, "caches");
	Reflect.deleteProperty(navigator, "serviceWorker");
	Reflect.deleteProperty(navigator, "storage");
	lastPort = undefined;
	vi.stubGlobal("MessageChannel", FakeMessageChannel);
	await useOfflinePosts().refreshOfflineStatus();
});

afterEach(() => {
	vi.useRealTimers();
	localStorage.clear();
	Reflect.deleteProperty(window, "caches");
	Reflect.deleteProperty(navigator, "serviceWorker");
	Reflect.deleteProperty(navigator, "storage");
	vi.unstubAllGlobals();
});

describe("useOfflinePosts", () => {
	it("saves a post through the SW ack and tracks metadata plus availability", async () => {
		const available = new Set<string>();
		const { open } = installCaches(available);
		const postMessage = installServiceWorker((message, port) => {
			if (message.type === "offline-save-posts") {
				available.add("/posts/hello");
				port.onmessage?.({ data: { ok: true, cached: ["/posts/hello"], failed: [] } });
			}
		});
		const offline = useOfflinePosts();

		const pending = offline.savePost({ slug: "hello", title: "Hello" });
		expect(offline.isPending("hello")).toBe(true);
		expect(await pending).toBe(true);

		expect(offline.isPending("hello")).toBe(false);
		expect(offline.isSaved("hello")).toBe(true);
		expect(offline.isAvailable("hello")).toBe(true);
		expect(postMessage).toHaveBeenCalledWith(
			{ type: "offline-save-posts", posts: ["/posts/hello"] },
			[expect.anything()],
		);
		expect(open).toHaveBeenCalledWith(OFFLINE_POSTS_CACHE_NAME);
		const stored = JSON.parse(localStorage.getItem(OFFLINE_POSTS_STORAGE_KEY) ?? "[]");
		expect(stored).toHaveLength(1);
		expect(stored[0]).toMatchObject({ slug: "hello", title: "Hello", path: "/posts/hello" });
		expect(Number.isNaN(Date.parse(stored[0].saved_at))).toBe(false);
	});

	it("keeps the post unsaved when the SW reports a failed/pre-selection failure", async () => {
		const { available } = installCaches(new Set());
		installServiceWorker((_message, port) => {
			port.onmessage?.({
				data: { ok: true, cached: [], failed: ["/posts/hello"] },
			});
		});
		const offline = useOfflinePosts();

		expect(await offline.savePost({ slug: "hello", title: "Hello" })).toBe(false);
		expect(offline.isSaved("hello")).toBe(false);
		expect(offline.isPending("hello")).toBe(false);
		expect(available.size).toBe(0);
		expect(localStorage.getItem(OFFLINE_POSTS_STORAGE_KEY)).toBeNull();
	});

	it("returns false when offline cache support or the SW client is missing", async () => {
		installCaches(new Set());
		const offline = useOfflinePosts();
		expect(offlineSaveSupported()).toBe(false);
		expect(await offline.savePost({ slug: "hello", title: "Hello" })).toBe(false);

		installServiceWorker();
		expect(offlineSaveSupported()).toBe(true);
		expect(await offline.savePost({ slug: "", title: "Hello" })).toBe(false);
		expect(await offline.savePost({ slug: "bad/slug", title: "Hello" })).toBe(false);
	});

	it("times out a silent SW without leaving the slug pending forever", async () => {
		vi.useFakeTimers();
		installCaches(new Set());
		installServiceWorker(); // no ack
		const offline = useOfflinePosts();

		const promise = offline.savePost({ slug: "slow", title: "Slow" });
		await vi.advanceTimersByTimeAsync(20_000);
		await expect(promise).resolves.toBe(false);
		expect(offline.isPending("slow")).toBe(false);
		expect(offline.isSaved("slow")).toBe(false);
	});

	it("removes metadata, asks the SW to drop the cache entry and refreshes availability", async () => {
		const available = new Set<string>(["/posts/hello"]);
		localStorage.setItem(
			OFFLINE_POSTS_STORAGE_KEY,
			JSON.stringify([
				{ slug: "hello", title: "Hello", path: "/posts/hello", saved_at: "2026-01-02T03:04:05Z" },
			]),
		);
		installCaches(available);
		const postMessage = installServiceWorker((message, port) => {
			if (message.type === "offline-remove-posts") {
				available.delete("/posts/hello");
				port.onmessage?.({ data: { ok: true, removed: ["/posts/hello"] } });
			}
		});
		const offline = useOfflinePosts();
		await offline.refreshOfflineStatus();
		expect(offline.isAvailable("hello")).toBe(true);

		await offline.removePost("hello");

		expect(offline.isSaved("hello")).toBe(false);
		expect(offline.isAvailable("hello")).toBe(false);
		expect(postMessage).toHaveBeenCalledWith(
			{ type: "offline-remove-posts", posts: ["/posts/hello"] },
			[expect.anything()],
		);
		expect(JSON.parse(localStorage.getItem(OFFLINE_POSTS_STORAGE_KEY) ?? "[]")).toEqual([]);
	});

	it("reports storage estimate and xblog cache entry counts without failing on restrictions", async () => {
		const cacheEntries: Record<string, string[]> = {
			"xblog-offline-posts-v1": ["/posts/hello", "/posts/world"],
			"xblog-offline-v2": ["/"],
			"other-cache": ["/ignored"],
		};
		const open = vi.fn(async (name: string) => ({
			keys: vi.fn(async () => cacheEntries[name] ?? []),
		}));
		Object.defineProperty(window, "caches", {
			value: { keys: vi.fn(async () => Object.keys(cacheEntries)), open },
			configurable: true,
		});
		Object.defineProperty(navigator, "storage", {
			value: { estimate: vi.fn(async () => ({ usage: 2_097_152, quota: 100_000_000 })) },
			configurable: true,
		});
		await expect(readOfflineStorageInfo()).resolves.toEqual({
			usage: 2_097_152,
			quota: 100_000_000,
			entries: 3,
			runtimeEntries: 1,
		});

		Object.defineProperty(navigator, "storage", {
			value: { estimate: vi.fn().mockRejectedValue(new Error("blocked")) },
			configurable: true,
		});
		Reflect.deleteProperty(window, "caches");
		await expect(readOfflineStorageInfo()).resolves.toEqual({
			usage: null,
			quota: null,
			entries: null,
			runtimeEntries: null,
		});
	});

	it("clears only the runtime cache and reports failures safely", async () => {
		const deleteCache = vi.fn(async () => true);
		Object.defineProperty(window, "caches", {
			value: { delete: deleteCache },
			configurable: true,
		});
		await expect(clearOfflineRuntimeCache()).resolves.toBe(true);
		expect(deleteCache).toHaveBeenCalledWith(OFFLINE_RUNTIME_CACHE_NAME);

		deleteCache.mockRejectedValueOnce(new Error("blocked"));
		await expect(clearOfflineRuntimeCache()).resolves.toBe(false);

		Reflect.deleteProperty(window, "caches");
		await expect(clearOfflineRuntimeCache()).resolves.toBe(false);
	});

	it("filters corrupt/duplicate stored metadata and tolerates missing caches", async () => {
		localStorage.setItem(
			OFFLINE_POSTS_STORAGE_KEY,
			JSON.stringify([
				{ slug: "valid", title: "Valid", path: "/posts/valid", saved_at: "2026-01-02T03:04:05Z" },
				{ slug: "dupe", title: "Dupe 1", path: "/posts/dupe", saved_at: "2026-01-02T03:04:05Z" },
				{ slug: "dupe", title: "Dupe 2", path: "/posts/dupe", saved_at: "2026-01-02T03:04:05Z" },
				{
					slug: "bad/slug",
					title: "Bad",
					path: "/posts/bad/slug",
					saved_at: "2026-01-02T03:04:05Z",
				},
				{ slug: "badpath", title: "Bad path", path: "/admin", saved_at: "2026-01-02T03:04:05Z" },
				{ slug: "baddate", title: "Bad date", path: "/posts/baddate", saved_at: "nope" },
				"not-an-object",
			]),
		);
		installCaches(new Set(["/posts/valid"]));
		const offline = useOfflinePosts();
		await offline.refreshOfflineStatus();
		expect(offline.posts.value.map((post) => post.slug)).toEqual(["valid", "dupe"]);
		expect(offline.isAvailable("valid")).toBe(true);
		expect(offline.isAvailable("dupe")).toBe(false);

		Reflect.deleteProperty(window, "caches");
		await expect(offline.refreshOfflineStatus()).resolves.toBeUndefined();
		expect(offline.isAvailable("valid")).toBe(false);
		await flushPromises();
	});
});
