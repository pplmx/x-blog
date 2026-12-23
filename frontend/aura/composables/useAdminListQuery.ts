/** Shared state for paginated admin list pages: page ref, paged response
 *  derivations, and retry/clamp helpers around a reactive useFetch-style source. */
import { computed, ref, type Ref } from "vue";

export interface AdminPagedResponse {
	items?: unknown[] | null;
	pagination?: {
		total?: number | null;
		page?: number | null;
		total_pages?: number | null;
	} | null;
}

export type AdminPagedItem<TResponse extends AdminPagedResponse> = TResponse extends {
	items?: (infer TItem)[] | null;
}
	? TItem
	: never;

export interface AdminListSource<TResponse> {
	data: Ref<TResponse | null | undefined>;
	pending: Ref<boolean>;
	error: Ref<unknown>;
	refresh: () => unknown;
}

export interface UseAdminListQueryOptions<TResponse extends AdminPagedResponse> {
	pageSize: number;
	fetch: (context: { page: Ref<number>; pageSize: number }) => AdminListSource<TResponse>;
}

export async function useAdminListQuery<TResponse extends AdminPagedResponse>(
	options: UseAdminListQueryOptions<TResponse>,
) {
	const currentPage = ref(1);
	const source = await options.fetch({ page: currentPage, pageSize: options.pageSize });
	const items = computed<AdminPagedItem<TResponse>[]>(() => {
		const rows = source.data.value?.items;
		return Array.isArray(rows) ? (rows as AdminPagedItem<TResponse>[]) : [];
	});
	const total = computed(() => source.data.value?.pagination?.total ?? 0);
	const totalPages = computed(() => source.data.value?.pagination?.total_pages ?? 0);

	function resetPage(): void {
		currentPage.value = 1;
	}

	function retry(): void {
		void source.refresh();
	}

	/** Clamp back to the last real page after deleting the tail row. */
	function clampAfterDelete(): void {
		if (currentPage.value > totalPages.value && totalPages.value >= 1) {
			currentPage.value = totalPages.value;
		}
	}

	return {
		currentPage,
		data: source.data,
		pending: source.pending,
		error: source.error,
		refresh: source.refresh,
		items,
		total,
		totalPages,
		resetPage,
		retry,
		clampAfterDelete,
	};
}
