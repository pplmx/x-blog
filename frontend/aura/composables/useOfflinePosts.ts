/** Device-local explicit offline post library backed by the service worker cache `xblog-offline-posts-v1`. */
import { ref } from "vue";

import { readStoredValue, writeStoredValue } from "~~/utils/safeStorage";
import { getServiceWorkerClient, sendServiceWorkerMessage } from "~~/utils/serviceWorkerClient";

/** Must match OFFLINE_POSTS_CACHE_NAME in public/sw.js. */
export const OFFLINE_POSTS_CACHE_NAME = "xblog-offline-posts-v1";
/** Must match OFFLINE_CACHE_NAME in public/sw.js (bounded runtime cache). */
export const OFFLINE_RUNTIME_CACHE_NAME = "xblog-offline-v2";
/** Must match BOOKMARKS/ASSETS/runtime caps in public/sw.js. */
export const OFFLINE_POSTS_CACHE_MAX = 200;
export const OFFLINE_RUNTIME_CACHE_MAX = 60;
export const OFFLINE_ASSETS_CACHE_NAME = "xblog-assets-v1";
export const OFFLINE_ASSETS_CACHE_MAX = 300;
export const OFFLINE_POSTS_STORAGE_KEY = "xblog_offline_posts_v1";
const MAX_SAVED_POSTS = OFFLINE_POSTS_CACHE_MAX;

export interface OfflinePost {
	slug: string;
	title: string;
	path: string;
	saved_at: string;
}

export interface OfflineStorageInfo {
	usage: number | null;
	quota: number | null;
	entries: number | null;
	runtimeEntries: number | null;
}

/** Best-effort device storage estimate + entry count across xblog-* caches. */
export async function readOfflineStorageInfo(): Promise<OfflineStorageInfo> {
	let usage: number | null = null;
	let quota: number | null = null;
	let entries: number | null = null;
	let runtimeEntries: number | null = null;
	if (isClient()) {
		try {
			if (navigator.storage && typeof navigator.storage.estimate === "function") {
				const estimate = await navigator.storage.estimate();
				if (typeof estimate.usage === "number" && Number.isFinite(estimate.usage)) {
					usage = estimate.usage;
				}
				if (typeof estimate.quota === "number" && Number.isFinite(estimate.quota)) {
					quota = estimate.quota;
				}
			}
		} catch {
			// StorageManager can reject in private/restricted contexts.
		}
		if ("caches" in window && typeof window.caches.keys === "function") {
			try {
				const names = await window.caches.keys();
				let total = 0;
				let runtime = 0;
				for (const name of names) {
					if (!name.startsWith("xblog-")) continue;
					const cache = await window.caches.open(name);
					const count = (await cache.keys()).length;
					total += count;
					if (name === OFFLINE_RUNTIME_CACHE_NAME) runtime = count;
				}
				entries = total;
				runtimeEntries = runtime;
			} catch {
				entries = null;
				runtimeEntries = null;
			}
		}
	}
	return { usage, quota, entries, runtimeEntries };
}

/** Clear the runtime (visited-pages) cache only; explicit offline posts and
 *  bookmarked offline copies live in separate caches and stay intact. */
export async function clearOfflineRuntimeCache(): Promise<boolean> {
	if (!isClient() || !("caches" in window) || typeof window.caches.delete !== "function") {
		return false;
	}
	try {
		await window.caches.delete(OFFLINE_RUNTIME_CACHE_NAME);
		return true;
	} catch {
		return false;
	}
}

// Module-scoped shared state (like useOfflineBookmarks/useRecentlyViewed).
// Starts empty on both server and client so SSR markup matches; components
// hydrate metadata from localStorage and Cache Storage in onMounted.
const savedPosts = ref<OfflinePost[]>([]);
const offlineSlugs = ref(new Set<string>());
const pendingSlugs = ref(new Set<string>());
let refreshSeq = 0;

function isClient(): boolean {
	return typeof window !== "undefined";
}

