/** Drop a dead reader token after a 401 on public follow controls and expose `sessionExpired`. */
import { ref } from "vue";

import { useReaderAuth } from "./useReaderAuth";

export function useFollowSessionGuard() {
	const { logout, isStaleSession } = useReaderAuth();
	/** True once a follow/notify call proved the stored session is dead. */
	const sessionExpired = ref(false);

	/**
	 * React to a follow-state/toggle rejection. Returns true when the failure
	 * was a dead session (caller should skip its generic "failed" toast —
	 * the sign-in prompt shows instead); false for transient failures
	 * (offline/429/5xx — caller keeps its normal error surface).
	 */
	function guardFollowFailure(cause: unknown): boolean {
		if (isStaleSession(cause)) {
			logout();
			sessionExpired.value = true;
			return true;
		}
		return false;
	}

	return { sessionExpired, guardFollowFailure };
}
