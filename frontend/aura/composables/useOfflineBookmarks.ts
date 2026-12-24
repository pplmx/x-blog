/** Bridge `/bookmarks` to the service-worker offline cache (`xblog-bookmarks-v1`) for precache/prune and availability badges. */
import { ref } from "vue";

import { getServiceWorkerClient, sendServiceWorkerMessage } from "~~/utils/serviceWorkerClient";
import { useBookmarks } from "./useBookmarks";

/** Must match BOOKMARKS_CACHE_NAME in public/sw.js. */
export const OFFLINE_BOOKMARKS_CACHE = "xblog-bookmarks-v1";
/** Must match BOOKMARKS_CACHE_MAX in public/sw.js. */
export const OFFLINE_BOOKMARKS_CACHE_MAX = 200;

// Module-scoped so every useOfflineBookmarks() instance shares ONE reactive
// availability set (same singleton rationale as useBookmarks/useReaderAuth).
const offlineSlugs = ref(new Set<string>());

function isClient(): boolean {
	return typeof window !== "undefined" && "caches" in window;
}

function sameSlugSet(current: Set<string>, next: Set<string>): boolean {
	if (current.size !== next.size) return false;
	for (const slug of next) {
		if (!current.has(slug)) return false;
	}
	return true;
}

export function useOfflineBookmarks() {
	const { bookmarks } = useBookmarks();

	/** Recompute the set of saved-post slugs currently present in the bookmarks
	 *  offline cache. Call after mounting the page and after a precache settles. */
	async function refreshOfflineStatus(): Promise<void> {
		if (!isClient()) {
			if (offlineSlugs.value.size > 0) offlineSlugs.value = new Set();
			return;
		}
		const available = new Set<string>();
		try {
			const cache = await window.caches.open(OFFLINE_BOOKMARKS_CACHE);
			const origin = window.location.origin;
			const found = await Promise.all(
				bookmarks.value.map(async (b) => {
					try {
						const hit = await cache.match(new URL(`/posts/${b.slug}`, origin).href);
						return hit ? b.slug : null;
					} catch {
						return null;
					}
				}),
			);
			for (const slug of found) {
				if (slug) available.add(slug);
			}
		} catch {
			// CacheStorage unavailable/blocked — treat as nothing offline.
		}
		// Keep the same Set identity when membership is unchanged so watchers
		// (bookmarks.vue index rebuild) do not re-parse every cached HTML
		// document after a no-op refresh.
		if (!sameSlugSet(offlineSlugs.value, available)) {
			offlineSlugs.value = available;
		}
	}

	/** Apply an availability set produced by a combined cache scan. */
	function applyOfflineAvailability(next: Set<string>): void {
		if (!sameSlugSet(offlineSlugs.value, next)) {
			offlineSlugs.value = next;
		}
	}

	/** Ask the SW to fetch-and-cache each saved post path. With a MessagePort
	 *  the refresh happens on the ack (no polling timers); the legacy fallback
	 *  only covers environments without MessageChannel. */
	async function precache(paths: string[]): Promise<void> {
		if (paths.length === 0) return;
		const sw = await getServiceWorkerClient();
		if (!sw) return;
		const result = await sendServiceWorkerMessage(sw, { type: "offline-precache", posts: paths });
		if (result.viaPort) {
			await refreshOfflineStatus();
			return;
		}
		setTimeout(() => void refreshOfflineStatus(), 1500);
		setTimeout(() => void refreshOfflineStatus(), 4000);
	}

	/** Ask the SW to drop the unsaved post paths, wait for its ack, then reflect
	 *  the deletion instead of guessing with a post-message refresh race. */
	async function prune(paths: string[]): Promise<void> {
		if (paths.length === 0) return;
		const sw = await getServiceWorkerClient();
		if (sw) {
			await sendServiceWorkerMessage(sw, { type: "offline-unbookmark", posts: paths });
		}
		await refreshOfflineStatus();
	}

	function isAvailable(slug: string): boolean {
		return offlineSlugs.value.has(slug);
	}

	return {
		offlineSlugs,
		refreshOfflineStatus,
		applyOfflineAvailability,
		precache,
		prune,
		isAvailable,
	};
}
