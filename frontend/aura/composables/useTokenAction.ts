import { computed, onMounted, ref } from "vue";

import { apiErrorStatus } from "~~/api/errors";

export type TokenActionState = "pending" | "done" | "invalid" | "error";

export interface TokenActionOptions<TState extends string> {
	/** Map a failed action to a page-specific state (default: 404 → invalid, else error). */
	mapError?: (status: number | undefined, cause: unknown) => TState;
	/** Runs after the action succeeds and `done` is committed; its result is awaited but cannot undo it. */
	onSuccess?: () => unknown;
}

/**
 * Run a one-shot emailed-token action (unsubscribe/confirm/reset link) on mount.
 *
 * A 404 is an unknown or spent token (`invalid`) by default; anything else
 * (network/5xx) stays `error` so the holder is not told a live link is spent.
 * Callers can map business-level statuses (400/409) to dedicated states. The
 * action fires at most once even if the page remounts/route changes quickly.
 */
export function useTokenAction<TState extends string = TokenActionState>(
	action: (token: string) => Promise<unknown>,
	options: TokenActionOptions<TState> = {},
) {
	const route = useRoute();
	const token = computed(() => {
		const value = route.query.token;
		return typeof value === "string" && value ? value : "";
	});
	const state = ref<TState>("pending" as TState);
	let fired = false;

	async function run(): Promise<void> {
		if (fired) return;
		if (!token.value) {
			state.value = "invalid" as TState;
			return;
		}
		fired = true;
		try {
			await action(token.value);
		} catch (cause) {
			const status = apiErrorStatus(cause);
			state.value = options.mapError
				? options.mapError(status, cause)
				: ((status === 404 ? "invalid" : "error") as TState);
			return;
		}
		state.value = "done" as TState;
		try {
			await options.onSuccess?.();
		} catch {
			// The token is already spent and success is committed; a post-success
			// navigation failure must not flip the page into an error state.
		}
	}

	onMounted(() => void run());
	return { token, state };
}
