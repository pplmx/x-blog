/** Client-only full-text index over bookmarked posts cached by the service worker. */
import { shallowRef } from "vue";

import type { Bookmark } from "./useBookmarks";
import { OFFLINE_BOOKMARKS_CACHE } from "./useOfflineBookmarks";

/** Keep the in-memory index bounded even if a cached page is unexpectedly large. */
export const MAX_OFFLINE_INDEX_TEXT = 50_000;
const SNIPPET_RADIUS = 60;

/** Extract normalized searchable article text from a cached SSR HTML document. */
export function extractOfflineSearchText(html: string): string {
	if (!html || typeof DOMParser === "undefined") return "";
	try {
		const doc = new DOMParser().parseFromString(html, "text/html");
		for (const node of doc.querySelectorAll("script, style, noscript")) {
			node.remove();
		}
		const root = doc.querySelector(".prose-config") ?? doc.querySelector("article") ?? doc.body;
		const text = (root?.textContent ?? "").replace(/\s+/g, " ").trim().toLowerCase();
		return text.slice(0, MAX_OFFLINE_INDEX_TEXT);
	} catch {
		return "";
	}
}

export interface OfflineCacheSnapshot {
	/** Slugs whose document is present in the offline cache. */
	available: Set<string>;
	/** Extracted searchable text keyed by slug (present docs only). */
	texts: Map<string, string>;
}

/** Single cache pass producing both availability badges and the text index. */
export async function buildOfflineCacheSnapshot(
	bookmarks: Bookmark[],
	cacheName: string = OFFLINE_BOOKMARKS_CACHE,
): Promise<OfflineCacheSnapshot> {
	const snapshot: OfflineCacheSnapshot = { available: new Set(), texts: new Map() };
	if (typeof window === "undefined" || !("caches" in window) || bookmarks.length === 0) {
		return snapshot;
	}
	let cache: Cache;
	try {
		cache = await window.caches.open(cacheName);
	} catch {
		return snapshot;
	}
	const origin = window.location.origin;
	await Promise.all(
		bookmarks.map(async (bookmark) => {
			if (!bookmark.slug) return;
			try {
				const url = new URL(`/posts/${bookmark.slug}`, origin).href;
				const response = await cache.match(url);
				if (!response || response.ok === false) return;
				snapshot.available.add(bookmark.slug);
				const text = extractOfflineSearchText(await response.text());
				if (text) snapshot.texts.set(bookmark.slug, text);
			} catch {
				// One unreadable cache entry must not drop the rest of the scan.
			}
		}),
	);
	return snapshot;
}

/** Read cached bookmark documents and return a slug → lowercase text map. */
export async function buildOfflineSearchIndex(
	bookmarks: Bookmark[],
	cacheName: string = OFFLINE_BOOKMARKS_CACHE,
): Promise<Map<string, string>> {
	return (await buildOfflineCacheSnapshot(bookmarks, cacheName)).texts;
}

/** Return a short context window around the first match, or null when absent. */
export function makeOfflineSnippet(
	text: string,
	query: string,
	radius: number = SNIPPET_RADIUS,
): string | null {
	const needle = query.trim().toLowerCase();
	if (!text || !needle) return null;
	const at = text.toLowerCase().indexOf(needle);
	if (at < 0) return null;
	const start = Math.max(0, at - radius);
	const end = Math.min(text.length, at + needle.length + radius);
	return `${start > 0 ? "…" : ""}${text.slice(start, end).trim()}${end < text.length ? "…" : ""}`;
}

export function useOfflineSearchIndex() {
	const offlineIndex = shallowRef<Map<string, string>>(new Map());
	let generation = 0;

	async function refresh(bookmarks: Bookmark[]): Promise<void> {
		const current = ++generation;
		const next = await buildOfflineSearchIndex(bookmarks);
		// A slower earlier build must never replace the latest bookmark set's index.
		if (current === generation) offlineIndex.value = next;
	}

	/** One pass that updates the index and returns cache availability too. */
	async function refreshWithAvailability(bookmarks: Bookmark[]): Promise<Set<string>> {
		const current = ++generation;
		const snapshot = await buildOfflineCacheSnapshot(bookmarks);
		if (current === generation) offlineIndex.value = snapshot.texts;
		return snapshot.available;
	}

	function matches(slug: string, query: string): boolean {
		const needle = query.trim().toLowerCase();
		if (!needle) return false;
		return offlineIndex.value.get(slug)?.includes(needle) ?? false;
	}

	function snippet(slug: string, query: string): string | null {
		const text = offlineIndex.value.get(slug);
		if (!text) return null;
		return makeOfflineSnippet(text, query);
	}

	return { offlineIndex, refresh, refreshWithAvailability, matches, snippet };
}
