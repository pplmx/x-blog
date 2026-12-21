import { computed, ref, toValue } from "vue";
import type { MaybeRefOrGetter } from "vue";

import { readStoredValue } from "~~/utils/safeStorage";
import { useFollowSessionGuard } from "./useFollowSessionGuard";
import { useTransientError } from "./useTransientError";

interface FollowEntryLike {
	notify?: boolean;
}

interface FollowStateLike {
	notify?: boolean;
}

export interface ReaderFollowApi<Entry extends FollowEntryLike> {
	getFollows: () => Promise<{ items: Entry[] }>;
	follow: (id: number) => Promise<FollowStateLike>;
	unfollow: (id: number) => Promise<unknown>;
	setNotify?: (id: number, notify: boolean) => Promise<FollowStateLike>;
	entryId: (entry: Entry) => number;
}

export interface ReaderFollowOptions {
	/** Override the signed-in gate (buttons use the reactive auth singleton). */
	signedIn?: MaybeRefOrGetter<boolean>;
}

/**
 * Shared durable reader follow/notify state for categories, tags, series and
 * author buttons: monotonic stale-response guard, single-flight busy flag,
 * dead-session guard (drops token + shows sign-in prompt), transient error
 * feedback, and SPA-navigation-safe reset.
 */
export function useReaderEntityFollow<Entry extends FollowEntryLike>(
	id: MaybeRefOrGetter<number | undefined>,
	api: ReaderFollowApi<Entry>,
	options: ReaderFollowOptions = {},
) {
	const signedIn = computed(() =>
		options.signedIn !== undefined
			? toValue(options.signedIn)
			: Boolean(readStoredValue("reader_token")),
	);
	const following = ref(false);
	const notify = ref(true);
	const busy = ref(false);
	const { error: followError, trigger: noteFollowError } = useTransientError();
	const { sessionExpired, guardFollowFailure } = useFollowSessionGuard();

	let followSeq = 0;

	function reset(): void {
		followSeq += 1;
		following.value = false;
		notify.value = true;
	}

	async function load(): Promise<void> {
		const currentId = toValue(id);
		if (!signedIn.value || !currentId) return;
		const seq = ++followSeq;
		try {
			const res = await api.getFollows();
			if (seq !== followSeq) return;
			const entry = res.items.find((item) => api.entryId(item) === currentId) ?? null;
			following.value = Boolean(entry);
			notify.value = entry?.notify ?? true;
		} catch (cause) {
			if (seq !== followSeq) return;
			following.value = false;
			notify.value = true;
			guardFollowFailure(cause);
		}
	}

	async function toggleFollow(): Promise<void> {
		const targetId = toValue(id);
		if (busy.value || !targetId) return;
		busy.value = true;
		followSeq += 1;
		try {
			if (following.value) {
				await api.unfollow(targetId);
				if (toValue(id) !== targetId) return;
				following.value = false;
			} else {
				const res = await api.follow(targetId);
				if (toValue(id) !== targetId) return;
				following.value = true;
				notify.value = res?.notify ?? true;
			}
		} catch (cause) {
			if (toValue(id) !== targetId) return;
			if (guardFollowFailure(cause)) return;
			noteFollowError();
		} finally {
			busy.value = false;
		}
	}

	async function toggleNotify(): Promise<void> {
		const targetId = toValue(id);
		if (busy.value || !targetId || !following.value || !api.setNotify) return;
		busy.value = true;
		followSeq += 1;
		const next = !notify.value;
		try {
			const res = await api.setNotify(targetId, next);
			if (toValue(id) !== targetId) return;
			notify.value = res?.notify ?? next;
		} catch (cause) {
			if (toValue(id) !== targetId) return;
			if (guardFollowFailure(cause)) return;
			noteFollowError();
		} finally {
			busy.value = false;
		}
	}

	return {
		signedIn,
		following,
		notify,
		busy,
		followError,
		noteFollowError,
		sessionExpired,
		guardFollowFailure,
		load,
		toggleFollow,
		toggleNotify,
		reset,
	};
}
