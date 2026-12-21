/** Shared WebAuthn conditional-mediation (passkey autofill) lifecycle for login forms. */

import { nextTick, onBeforeUnmount, onMounted, ref } from "vue";

import { isConditionalPasskeySupported, passkeysSupported } from "~~/composables/usePasskeys";

export interface ConditionalPasskeyOptions {
	/** Whether the form can currently accept an autofilled credential. */
	enabled: () => boolean;
	/** Attempt login; return false when the credential was rejected without throwing. */
	login: (signal: AbortSignal) => Promise<boolean>;
	/** Complete a successful login (throws are surfaced via onError). */
	onSuccess: () => Promise<void> | void;
	/** Clear/report the localized error when login explicitly returns false. */
	onRejected?: () => void;
	/** Show the localized error after a successful credential fails to finish login. */
	onError: () => void;
	setPending: (pending: boolean) => void;
}

/**
 * Conditional autofill is opportunistic: mount probes support, starts one
 * silent WebAuthn request, and aborts/stales it whenever the form stops being
 * eligible. The explicit passkey buttons keep their own error handling.
 */
export function useConditionalPasskey(options: ConditionalPasskeyOptions) {
	const supported = ref(false);
	const available = ref(false);
	let conditionalSupported = false;
	let abort: AbortController | null = null;
	let run = 0;
	let unmounted = false;

	function stop() {
		run += 1;
		abort?.abort();
		abort = null;
	}

	function ready(): boolean {
		return conditionalSupported && !unmounted && options.enabled();
	}

	async function start() {
		if (!ready()) return;
		abort?.abort();
		const currentRun = ++run;
		const controller = new AbortController();
		abort = controller;
		let accepted = true;
		try {
			accepted = await options.login(controller.signal);
		} catch {
			return;
		} finally {
			if (abort === controller) abort = null;
		}
		if (!accepted) {
			if (currentRun === run && ready()) options.onRejected?.();
			return;
		}
		if (currentRun !== run || !ready()) return;
		options.setPending(true);
		try {
			await options.onSuccess();
		} catch {
			options.onError();
		} finally {
			options.setPending(false);
		}
	}

	onMounted(async () => {
		supported.value = passkeysSupported();
		if (!supported.value) return;
		if (!(await isConditionalPasskeySupported())) return;
		if (unmounted) return;
		conditionalSupported = true;
		available.value = true;
		await nextTick();
		void start();
	});

	onBeforeUnmount(() => {
		unmounted = true;
		stop();
	});

	return { supported, available, start, stop };
}
