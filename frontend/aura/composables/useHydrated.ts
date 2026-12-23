/** Client hydration gates: keep storage-backed state at its SSR default until
 *  Vue has finished hydrating, then apply persisted values without a mismatch. */
import { getCurrentInstance, onMounted, ref, type Ref } from "vue";

/** Nuxt sets `dataset.hydrated` in app.vue's onMounted; before that the client
 *  is still hydrating the server HTML. In vitest there is no useNuxtApp, so
 *  callers take the synchronous path and existing tests stay deterministic. */
function isNuxtHydrationPhase(): boolean {
	return (
		typeof useNuxtApp === "function" &&
		typeof document !== "undefined" &&
		document.documentElement?.dataset?.hydrated !== "1"
	);
}

/** Run `callback` immediately (server/tests/post-hydration) or after the
 *  current component mounts (initial client hydration). */
export function whenClientReady(callback: () => void): void {
	if (!isNuxtHydrationPhase()) {
		callback();
		return;
	}
	if (getCurrentInstance()) {
		onMounted(callback);
		return;
	}
	if (typeof window !== "undefined") {
		window.setTimeout(callback, 0);
		return;
	}
	callback();
}

/** Reactive "has this component mounted on the client?" flag for gates that
 *  must render identical guest/default markup on the server and first client
 *  render. */
export function useHydrated(): Ref<boolean> {
	const hydrated = ref(false);
	if (getCurrentInstance()) {
		onMounted(() => {
			hydrated.value = true;
		});
	} else if (typeof window !== "undefined") {
		hydrated.value = true;
	}
	return hydrated;
}
