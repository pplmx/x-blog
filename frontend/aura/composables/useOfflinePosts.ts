/** Device-local explicit offline post library backed by the service worker cache `xblog-offline-posts-v1`. */
import { ref } from "vue";

/** Must match OFFLINE_POSTS_CACHE_NAME in public/sw.js. */
export const OFFLINE_POSTS_CACHE_NAME = "xblog-offline-posts-v1";
/** Must match OFFLINE_CACHE_NAME in public/sw.js (bounded runtime cache). */
export const OFFLINE_RUNTIME_CACHE_NAME = "xblog-offline-v1";
export const OFFLINE_POSTS_STORAGE_KEY = "xblog_offline_posts_v1";
const MAX_SAVED_POSTS = 200;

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
				!slug ||
				slug.includes("/") ||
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
	if (!isClient()) return [];
	try {
		return parseStored(localStorage.getItem(OFFLINE_POSTS_STORAGE_KEY) ?? "");
	} catch {
		return [];
	}
}

function writeStored(items: OfflinePost[]): void {
	if (!isClient()) return;
	try {
		localStorage.setItem(OFFLINE_POSTS_STORAGE_KEY, JSON.stringify(items));
	} catch {
		// Storage full/unavailable — the in-memory list still works this visit.
	}
}

function reloadStored(): void {
	savedPosts.value = readStored();
}

async function getSwClient(): Promise<ServiceWorker | null> {
	if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return null;
	if (navigator.serviceWorker.controller) return navigator.serviceWorker.controller;
	try {
		const reg = await navigator.serviceWorker.ready;
		return reg.active ?? null;
	} catch {
		return null;
	}
}

/** Send a message to the SW and resolve with the ack it posts on the transferred port. */
async function sendSwMessage(
	message: Record<string, unknown>,
	timeoutMs = 20_000,
): Promise<Record<string, unknown> | null> {
	const sw = await getSwClient();
	if (!sw) return null;
	if (typeof MessageChannel === "undefined") return null;
	return new Promise((resolve) => {
		const channel = new MessageChannel();
		let settled = false;
		const timer = setTimeout(() => finish(null), timeoutMs);
		function finish(value: Record<string, unknown> | null) {
			if (settled) return;
			settled = true;
			clearTimeout(timer);
			try {
				channel.port1.close();
			} catch {
				// already closed
			}
			resolve(value);
		}
		channel.port1.onmessage = (event) => {
			const data = event?.data;
			finish(data && typeof data === "object" ? (data as Record<string, unknown>) : null);
		};
		try {
			sw.postMessage(message, [channel.port2]);
		} catch {
			finish(null);
		}
	});
}

export function useOfflinePosts() {
	async function refreshOfflineStatus(): Promise<void> {
		reloadStored();
		const seq = ++refreshSeq;
		const available = new Set<string>();
		if (isClient() && "caches" in window) {
			try {
				const cache = await window.caches.open(OFFLINE_POSTS_CACHE_NAME);
				await Promise.all(
					savedPosts.value.map(async (post) => {
						try {
							const cached = await cache.match(new URL(post.path, window.location.origin).href);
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

	async function savePost(input: { slug: string; title: string }): Promise<boolean> {
		if (!isClient()) return false;
		const slug = input.slug.trim();
		const title = input.title.trim();
		if (!slug || slug.includes("/") || !title) return false;
		if (!offlineSaveSupported() || pendingSlugs.value.has(slug)) return false;
		const path = offlinePostPath(slug);
		pendingSlugs.value.add(slug);
		try {
			const ack = await sendSwMessage({ type: "offline-save-posts", posts: [path] });
			const cached =
				ack && Array.isArray(ack.cached)
					? ack.cached.filter((value): value is string => typeof value === "string")
					: [];
			if (!ack || ack.ok !== true || !cached.includes(path)) return false;
			reloadStored();
			const next: OfflinePost[] = [
				{ slug, title, path, saved_at: new Date().toISOString() },
				...savedPosts.value.filter((post) => post.slug !== slug),
			].slice(0, MAX_SAVED_POSTS);
			savedPosts.value = next;
			writeStored(next);
			await refreshOfflineStatus();
			return true;
		} finally {
			pendingSlugs.value.delete(slug);
		}
	}

	async function removePost(slug: string): Promise<void> {
		if (!isClient() || !slug) return;
		reloadStored();
		const next = savedPosts.value.filter((post) => post.slug !== slug);
		savedPosts.value = next;
		writeStored(next);
		pendingSlugs.value.add(slug);
		try {
			await sendSwMessage({ type: "offline-remove-posts", posts: [offlinePostPath(slug)] });
		} finally {
			pendingSlugs.value.delete(slug);
			await refreshOfflineStatus();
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
		savePost,
		removePost,
		isSaved,
		isAvailable,
		isPending,
	};
}
