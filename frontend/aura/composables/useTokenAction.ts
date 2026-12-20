import { computed, onMounted, ref } from "vue";

import { apiErrorStatus } from "~~/api/errors";

export type TokenActionState = "pending" | "done" | "invalid" | "error";

/**
 * Run a one-shot emailed-token action (unsubscribe/confirm link) on mount.
 *
 * A 404 is an unknown or spent token (`invalid`); anything else (network/5xx)
 * stays `error` so the holder is not told a live link is spent. The action
 * fires at most once even if the page remounts/route changes quickly.
 */
export function useTokenAction(action: (token: string) => Promise<unknown>) {
	const route = useRoute();
	const token = computed(() => {
		const value = route.query.token;
		return typeof value === "string" && value ? value : "";
	});
	const state = ref<TokenActionState>("pending");
	let fired = false;

	async function run(): Promise<void> {
		if (fired) return;
		if (!token.value) {
			state.value = "invalid";
			return;
		}
		fired = true;
		try {
			await action(token.value);
			state.value = "done";
		} catch (cause) {
			state.value = apiErrorStatus(cause) === 404 ? "invalid" : "error";
		}
	}

	onMounted(() => void run());
	return { token, state };
}
