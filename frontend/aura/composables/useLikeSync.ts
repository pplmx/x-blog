/**
 * Mirror localStorage liked-post markers to the reader cloud-likes API.
 * Per-post writes are serialized so the last local intent wins; merge pushes
 * local markers then unions the server set on login/page mount.
 */

import { ref } from "vue";

import { readStoredValue } from "~~/utils/safeStorage";
import { useLikes } from "./useLikes";

const READER_TOKEN_KEY = "reader_token";

function readerToken(): string | null {
	return readStoredValue(READER_TOKEN_KEY) || null;
}

function hasReaderToken(): boolean {
	return readerToken() !== null;
}

function isCurrentSession(token: string): boolean {
	return readerToken() === token;
}

/** True when a merge/mirror rejection means the stored session is unusable. */
function isAuthFailure(err: unknown): boolean {
	const status =
		(err as { response?: { status?: number } })?.response?.status ??
		(err as { status?: number })?.status;
	return status === 401 || status === 403;
}

/**
 * Module-scoped like the bookmark one: every useLikeSync() instance shares ONE
 * auth-warning flag so a mirror failure on the post page still lights the
 * banner on /liked. Tests reset it in beforeEach.
 */
export const likeSyncIssue = ref<"auth" | null>(null);

export function clearLikeSyncIssue(): void {
	likeSyncIssue.value = null;
}

// Per-post cloud-write serialization (same deep-dive finding as bookmarks): a
// rapid like→unlike on the SAME post issues a POST and a DELETE as independent
// in-flight requests. HTTP gives no ordering guarantee, so the DELETE can land
// before the POST — the server keeps the like row and the next /liked pull
// silently resurrects it, undoing the reader's removal with no recovery path.
// Chain per-post id so the LAST local intent is always the LAST request to
// reach the server.
const postWriteChains = new Map<number, Promise<void>>();

/** Run a cloud write for `postId` AFTER any earlier in-flight write for the
 *  same post settles, preserving add/remove intent order (see above).
 *
 *  Returns the write's own promise (a failure still flows to the caller's
 *  noteFailure/auth surface), while the stored chain tail is the caught
 *  variant — a failed write never wedges the next queued write for that
 *  post. */
function chainPostWrite(postId: number, fn: () => Promise<void>): Promise<void> {
	const prev = postWriteChains.get(postId) ?? Promise.resolve();
	const run = prev.then(fn);
	postWriteChains.set(
		postId,
		run.catch(() => {}),
	);
	return run;
}

