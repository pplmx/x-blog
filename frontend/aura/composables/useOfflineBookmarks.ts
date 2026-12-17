/** Bridge `/bookmarks` to the service-worker offline cache (`xblog-bookmarks-v1`) for precache/prune and availability badges. */
import { ref } from "vue";
import { useBookmarks } from "./useBookmarks";

/** Must match BOOKMARKS_CACHE_NAME in public/sw.js. */
export const OFFLINE_BOOKMARKS_CACHE = "xblog-bookmarks-v1";

// Module-scoped so every useOfflineBookmarks() instance shares ONE reactive
// availability set (same singleton rationale as useBookmarks/useReaderAuth).
const offlineSlugs = ref(new Set<string>());

function isClient(): boolean {
	return typeof window !== "undefined" && "caches" in window;
}

/** Resolve a service worker client to message — the controller if this page is
 *  under its control, else the active worker of the registration (works even on
 *  the very first visit before the SW takes control). Fire-and-forget: if no
 *  worker is reachable (no SW support, or not yet installed) we quietly skip. */
async function getSwClient(): Promise<ServiceWorker | null> {
	if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return null;
	if (navigator.serviceWorker.controller) return navigator.serviceWorker.controller;
	try {
		const reg = await navigator.serviceWorker.ready;
		return reg.active;
	} catch {
		return null;
	}
}

export function useOfflineBookmarks() {
	const { bookmarks } = useBookmarks();

	/** Recompute the set of saved-post slugs currently present in the bookmarks
	 *  offline cache. Call after mounting the page and after a precache settles. */
	async function refreshOfflineStatus(): Promise<void> {
		if (!isClient()) {
			offlineSlugs.value = new Set();
			return;
		}
		const available = new Set<string>();
		try {
			const cache = await window.caches.open(OFFLINE_BOOKMARKS_CACHE);
			for (const b of bookmarks.value) {
				if (await cache.match(new URL(`/posts/${b.slug}`, window.location.origin).href)) {
					available.add(b.slug);
				}
			}
		} catch {
			// CacheStorage unavailable/blocked — treat as nothing offline.
		}
		offlineSlugs.value = available;
	}

	/** Ask the SW to fetch-and-cache each saved post path, then re-read the cache
	 *  shortly after so the indicator reflects the new availability. */
	async function precache(paths: string[]): Promise<void> {
		if (paths.length === 0) return;
		const sw = await getSwClient();
		if (sw) sw.postMessage({ type: "offline-precache", posts: paths });
		// The SW write is fire-and-forget; re-query a couple of beats later so
		// the offline indicator tracks the finished fetch pass.
		setTimeout(() => void refreshOfflineStatus(), 1500);
		setTimeout(() => void refreshOfflineStatus(), 4000);
	}

	/** Ask the SW to drop the unsaved post paths, then reflect the change in the
	 *  indicator immediately (the cache delete is fast). */
	async function prune(paths: string[]): Promise<void> {
		if (paths.length === 0) return;
		const sw = await getSwClient();
		if (sw) sw.postMessage({ type: "offline-unbookmark", posts: paths });
		await refreshOfflineStatus();
	}

	function isAvailable(slug: string): boolean {
		return offlineSlugs.value.has(slug);
	}

	return { offlineSlugs, refreshOfflineStatus, precache, prune, isAvailable };
}
