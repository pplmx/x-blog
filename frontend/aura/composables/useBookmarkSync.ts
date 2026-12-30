/**
 * Mirror localStorage bookmarks to the reader cloud API. Signed-in add/remove
 * writes are best-effort; `mergeLocalToCloud` pushes local ids then adopts the
 * server union on login/page mount.
 */

import type { ReaderBookmarkItem } from "~~/api/reader/bookmarks";
import { readStoredValue } from "~~/utils/safeStorage";
import type { Bookmark } from "./useBookmarks";
import { useBookmarks } from "./useBookmarks";
import { useOfflineBookmarks } from "./useOfflineBookmarks";

const READER_TOKEN_KEY = "reader_token";

function readerToken(): string | null {
	return readStoredValue(READER_TOKEN_KEY) || null;
}

function hasReaderToken(): boolean {
	return readerToken() !== null;
}

/** A queued cloud write belongs to the session that enqueued it; an account
 *  switch while it waits must not replay it with the next reader's token. */
function isCurrentSession(token: string): boolean {
	return readerToken() === token;
}

/** Surface dead-session errors to the reader; transient failures stay silent until the next merge. */
export type SyncIssue = "auth" | null;

/**
 * Module-scoped so every useBookmarkSync() instance shares ONE auth-warning
 * flag: a mirror failure on a post-page BookmarkButton (its own instance) still
 * lights the banner on /bookmarks (a different instance). Same singleton
 * rationale as useBookmarks()/useReaderAuth(). Tests reset it in beforeEach.
 */
export const syncIssue = ref<SyncIssue>(null);

/** Non-null when the last sync attempt proved the stored session is dead
 *. The bookmarks page renders a dismissible warning off this; the
 *  toggle itself keeps working locally. */
export function clearSyncIssue(): void {
	syncIssue.value = null;
}

/**
 * Bumped by every Clear-all so an in-flight merge can tell that the local list
 * was intentionally wiped while it was pushing/pulling (deep-dive finding, cf.
 *). A merge that started before the clear MUST NOT replace the local
 * list with its (now stale) pull snapshot — that would resurrect cleared
 * bookmarks in the UI until the next clear/merge, silently undoing Clear-all.
 */
let clearEpoch = 0;

// Cloud-write serialization for Clear-all hardening. A PUT that is
// already in flight when Clear-all fires can reach the server AFTER the clear's
// DELETE and re-create the id cloud-side — the per-PUT membership check only
// stops FUTURE PUTs, and the epoch gate only keeps the local list clean, so the
// next merge would pull the resurrected row straight back down. To close it,
// Clear-all waits for every in-flight cloud write to land BEFORE issuing the
// DELETE, so the DELETE is always the last write it knows about.
let pendingWrites = 0;
let settleWrites: (() => void) | null = null;

/** Run a cloud write, tracking it so Clear-all can await it before wiping. */
function withPendingWrite<T>(fn: () => T | Promise<T>): Promise<T> {
	pendingWrites += 1;
	// Defer fn into the promise chain (rather than calling it first) so a mock
	// that returns undefined or a synchronous throw can never leak the increment:
	// the finally always runs and decrements.
	return Promise.resolve()
		.then(fn)
		.finally(() => {
			pendingWrites -= 1;
			if (pendingWrites === 0 && settleWrites) {
				const resolve = settleWrites;
				settleWrites = null;
				resolve();
			}
		});
}

/** Resolves once every tracked in-flight cloud write has settled. */
function waitForWritesIdle(): Promise<void> {
	if (pendingWrites === 0) return Promise.resolve();
	return new Promise<void>((resolve) => {
		settleWrites = resolve;
	});
}

// Per-post cloud-write serialization (deep-dive finding): a rapid add→remove
// (or remove→add) re-toggle on the SAME post issues mirrorAdd (PUT) and
// mirrorRemove (DELETE) as independent in-flight requests. HTTP gives no
// ordering guarantee, so the DELETE can land BEFORE the PUT — the server keeps
// the bookmark and the next /bookmarks merge (mergeLocalToCloud) silently
// resurrects it, undoing the reader's removal with no recovery path. The
// plain pendingWrites count only orders Clear-all vs other writes, not two
// mirrors of one post. Chain per-post id so the LAST local intent is always
// the LAST request to reach the server.
const postWriteChains = new Map<number, Promise<void>>();