/** Whether this browser can persist and serve explicit offline post copies. */
export function offlineSaveSupported(): boolean {
	return (
		isClient() &&
		typeof navigator !== "undefined" &&
		"serviceWorker" in navigator &&
		"caches" in window
	);
}

export function offlinePostPath(slug: string): string {
	return `/posts/${slug}`;
}

/** Backend post slugs are lowercase alphanumerics joined by single hyphens. */
export function isSafeOfflineSlug(slug: string): boolean {
	return /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug);
}

function parseStored(raw: string): OfflinePost[] {
	try {
		const parsed: unknown = JSON.parse(raw);
		if (!Array.isArray(parsed)) return [];
		const seen = new Set<string>();
		const out: OfflinePost[] = [];
		for (const item of parsed) {
			if (!item || typeof item !== "object") continue;
			const candidate = item as Record<string, unknown>;
			const { slug, title, path, saved_at } = candidate;
			if (
				typeof slug !== "string" ||
				!isSafeOfflineSlug(slug) ||
				typeof title !== "string" ||
				!title ||
				typeof path !== "string" ||
				path !== offlinePostPath(slug) ||
				typeof saved_at !== "string" ||
				Number.isNaN(Date.parse(saved_at)) ||
				seen.has(slug)
			) {
				continue;
			}
			seen.add(slug);
			out.push({ slug, title, path, saved_at });
			if (out.length >= MAX_SAVED_POSTS) break;
		}
		return out;
	} catch {
		return [];
	}
}

function readStored(): OfflinePost[] {
	return parseStored(readStoredValue(OFFLINE_POSTS_STORAGE_KEY) ?? "");
}

function writeStored(items: OfflinePost[]): void {
	try {
		writeStoredValue(OFFLINE_POSTS_STORAGE_KEY, JSON.stringify(items));
	} catch {
		// Storage full/unavailable — the in-memory list still works this visit.
	}
}

function reloadStored(): void {
	savedPosts.value = readStored();
}

// Serialize save/remove metadata read-modify-write cycles so concurrent saves
// from two components cannot drop each other's row.
let metadataQueue: Promise<void> = Promise.resolve();
function enqueueMetadata<T>(task: () => Promise<T>): Promise<T> {
	const run = metadataQueue.then(task, task);
	metadataQueue = run.then(
		() => undefined,
		() => undefined,
	);
	return run;
}

// Cross-tab sync: another tab's save/remove updates the shared localStorage;
// reload the in-memory list and let callers re-check availability.
let storageListenerInstalled = false;
function installStorageListener(): void {
	if (storageListenerInstalled || typeof window === "undefined") return;
	storageListenerInstalled = true;
	window.addEventListener("storage", (event) => {
		if (event.key === OFFLINE_POSTS_STORAGE_KEY) reloadStored();
	});
}

