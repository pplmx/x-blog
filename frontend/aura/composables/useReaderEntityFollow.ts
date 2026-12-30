import { computed, ref, toValue } from "vue";
import type { MaybeRefOrGetter } from "vue";

import { useFollowSessionGuard } from "./useFollowSessionGuard";
import { useReaderAuth } from "./useReaderAuth";
import { useTransientError } from "./useTransientError";

interface FollowEntryLike {
	notify?: boolean;
}

interface FollowStateLike {
	notify?: boolean;
}

export interface ReaderFollowApi<Entry extends FollowEntryLike> {
	getFollows?: () => Promise<{ items: Entry[] }>;
	follow: (id: number) => Promise<FollowStateLike>;
	unfollow: (id: number) => Promise<unknown>;
	setNotify?: (id: number, notify: boolean) => Promise<FollowStateLike>;
	entryId?: (entry: Entry) => number;
}

export interface ReaderFollowOptions {
	/** Override the signed-in gate (buttons use the reactive auth singleton). */
	signedIn?: MaybeRefOrGetter<boolean>;
	/** Seed following state when a profile payload already carries it. */
	initialFollowing?: MaybeRefOrGetter<boolean>;
	/** Runs after a follow/unfollow round-trip commits the new local state. */
	onFollowingChange?: (following: boolean) => void;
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
	// Default to the reactive auth singleton: reading localStorage inside a
	// computed has no reactive dependency, so it froze at its SSR value and
	// never updated on sign-in/sign-out. Explicit overrides (already reactive
	// refs from useReaderAuth in other callers) stay supported.
	const fallbackAuth = options.signedIn === undefined ? useReaderAuth() : null;
	const signedIn = computed(() =>
		options.signedIn !== undefined
			? toValue(options.signedIn)
			: Boolean(fallbackAuth?.isAuthenticated.value),
	);
	const following = ref(false);
	const notify = ref(true);
	const busy = ref(false);
	const { error: followError, trigger: noteFollowError } = useTransientError();
	const { sessionExpired, guardFollowFailure } = useFollowSessionGuard();

	let followSeq = 0;

	function reset(): void {
		followSeq += 1;
		following.value =
			options.initialFollowing !== undefined ? Boolean(toValue(options.initialFollowing)) : false;
		notify.value = true;
		busy.value = false;
	}

	async function load(): Promise<void> {
		const currentId = toValue(id);
		if (!signedIn.value || !currentId || !api.getFollows || !api.entryId) return;
		const entryId = api.entryId;
		const seq = ++followSeq;
		try {
			const res = await api.getFollows();
			if (seq !== followSeq) return;
			const entry = res.items.find((item) => entryId(item) === currentId) ?? null;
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
		const seq = ++followSeq;
		try {
			if (following.value) {
				await api.unfollow(targetId);
				if (seq !== followSeq || toValue(id) !== targetId) return;
				following.value = false;
				options.onFollowingChange?.(false);
			} else {
				const res = await api.follow(targetId);
				if (seq !== followSeq || toValue(id) !== targetId) return;
				following.value = true;
				notify.value = res?.notify ?? true;
				options.onFollowingChange?.(true);
			}
		} catch (cause) {
			if (seq !== followSeq || toValue(id) !== targetId) return;
			if (guardFollowFailure(cause)) return;
			noteFollowError();
		} finally {
			if (seq === followSeq) busy.value = false;
		}
	}

	async function toggleNotify(): Promise<void> {
		const targetId = toValue(id);
		if (busy.value || !targetId || !following.value || !api.setNotify) return;
		busy.value = true;
		const seq = ++followSeq;
		const next = !notify.value;
		try {
			const res = await api.setNotify(targetId, next);
			if (seq !== followSeq || toValue(id) !== targetId) return;
			notify.value = res?.notify ?? next;
		} catch (cause) {
			if (seq !== followSeq || toValue(id) !== targetId) return;
			if (guardFollowFailure(cause)) return;
			noteFollowError();
		} finally {
			if (seq === followSeq) busy.value = false;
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