/** Run a cloud write for `postId` AFTER any earlier in-flight write for the
 *  same post settles, preserving add/remove intent order (see above).
 *
 *  Returns the write's own promise (a failure rejects to the caller, so
 *  mirrorAdd/mirrorRemove's noteFailure/auth surface still fires), while the
 *  stored chain tail is the caught variant — a failed write never wedges the
 *  next queued write for that post. */
function chainPostWrite(postId: number, fn: () => Promise<void>): Promise<void> {
	const prev = postWriteChains.get(postId) ?? Promise.resolve();
	const run = prev.then(fn);
	postWriteChains.set(
		postId,
		run.catch(() => {}),
	);
	return run;
}

/** True when a mirror/merge rejection means the stored session is unusable. */
function isAuthFailure(err: unknown): boolean {
	const status =
		(err as { response?: { status?: number } })?.response?.status ??
		(err as { status?: number })?.status;
	return status === 401 || status === 403;
}

/** Map a cloud bookmark row to the local Bookmark shape (they already mirror;
 * only created_at nullability differs, which the page tolerates). */
function toLocalBookmark(item: ReaderBookmarkItem): Bookmark {
	return {
		id: item.id,
		title: item.title,
		slug: item.slug,
		excerpt: item.excerpt,
		cover_image: item.cover_image,
		created_at: item.created_at ?? new Date().toISOString(),
		folder_id: item.folder_id ?? null,
		folder_name: item.folder_name ?? null,
		done: item.done ?? false,
		category: item.category,
		tags: item.tags,
	};
}

