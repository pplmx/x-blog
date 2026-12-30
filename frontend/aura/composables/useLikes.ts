import { ref } from "vue";

import { readStoredValue, writeStoredValue } from "~~/utils/safeStorage";
import { whenClientReady } from "./useHydrated";

// Per-user "liked this post" markers, persisted client-side so a visitor can
// like a post at most once. Without this, POST /like incremented
// unconditionally and the count could be inflated unboundedly.
const STORAGE_KEY = "x_blog_liked_posts";

function isClient(): boolean {
	return typeof window !== "undefined";
}

function canUseNuxt(): boolean {
	return typeof useState === "function";
}

function loadFromStorage(): Set<number> {
	const raw = readStoredValue(STORAGE_KEY);
	if (!raw) return new Set();
	try {
		const arr: unknown = JSON.parse(raw);
		return new Set(Array.isArray(arr) ? (arr as number[]) : []);
	} catch {
		return new Set();
	}
}

function saveToStorage(markers: Set<number>): void {
	try {
		writeStoredValue(STORAGE_KEY, JSON.stringify([...markers]));
	} catch {
		// Storage full/unavailable — silently ignore
	}
}

/**
 * Tracks which posts the current visitor has liked, shared across components
 * via a Nuxt `useState` singleton (module-scoped ref fallback in vitest).
 */
/** Latest active store ref so logout can clear it without creating the state. */
let activeLikes: Ref<Set<number>> | null = null;

/** Clear local liked-post markers on logout without initializing the store. */
export function clearLikesForLogout(): void {
	if (!isClient()) return;
	if (activeLikes) activeLikes.value = new Set();
	saveToStorage(new Set());
}

export function useLikes() {
	const liked = canUseNuxt()
		? useState<Set<number>>("x_blog_liked_set", () => loadFromStorage())
		: ref<Set<number>>(loadFromStorage());
	if (isClient()) activeLikes = liked;

	// Re-read storage client-side after hydration (SSR initializes empty) so
	// the first client render matches the server markup.
	whenClientReady(() => {
		if (canUseNuxt() && isClient() && liked.value.size === 0) {
			liked.value = loadFromStorage();
		}
	});

	function isLiked(postId: number): boolean {
		return liked.value.has(postId);
	}

	function recordLike(postId: number): void {
		if (!isClient()) return;
		liked.value = new Set(liked.value).add(postId);
	}
	function undoLike(postId: number): void {
		if (!isClient()) return;
		const next = new Set(liked.value);
		next.delete(postId);
		liked.value = next;
	}

	// Persist whenever the marker set changes.
	function persist(): void {
		saveToStorage(liked.value);
	}

	return { liked, isLiked, recordLike, undoLike, persist };
}