export function useLikeSync() {
	const store = useLikes();
	const { isLiked, recordLike, undoLike, persist } = store;

	// True while a cloud reconciliation runs; the /liked page uses this to gate
	// its empty state (a fresh device's local set is empty until the cloud pull
	// lands — false "no likes yet" during that window). Starts true when a
	// token is present (same reasoning as bookmarks' syncing).
	const syncing = ref(hasReaderToken());

	function noteFailure(err: unknown): void {
		if (isAuthFailure(err)) likeSyncIssue.value = "auth";
	}

	/** Mirror a single like to the cloud (chained per post). Offline-safe:
	 *  errors swallowed; the next merge re-conciliates. */
	async function mirrorAdd(postId: number): Promise<void> {
		const token = readerToken();
		if (!token) return;
		try {
			await chainPostWrite(postId, async () => {
				if (!isCurrentSession(token)) return;
				const { likeReaderPost } = await import("~~/api/reader/likes");
				await likeReaderPost(postId); // idempotent — never double-counts
				if (isCurrentSession(token)) clearLikeSyncIssue();
			});
		} catch (err) {
			if (isCurrentSession(token)) noteFailure(err);
		}
	}

	/** Mirror a single unlike to the cloud (chained per post). Offline-safe:
	 *  a failed mirror is NOT a hard failure (the next merge re-conciliates),
	 *  but unlike() needs to know whether the removal actually landed — the
	 *  /liked page is the SERVER's liked set, so an unpersisted removal must
	 *  not drop the card (usability deep-dive). Returns false when the mirror
	 *  failed or the reader is signed out (nothing to mirror; a guest's removal
	 *  is trivially "the cloud state").
	 *
	 *  Returns true when the cloud DELETE landed (or there is no cloud row). */
	async function mirrorRemove(postId: number): Promise<boolean> {
		const token = readerToken();
		if (!token) return true;
		try {
			await chainPostWrite(postId, async () => {
				if (!isCurrentSession(token)) return;
				const { unlikeReaderPost } = await import("~~/api/reader/likes");
				await unlikeReaderPost(postId);
				if (isCurrentSession(token)) clearLikeSyncIssue();
			});
			return true;
		} catch (err) {
			// If the session changed while the DELETE was queued/in flight, do
			// not roll the local marker back or surface an error to the new account.
			if (!isCurrentSession(token)) return true;
			noteFailure(err);
			return false;
		}
	}

	/** Reconcile local + cloud: push local up, then adopt the server union. */
	async function mergeLocalToCloud(): Promise<void> {
		const token = readerToken();
		if (!token) return;
		syncing.value = true;
		try {
			const { getReaderLikes, likeReaderPost } = await import("~~/api/reader/likes");
			// Snapshot the markers we start with: the push+walk is several
			// network round-trips, and a like the reader UNDOES meanwhile (post
			// page or this page) is live intent that the push must not re-create
			// and the pull must not resurrect.
			const startedWith = new Set(store.liked.value);
			const snapshot = [...store.liked.value];
			for (const id of snapshot) {
				if (!isCurrentSession(token)) return;
				// Re-check current membership per push (the iterator holds the
				// array captured when the loop STARTED): an unlike landed mid-push
				// wipes the id from the live set — pushing it again would re-create
				// the cloud row the DELETE just removed (bookmark push guard).
				if (!store.liked.value.has(id)) continue;
				await chainPostWrite(id, async () => {
					if (!isCurrentSession(token)) return;
					await likeReaderPost(id);
				});
			}
			if (!isCurrentSession(token)) return;
			// Pull the full set (bounded paging) and merge.
			let page = 1;
			let all: number[] = [];
			for (;;) {
				const res = await getReaderLikes(page, 100);
				if (!isCurrentSession(token)) return;
				if (!res) break;
				all = all.concat(res.items.map((p) => p.id));
				const tp = res.pagination?.total_pages ?? 1;
				if (page >= tp) break;
				page += 1;
			}
			// Reconcile the pull against live local intent from DURING the merge:
			// ids the reader unliked mid-merge MUST NOT come back (the server row
			// may not be deleted yet, so the pull snapshot can still carry them —
			// resurrecting would flip the heart back on). Whatever is still liked
			// locally (including mid-merge adds, ordered last by the chain) wins.
			const current = new Set(store.liked.value);
			const removedDuringMerge = new Set([...startedWith].filter((id) => !current.has(id)));
			const merged = new Set(current);
			for (const id of all) {
				if (!removedDuringMerge.has(id)) merged.add(id);
			}
			if (merged.size !== store.liked.value.size) {
				store.liked.value = new Set(merged);
				persist();
			}
			if (isCurrentSession(token)) clearLikeSyncIssue();
		} catch (err) {
			// Cloud unreachable — keep the local markers. A dead session must
			// NOT wipe the local set; warn instead (same as bookmarks).
			if (isCurrentSession(token)) noteFailure(err);
		} finally {
			syncing.value = false;
		}
	}

	/** Like locally, mirroring to the cloud when signed in. Resolves once the
	 *  mirror lands (or bails for a guest / a swallowed offline-session error),
	 *  so a caller can order its next action — e.g. a count refetch — after the
	 *  mutation instead of racing it. */
	async function like(postId: number): Promise<void> {
		recordLike(postId);
		persist();
		await mirrorAdd(postId);
	}

	/** Unlike locally, mirroring to the cloud when signed in. Resolves once the
	 *  mirror lands (or is skipped for a guest); returns whether the cloud
	 *  removal persisted. On an unpersisted mirror the local marker is rolled
	 *  back to "liked" so it stays consistent with the server truth instead of
	 *  silently diverging — the next merge re-conciliates when connectivity
	 *  returns (usability deep-dive; /liked is a server-truth page). */
	async function unlike(postId: number): Promise<boolean> {
		undoLike(postId);
		persist();
		const persisted = await mirrorRemove(postId);
		if (!persisted) {
			recordLike(postId);
			persist();
		}
		return persisted;
	}

	return {
		isLiked,
		syncing,
		likeSyncIssue,
		clearLikeSyncIssue,
		like,
		unlike,
		mergeLocalToCloud,
	};
}