export function useBookmarkSync() {
	// Delegate the whole useBookmarks surface so every caller observes the SAME
	// reactive bookmark list (a second useBookmarks() instance inside this
	// composable would split state identity — fine under Nuxt's useState
	// singleton, but divergent in tests that exercise the ref fallback).
	const store = useBookmarks();
	const { bookmarks, addBookmark, removeBookmark, replaceBookmarks, clearBookmarks } = store;
	const offlineBookmarks = useOfflineBookmarks();

	function offlinePostPath(slug: string): string {
		return `/posts/${slug}`;
	}

	// True while a cloud reconciliation (mergeLocalToCloud) is running. The
	// bookmarks page uses this to gate its empty state: on a fresh device the
	// local list is empty until the cloud pull lands, and showing "you have no
	// bookmarks yet" during that window is a false negative (deep-dive finding).
	// Starts TRUE when a reader token is present so the very first client paint
	// of /bookmarks (before mount's merge even sets syncing) already shows the
	// in-flight hint instead of flashing the false empty state; guests (no
	// token) start false and see the real empty state immediately.
	const syncing = ref(hasReaderToken());

	/** Interpret a mirror/merge rejection: auth failures are surfaced, the rest
	 *  (offline/5xx) keep their offline-safe silence. */
	function noteFailure(err: unknown): void {
		if (isAuthFailure(err)) {
			syncIssue.value = "auth";
		}
	}

	/** Mirror a single add to the cloud. Offline-safe: errors are swallowed. */
	async function mirrorAdd(postId: number): Promise<void> {
		const token = readerToken();
		if (!token) return;
		try {
			// Count the write from ENQUEUE time, not only once its chain turn
			// starts: a second mirror queued behind a slow first one must still
			// hold Clear-all's DELETE (otherwise the queued PUT/DELETE could land
			// after the wipe and resurrect a row server-side).
			await withPendingWrite(() =>
				chainPostWrite(postId, async () => {
					if (!isCurrentSession(token)) return;
					const { addReaderBookmark } = await import("~~/api/reader/bookmarks");
					await addReaderBookmark(postId);
					if (isCurrentSession(token)) clearSyncIssue(); // the session works again — drop any stale warning
				}),
			);
		} catch (err) {
			// offline — local list is authoritative until next merge; a dead
			// session is the one case the reader must not be left in the dark.
			if (isCurrentSession(token)) noteFailure(err);
		}
	}

	/** Mirror a single remove to the cloud. Offline-safe: errors are swallowed. */
	async function mirrorRemove(postId: number): Promise<void> {
		const token = readerToken();
		if (!token) return;
		try {
			await withPendingWrite(() =>
				chainPostWrite(postId, async () => {
					if (!isCurrentSession(token)) return;
					const { removeReaderBookmark } = await import("~~/api/reader/bookmarks");
					await removeReaderBookmark(postId);
					if (isCurrentSession(token)) clearSyncIssue();
				}),
			);
		} catch (err) {
			// offline — next merge re-conciliates
			if (isCurrentSession(token)) noteFailure(err);
		}
	}

	/** Mirror a To-read/Done flip to the cloud. Chained per post like the
	 *  add/remove mirrors so a rapid done→to-read→done toggle stays ordered;
	 *  offline-safe: errors are swallowed, the next merge reconciles.
	 * */
	async function mirrorDone(postId: number, done: boolean): Promise<void> {
		const token = readerToken();
		if (!token) return;
		try {
			await withPendingWrite(() =>
				chainPostWrite(postId, async () => {
					if (!isCurrentSession(token)) return;
					const { setBookmarkDone } = await import("~~/api/reader/bookmarks");
					await setBookmarkDone(postId, done);
					if (isCurrentSession(token)) clearSyncIssue();
				}),
			);
		} catch (err) {
			// offline — next merge reconciles
			if (isCurrentSession(token)) noteFailure(err);
		}
	}

	/** Reconcile local + cloud: push local up, adopt the server union down. */
	async function mergeLocalToCloud(): Promise<void> {
		const token = readerToken();
		if (!token) return;
		syncing.value = true;
		try {
			const { addReaderBookmark, getReaderBookmarks } = await import("~~/api/reader/bookmarks");
			// Snapshot the ids we start with: the push+walk is several network
			// round-trips, and a bookmark the reader ADDS meanwhile (post page or
			// this page) is live intent that the pull must not wipe from the UI —
			// even if its mirrorAdd hasn't landed yet, the next merge reconciles.
			const startedWith = new Set(bookmarks.value.map((b) => b.id));
			// Queue state: snapshot each local row's done so
			// the pull below can't clobber it. The push only PUTs the post id —
			// the server creates a fresh row with done=false — so a bookmark the
			// reader marked Done while logged out would otherwise come back To-read
			// on the first merge (the PATCH mirror only fires for signed-in marks).
			const localDone = new Map(bookmarks.value.map((b) => [b.id, Boolean(b.done)]));
			const epoch = clearEpoch;
			// Push local bookmarks up (idempotent PUT; a full Bookmark carries the
			// post id we PUT with). Re-check membership per PUT: the iterator holds
			// the array captured when the loop STARTED, and a "Clear all" clicked
			// mid-push wipes that array — without the check the merge would keep
			// PUT-ing the just-cleared ids, some landing after the cloud DELETE
			// and resurrecting them on the server for the next merge (deep-dive
			// finding — undermines's "clear sticks to the cloud").
			for (const b of bookmarks.value) {
				if (!isCurrentSession(token)) return;
				if (!bookmarks.value.some((x) => x.id === b.id)) continue;
				// Track the PUT as a cloud write so a Clear-all fired mid-push
				// waits for THIS one to land before DELETing the cloud list —
				// otherwise it can arrive after the DELETE and resurrect the id.
				await withPendingWrite(async () => {
					if (!isCurrentSession(token)) return;
					await addReaderBookmark(b.id);
				});
			}
			if (!isCurrentSession(token)) return;
			// Pull the whole merged server list and make it the local truth.
			// The endpoint is bounded per page, so walk total_pages
			// instead of relying on one response to contain everything.
			let all: ReaderBookmarkItem[] = [];
			let page = 1;
			for (;;) {
				const res = await getReaderBookmarks(undefined, page);
				if (!isCurrentSession(token)) return;
				if (!res) break;
				all = all.concat(res.items);
				if (page >= (res.total_pages ?? 1)) break;
				page += 1;
			}
			// Reconcile the server snapshot against live local intent from DURING
			// the merge (each several round-trips):
			//  - adds: re-adopt bookmarks created mid-merge (their mirrorAdd may
			//    not have landed yet), so a fresh tap survives the replace;
			//  - removes: drop ids the reader removed mid-merge whose DELETE has
			//    not hit the server yet — the stale pull snapshot would otherwise
			//    resurrect them in the UI until the next merge.
			// Id-deduped at the end; the next merge reconciles the server rows.
			const pulled = all.map(toLocalBookmark);
			// Re-apply local done intent to rows this device already had:
			// server rows this reader synced carry their own done (PATCH-mirrored),
			// but a logged-out Done mark that was just pushed up has a server row
			// that still reads done=false — local intent wins for those. Use the
			// CURRENT local row when present so a To-read/Done flip made while
			// the merge is pulling is not reverted by the older snapshot.
			const currentById = new Map(bookmarks.value.map((b) => [b.id, b]));
			for (const b of pulled) {
				if (!localDone.has(b.id)) continue;
				const current = currentById.get(b.id);
				b.done = current ? Boolean(current.done) : Boolean(localDone.get(b.id));
			}
			const currentIds = new Set(bookmarks.value.map((b) => b.id));
			const removedDuringMerge = new Set([...startedWith].filter((id) => !currentIds.has(id)));
			const midMergeAdds = bookmarks.value.filter((b) => !startedWith.has(b.id));
			const merged = pulled.filter((b) => !removedDuringMerge.has(b.id)).concat(midMergeAdds);
			// A Clear-all that landed while the merge was in flight wins over the
			// merge's stale snapshot: the reader wiped the list (and the cloud) on
			// purpose, so restore nothing.
			if (epoch === clearEpoch && isCurrentSession(token)) {
				replaceBookmarks(merged.filter((b, i) => merged.findIndex((x) => x.id === b.id) === i));
			}
			clearSyncIssue();
		} catch (err) {
			// Cloud unreachable — keep the local list untouched. A dead session
			// must NOT replace the local list with the unreachable server truth
			// (silent deletion of local-only bookmarks), so warn instead.
			if (isCurrentSession(token)) noteFailure(err);
		} finally {
			syncing.value = false;
		}
	}

	/** Add a bookmark locally, mirroring to the cloud when signed in. */
	function add(post: Bookmark): void {
		addBookmark(post);
		void mirrorAdd(post.id);
	}

	/** Remove a bookmark locally, mirroring to the cloud when signed in. */
	function remove(postId: number): void {
		const slug = bookmarks.value.find((b) => b.id === postId)?.slug;
		removeBookmark(postId);
		// Every removal path (article/card button and /bookmarks rows) must prune
		// the service-worker bookmark cache so unsaved posts stop reading offline.
		if (slug) void offlineBookmarks.prune([offlinePostPath(slug)]);
		void mirrorRemove(postId);
	}

	/** Flip a bookmark between To-read and Done locally, mirroring to the cloud
	 * when signed in. */
	function setDone(postId: number, done: boolean): void {
		store.setDone(postId, done);
		void mirrorDone(postId, done);
	}

	/** Clear local bookmarks and mirror the clear to the cloud; false if the server copy survived. */
	async function clearAll(): Promise<boolean> {
		clearEpoch += 1; // any in-flight merge must not restore what we're wiping
		const paths = bookmarks.value.map((b) => offlinePostPath(b.slug));
		clearBookmarks();
		if (paths.length > 0) void offlineBookmarks.prune(paths);
		const token = readerToken();
		if (!token) return true;
		try {
			// Let every in-flight cloud write (mirror PUTs/DELETEs and the merge's
			// push) land BEFORE the clear's DELETE, so none can arrive after it and
			// resurrect an id server-side. The local wipe already happened, so this
			// is pure ordering insurance for the cloud hardening.
			await waitForWritesIdle();
			if (!isCurrentSession(token)) return false;
			const { clearReaderBookmarks } = await import("~~/api/reader/bookmarks");
			await clearReaderBookmarks();
			clearSyncIssue();
			return true;
		} catch (err) {
			// Cloud unreachable (or the session died) — local cleared, but the
			// server rows survive and the next merge resurrects them. Signal that
			// instead of letting the page claim a permanent clear.
			if (isCurrentSession(token)) noteFailure(err);
			return false;
		}
	}

	return {
		...store,
		isSignedIn: hasReaderToken,
		syncing,
		syncIssue,
		clearSyncIssue,
		add,
		remove,
		setDone,
		clearAll,
		mergeLocalToCloud,
	};
}
