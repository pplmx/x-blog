import { ref, toValue, type MaybeRefOrGetter, type Ref } from "vue";

export interface AccountFollowSectionOptions<T extends object> {
	isAuthenticated: MaybeRefOrGetter<boolean>;
	load: () => Promise<{ items?: T[] }>;
	itemKey: (item: T) => number;
	handleFailure: (err: unknown, markFailed: () => void) => void;
	remove: (id: number) => Promise<unknown>;
	confirmRemove?: () => string;
	setNotify?: (id: number, notify: boolean) => Promise<{ notify?: boolean } | undefined>;
	/** Runs after a successful remove/notify mutation (e.g. shared-store invalidation). */
	onChanged?: () => void;
}

/**
 * Shared list/action state for the account page's followed series, categories,
 * tags, authors, readers and blocked-reader lists. Each section owns its
 * loading/error flags and per-row single-flight markers, while the session
 * failure hook (logout on stale token) stays injected from the page.
 */
export function useAccountFollowSection<T extends object>(options: AccountFollowSectionOptions<T>) {
	const items = ref<T[]>([]) as Ref<T[]>;
	const loaded = ref(false);
	const loadFailed = ref(false);
	const actionError = ref(false);
	const removeIds = ref(new Set<number>());
	const notifyId = ref<number | null>(null);

	async function loadItems(): Promise<void> {
		if (!toValue(options.isAuthenticated)) return;
		loadFailed.value = false;
		try {
			items.value = (await options.load()).items ?? [];
		} catch (err) {
			items.value = [];
			options.handleFailure(err, () => {
				loadFailed.value = true;
			});
		}
		loaded.value = true;
	}

	async function removeItem(item: T): Promise<void> {
		const key = options.itemKey(item);
		if (removeIds.value.has(key)) return;
		if (options.confirmRemove && !confirm(options.confirmRemove())) return;
		removeIds.value.add(key);
		actionError.value = false;
		try {
			await options.remove(key);
			await loadItems();
			options.onChanged?.();
		} catch (err) {
			options.handleFailure(err, () => {
				actionError.value = true;
			});
		} finally {
			removeIds.value.delete(key);
		}
	}

	async function toggleNotify(item: T): Promise<void> {
		if (!options.setNotify || notifyId.value !== null) return;
		const key = options.itemKey(item);
		notifyId.value = key;
		actionError.value = false;
		const target = item as { notify?: boolean };
		const next = !target.notify;
		try {
			const res = await options.setNotify(key, next);
			target.notify = res?.notify ?? next;
			options.onChanged?.();
		} catch (err) {
			options.handleFailure(err, () => {
				actionError.value = true;
			});
		} finally {
			notifyId.value = null;
		}
	}

	return {
		items,
		loaded,
		loadFailed,
		actionError,
		removeIds,
		notifyId,
		load: loadItems,
		remove: removeItem,
		toggleNotify,
	};
}
