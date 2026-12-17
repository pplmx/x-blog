import { ref } from "vue";

import { getBlockedReaders } from "~~/api/reader/blocks";
import { useReaderAuth } from "~~/composables/useReaderAuth";

/**
 * Reader ids blocked by the signed-in viewer. Comment surfaces filter these
 * authors client-side (reader auth is localStorage-only, so SSR cannot know
 * the viewer). Best effort: fetch failure yields an empty set.
 */
export function useBlockedReaderIds() {
	const { isAuthenticated } = useReaderAuth();
	const blockedReaderIds = ref<ReadonlySet<number>>(new Set());
	// Once-per-consumer guard: an empty block list is still a valid result and
	// must not re-arm the fetch (a reader who has blocked nobody is the
	// common case, so the set being empty says nothing about whether we loaded).
	let loaded = false;

	async function loadBlockedReaderIds(): Promise<void> {
		if (!isAuthenticated.value || loaded) return;
		loaded = true;
		try {
			const response = await getBlockedReaders();
			blockedReaderIds.value = new Set(response.items.map((item) => item.reader_id));
		} catch {
			// Best effort: a failed block-list fetch must not break the page.
			// This instance never retries; navigating to a new page creates a
			// fresh consumer (and therefore a fresh load).
		}
	}

	return { blockedReaderIds, loadBlockedReaderIds };
}
