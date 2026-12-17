/** App-wide, auto-dismissing 429 notice singleton; flipped by the API transport layer. */
import { ref } from "vue";

/** How long the banner stays visible before auto-dismissing. */
const RATE_LIMIT_VISIBLE_MS = 6000;

const active = ref(false);
let hideTimer: ReturnType<typeof setTimeout> | null = null;

export function useRateLimitNotice() {
	/** Show (or refresh) the notice — restarting the auto-dismiss timer. */
	function show(): void {
		active.value = true;
		if (hideTimer) clearTimeout(hideTimer);
		hideTimer = setTimeout(() => {
			active.value = false;
		}, RATE_LIMIT_VISIBLE_MS);
	}

	/** Hide immediately (explicit dismiss or cleanup). */
	function dismiss(): void {
		active.value = false;
		if (hideTimer) {
			clearTimeout(hideTimer);
			hideTimer = null;
		}
	}

	return { active, show, dismiss };
}
