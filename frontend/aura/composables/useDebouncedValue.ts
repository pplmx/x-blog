import { getCurrentInstance, onUnmounted, type Ref } from "vue";

interface UseDebouncedValueOptions {
	delay?: number;
}

interface UseDebouncedValueHandle {
	/** Restart the debounce window (call on every source change). */
	schedule: () => void;
	/** Drop any pending commit (e.g. filter reset or teardown). */
	cancel: () => void;
}

/**
 * Commit a ref value after the source stops changing for `delay` ms.
 *
 * Admin list pages share one debounce contract: the input ref stays
 * responsive, while the derived query ref only updates after the pause. The
 * composable owns the timer and clears it on unmount so SPA navigation cannot
 * fire a stale refetch.
 */
export function useDebouncedValue<T>(
	source: Ref<T>,
	commit: (value: T) => void,
	options: UseDebouncedValueOptions = {},
): UseDebouncedValueHandle {
	const delay = options.delay ?? 300;
	let timer: ReturnType<typeof setTimeout> | undefined;

	function cancel(): void {
		if (timer !== undefined) {
			clearTimeout(timer);
			timer = undefined;
		}
	}

	function schedule(): void {
		cancel();
		timer = setTimeout(() => {
			timer = undefined;
			commit(source.value);
		}, delay);
	}

	if (getCurrentInstance()) {
		onUnmounted(cancel);
	}

	return { schedule, cancel };
}