export function useOfflinePosts() {
	if (isClient()) installStorageListener();

	async function refreshOfflineStatus(): Promise<void> {
		reloadStored();
		const seq = ++refreshSeq;
		const available = new Set<string>();
		if (isClient() && "caches" in window) {
			try {
				const cache = await window.caches.open(OFFLINE_POSTS_CACHE_NAME);
				const origin = window.location.origin;
				await Promise.all(
					savedPosts.value.map(async (post) => {
						try {
							const url = new URL(post.path, origin).href;
							const cached =
								(await cache.match(url)) ??
								(await cache.match(url, { ignoreSearch: true, ignoreVary: true }));
							if (cached) available.add(post.slug);
						} catch {
							// One unreadable lookup must not drop the rest.
						}
					}),
				);
			} catch {
				// CacheStorage unavailable/blocked — treat as nothing offline.
			}
		}
		if (seq === refreshSeq) offlineSlugs.value = available;
	}

	/** Check ONE slug against the offline cache (O(1) instead of scanning the
	 *  whole saved library on every article page mount). */
	async function refreshPostAvailability(slug: string): Promise<boolean> {
		if (!isClient() || !isSafeOfflineSlug(slug)) return false;
		reloadStored();
		const saved = savedPosts.value.some((post) => post.slug === slug);
		let available = false;
		if (saved && "caches" in window) {
			try {
				const cache = await window.caches.open(OFFLINE_POSTS_CACHE_NAME);
				const url = new URL(offlinePostPath(slug), window.location.origin).href;
				available = Boolean(await cache.match(url));
			} catch {
				available = false;
			}
		}
		const current = offlineSlugs.value.has(slug);
		if (available !== current) {
			const next = new Set(offlineSlugs.value);
			if (available) next.add(slug);
			else next.delete(slug);
			offlineSlugs.value = next;
		}
		return available;
	}

	async function savePost(input: { slug: string; title: string }): Promise<boolean> {
		if (!isClient()) return false;
		const slug = input.slug.trim();
		const title = input.title.trim();
		if (!isSafeOfflineSlug(slug) || !title) return false;
		if (!offlineSaveSupported() || pendingSlugs.value.has(slug)) return false;
		const path = offlinePostPath(slug);
		pendingSlugs.value.add(slug);
		try {
			const sw = await getServiceWorkerClient();
			const result = await sendServiceWorkerMessage(sw, {
				type: "offline-save-posts",
				posts: [path],
			});
			const ack = result.ack;
			const cached =
				ack && Array.isArray(ack.cached)
					? ack.cached.filter((value): value is string => typeof value === "string")
					: [];
			if (!ack || ack.ok !== true || !cached.includes(path)) return false;
			const dropped = await enqueueMetadata(async () => {
				reloadStored();
				const next: OfflinePost[] = [
					{ slug, title, path, saved_at: new Date().toISOString() },
					...savedPosts.value.filter((post) => post.slug !== slug),
				];
				const kept = next.slice(0, MAX_SAVED_POSTS);
				const droppedPosts = next.slice(MAX_SAVED_POSTS);
				savedPosts.value = kept;
				writeStored(kept);
				return droppedPosts.map((post) => post.path);
			});
			if (dropped.length > 0 && sw) {
				void sendServiceWorkerMessage(sw, { type: "offline-remove-posts", posts: dropped });
			}
			if (dropped.length > 0) {
				await refreshOfflineStatus();
			} else {
				await refreshPostAvailability(slug);
			}
			return true;
		} finally {
			pendingSlugs.value.delete(slug);
		}
	}

	async function removePost(slug: string): Promise<void> {
		if (!isClient() || !isSafeOfflineSlug(slug)) return;
		pendingSlugs.value.add(slug);
		try {
			const sw = await getServiceWorkerClient();
			if (!sw) {
				await enqueueMetadata(async () => {
					reloadStored();
					const next = savedPosts.value.filter((post) => post.slug !== slug);
					savedPosts.value = next;
					writeStored(next);
				});
				return;
			}
			const result = await sendServiceWorkerMessage(sw, {
				type: "offline-remove-posts",
				posts: [offlinePostPath(slug)],
			});
			// Only commit metadata removal after the cache delete is acked (or on
			// legacy no-port workers), so a failed remove leaves a retryable row
			// instead of an orphaned cached document claiming to be gone.
			if (result.viaPort && (!result.ack || result.ack.ok !== true)) return;
			await enqueueMetadata(async () => {
				reloadStored();
				const next = savedPosts.value.filter((post) => post.slug !== slug);
				savedPosts.value = next;
				writeStored(next);
			});
		} finally {
			pendingSlugs.value.delete(slug);
			await refreshPostAvailability(slug);
		}
	}

	function isSaved(slug: string): boolean {
		return savedPosts.value.some((post) => post.slug === slug);
	}

	function isAvailable(slug: string): boolean {
		return offlineSlugs.value.has(slug);
	}

	function isPending(slug: string): boolean {
		return pendingSlugs.value.has(slug);
	}

	return {
		posts: savedPosts,
		offlineSlugs,
		pendingSlugs,
		refreshOfflineStatus,
		refreshPostAvailability,
		savePost,
		removePost,
		isSaved,
		isAvailable,
		isPending,
	};
}
