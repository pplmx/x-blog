/** Shared admin posts-list search/filter/page state preserved across editor navigation. */
import { ref } from "vue";

const searchQuery = ref("");
const searchInput = ref("");
const statusFilter = ref("");
const currentPage = ref(0);

/** Restore the default unfiltered state (used by tests between mounts). */
export function resetAdminPostListState(): void {
	searchQuery.value = "";
	searchInput.value = "";
	statusFilter.value = "";
	currentPage.value = 0;
}

export function useAdminPostListState() {
	return { searchQuery, searchInput, statusFilter, currentPage };
}
