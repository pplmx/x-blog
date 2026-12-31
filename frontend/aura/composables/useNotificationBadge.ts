/** Shared unread-notification badge singleton (reader-only); refreshes after read actions and light polling. */

import { ref } from "vue";
import { getReaderNotifications } from "~~/api/reader/notifications";
import { useReaderAuth } from "./useReaderAuth";

/** Poll cadence while the tab is visible and signed in. */
const POLL_INTERVAL_MS = 60_000;

const unreadCount = ref(0);
let pollTimer: ReturnType<typeof setInterval> | null = null;
// Monotonic guard so a stale in-flight refresh response can't clobber a newer
// one (survey finding): a 60s poll already in flight when the reader marks all
// read can resolve AFTER markAllRead commits and write the old pre-read count
// back until the next tick. The LAST refresh to START wins; stragglers discard
// their out-of-date snapshot.
let refreshEpoch = 0;

/** Synchronously clear the shared badge and invalidate any in-flight refresh. */
export function resetNotificationBadge(): void {
	refreshEpoch += 1;
	unreadCount.value = 0;
}

export function useNotificationBadge() {
	const { isAuthenticated } = useReaderAuth();

	/** Re-fetch the unread total from the server; resets to 0 when signed out. */
	async function refresh(): Promise<void> {
		if (!isAuthenticated.value) {
			resetNotificationBadge();
			return;
		}
		const seq = ++refreshEpoch;
		try {
			const data = await getReaderNotifications(1, 1);
			if (seq !== refreshEpoch) return; // a newer refresh superseded this one
			// Re-check auth after the await: a fetch started while signed in can
			// resolve after logout(), and writing a signed-in count then would
			// leave a stale nonzero badge visible for the next login.
			if (!isAuthenticated.value) {
				unreadCount.value = 0;
				return;
			}
			unreadCount.value = data.unread;
		} catch {
			// Best-effort badge — a transient failure must not break the nav.
			// Keep the previous count rather than flashing it to 0.
		}
	}

	/** Start the light poll (no-op when already running or signed out). */
	function startPolling(): void {
		if (pollTimer || !isAuthenticated.value) return;
		void refresh();
		pollTimer = setInterval(() => {
			// Skip while the tab is hidden: no point burning a request the
			// reader isn't looking at; the next visible tick picks it up.
			if (typeof document === "undefined" || document.hidden) return;
			void refresh();
		}, POLL_INTERVAL_MS);
	}

	/** Stop the poll (layout unmount / sign-out). */
	function stopPolling(): void {
		if (pollTimer) {
			clearInterval(pollTimer);
			pollTimer = null;
		}
	}

	return { unreadCount, refresh, startPolling, stopPolling };
}
