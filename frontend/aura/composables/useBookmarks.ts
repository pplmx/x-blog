import { computed, type Ref, ref } from "vue";

import { readStoredValue, writeStoredValue } from "~~/utils/safeStorage";
import { whenClientReady } from "./useHydrated";

export interface Bookmark {
	id: number;
	title: string;
	slug: string;
	excerpt?: string | null;
	cover_image?: string | null;
	created_at: string;
	folder_id?: number | null;
	folder_name?: string | null;
	/** Queue state: true = Done, false/absent = To-read. */
	done?: boolean;
	category?: { id: number; name: string } | null;
	tags: { id: number; name: string }[];
}

const STORAGE_KEY = "x_blog_bookmarks";
const STATE_KEY = "x_blog_bookmarks_state";

function isClient(): boolean {
	return typeof window !== "undefined";
}

// Whether Nuxt globals (useState) are available. In vitest they aren't, so we
// fall back to a plain module-scoped ref (see the isClient guard below).
function canUseNuxt(): boolean {
	return typeof useState === "function";
}

// localStorage is client-only, but useState initializes during SSR where
// window is undefined — the server serializes an empty array and the client
// reuses it, so on a full page load we must re-read storage once, client-side,
// before any user interaction. Guarded so we don't clobber genuine edits.
let hydratedFromStorage = false;
/** Latest active store ref so logout can clear it without creating the state. */
let activeBookmarks: Ref<Bookmark[]> | null = null;
function ensureClientHydration(bookmarks: Ref<Bookmark[]>): void {
	if (!isClient() || hydratedFromStorage) return;
	bookmarks.value = loadFromStorage();
	hydratedFromStorage = true;
}

function loadFromStorage(): Bookmark[] {
	const raw = readStoredValue(STORAGE_KEY);
	if (!raw) return [];
	try {
		return JSON.parse(raw) as Bookmark[];
	} catch {
		return [];
	}
}

function saveToStorage(bookmarks: Bookmark[]): void {
	try {
		writeStoredValue(STORAGE_KEY, JSON.stringify(bookmarks));
	} catch {
		// Storage full/unavailable or unserializable — silently ignore
	}
}

/** Clear the local bookmark store/storage on logout without initializing it. */
export function clearBookmarksForLogout(): void {
	if (!isClient()) return;
	if (activeBookmarks) activeBookmarks.value = [];
	saveToStorage([]);
}

export function useBookmarks() {
	// Backing array is a Nuxt `useState` singleton so every consumer
	// (BookmarkButton, Sidebar count, /bookmarks page) shares one reactive
	// source — a plain `ref()` per call kept each component's bookmarks out of
	// sync until a reload. In vitest there is no `useState`, so
	// use a local ref (tests stub useState explicitly to exercise the shared path).
	const bookmarks = canUseNuxt()
		? useState<Bookmark[]>(STATE_KEY, () => loadFromStorage())
		: ref<Bookmark[]>(loadFromStorage());
	if (isClient()) activeBookmarks = bookmarks;

	// On a full page load the useState value arrives SSR-serialized (empty when
	// window was undefined on the server); defer the storage re-read until after
	// hydration so the first client render matches the server-markup bookmark
	// buttons on public pages (same contract as useLikes/whenClientReady).
	whenClientReady(() => {
		if (canUseNuxt() && isClient()) {
			ensureClientHydration(bookmarks);
		}
	});

	function isBookmarked(id: number): boolean {
		return bookmarks.value.some((b) => b.id === id);
	}

	function addBookmark(post: Bookmark): void {
		if (!isClient()) return;
		if (isBookmarked(post.id)) return;
		bookmarks.value = [...bookmarks.value, post];
		saveToStorage(bookmarks.value);
	}

	function removeBookmark(id: number): void {
		if (!isClient()) return;
		const before = bookmarks.value.length;
		bookmarks.value = bookmarks.value.filter((b) => b.id !== id);
		if (bookmarks.value.length !== before) {
			saveToStorage(bookmarks.value);
		}
	}

	function toggleBookmark(post: Bookmark): void {
		if (!isClient()) return;
		if (isBookmarked(post.id)) {
			removeBookmark(post.id);
		} else {
			addBookmark(post);
		}
	}

	function clearBookmarks(): void {
		if (!isClient()) return;
		bookmarks.value = [];
		saveToStorage(bookmarks.value);
	}

	/** Move a saved post between To-read and Done. The
	 *  /bookmarks page marks a post Done when it's read, pruning the To-read
	 *  queue; marking it back To-read restores it to the queue. */
	function setDone(id: number, done: boolean): void {
		if (!isClient()) return;
		const target = bookmarks.value.find((b) => b.id === id);
		if (!target) return;
		bookmarks.value = bookmarks.value.map((b) => (b.id === id ? { ...b, done } : b));
		saveToStorage(bookmarks.value);
	}

	/** Replace the whole list (used by cloud sync to adopt the merged server
	 * list as the local truth; dedupes defensively by post id). */
	function replaceBookmarks(items: Bookmark[]): void {
		if (!isClient()) return;
		const seen = new Set<number>();
		const deduped: Bookmark[] = [];
		for (const b of items) {
			if (seen.has(b.id)) continue;
			seen.add(b.id);
			deduped.push(b);
		}
		bookmarks.value = deduped;
		saveToStorage(bookmarks.value);
	}

	function refresh(): void {
		bookmarks.value = loadFromStorage();
	}

	const bookmarkCount = computed(() => bookmarks.value.length);

	// Queue-state counts: a saved post is either still
	// To-read (the queue) or already Done. `done` is false/absent when not set.
	const toReadCount = computed(() => bookmarks.value.filter((b) => !b.done).length);
	const doneCount = computed(() => bookmarks.value.filter((b) => b.done).length);

	return {
		bookmarks,
		isBookmarked,
		addBookmark,
		removeBookmark,
		toggleBookmark,
		clearBookmarks,
		setDone,
		replaceBookmarks,
		bookmarkCount,
		toReadCount,
		doneCount,
		refresh,
	};
}
