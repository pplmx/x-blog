import { getCurrentScope, onScopeDispose, ref } from "vue";

/**
 * Auto-clearing transient error flag for follow/notify/block controls.
 *
 * `trigger()` shows the error and restarts the timeout; the timer is disposed
 * with the owning component/effect scope so no callback fires after unmount.
 */
export function useTransientError(durationMs = 4000) {
	const error = ref(false);
	let timer: ReturnType<typeof setTimeout> | undefined;

	function stopTimer() {
		if (timer) {
			clearTimeout(timer);
			timer = undefined;
		}
	}

	function clear() {
		stopTimer();
		error.value = false;
	}

	function trigger() {
		stopTimer();
		error.value = true;
		timer = setTimeout(() => {
			error.value = false;
			timer = undefined;
		}, durationMs);
	}

	if (getCurrentScope()) {
		onScopeDispose(stopTimer);
	}

	return { error, trigger, clear };
}
