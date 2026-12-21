import { computed, onMounted, ref } from "vue";

export type ConfirmTokenState = "pending" | "done" | "invalid" | "unsubscribed" | "error";

export interface ConfirmTokenApi {
	confirm: (token: string) => Promise<{ digest_weekly: boolean }>;
	setDigest: (token: string, enabled: boolean) => Promise<unknown>;
}

/**
 * One-shot emailed double-opt-in confirmation state machine.
 *
 * Fires the confirm on mount with the `?token=` link credential, seeds the
 * weekly-digest checkbox from the server answer, and lets the holder flip the
 * cadence with the same token. A 400 means the address was deliberately
 * unsubscribed (replayed link → re-subscribe state); 404 means unknown/spent;
 * anything else stays a network error so a live token is never called spent.
 */
export function useConfirmTokenAction(api: ConfirmTokenApi) {
	const route = useRoute();
	const token = computed(() => {
		const value = route.query.token;
		return typeof value === "string" && value ? value : "";
	});
	const state = ref<ConfirmTokenState>("pending");
	const digestOn = ref(false);
	const digestToggling = ref(false);
	const digestToggleError = ref(false);
	// Re-key the checkbox after each toggle so an error snaps the DOM back to
	// the server-known :checked value instead of staying where the user clicked.
	const digestRenderKey = ref(0);
	let fired = false;

	async function setDigest(enabled: boolean) {
		if (!token.value || digestToggling.value) return;
		digestToggling.value = true;
		digestToggleError.value = false;
		try {
			await api.setDigest(token.value, enabled);
			digestOn.value = enabled;
		} catch {
			digestToggleError.value = true;
		} finally {
			digestToggling.value = false;
			digestRenderKey.value += 1;
		}
	}

	async function run() {
		if (fired) return;
		if (!token.value) {
			state.value = "invalid";
			return;
		}
		fired = true;
		try {
			const { digest_weekly } = await api.confirm(token.value);
			digestOn.value = digest_weekly;
			state.value = "done";
		} catch (cause) {
			const status =
				(cause as { response?: { status?: number } } | undefined)?.response?.status ??
				(cause as { status?: number } | undefined)?.status;
			if (status === 400) state.value = "unsubscribed";
			else state.value = status === 404 ? "invalid" : "error";
		}
	}

	onMounted(() => void run());
	return { token, state, digestOn, digestToggling, digestToggleError, digestRenderKey, setDigest };
}
