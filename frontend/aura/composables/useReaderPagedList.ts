/**
 * Route-driven paged list for auth-scoped reader pages.
 *
 * Owns the shared contract of follows / liked / highlights: deep-linkable
 * `?page=`, stale-response sequencing, out-of-range page clamping without
 * flashing a false empty state, and the guest/stale-session redirects. Each
 * page supplies only its fetch call and optional page-specific hooks.
 */
import { ref, watch } from "vue";
import type { Ref } from "vue";
import type { PaginationInfo } from "~~/api/contracts/shared";
import { scrollToPageTop } from "./scrollToTop";
import { usePageClamp, usePaginationMeta, useRoutePage } from "./useRoutePagination";
import { useReaderAuthPage } from "./useReaderAuthPage";

export interface ReaderPagedResponse<TItem> {
	items?: TItem[] | null;
	pagination?: PaginationInfo | null;
}

export interface ReaderPagedListOptions<TItem> {
	/** Return path carried by the `/login?redirect=` target. */
	path: string;
	fetchPage: (page: number) => Promise<ReaderPagedResponse<TItem> | null | undefined>;
	/** Runs once on mount before the first fetch (e.g. a local-to-cloud merge). */
	beforeFirstLoad?: () => Promise<void> | void;
	/** Clear page-owned transient errors whenever a page load begins. */
	onLoadStart?: () => void;
	/** Extra query params to preserve across pagination and page clamping. */
	queryParams?: () => Record<string, string | undefined>;
	/** Runs after the latest page response is applied (e.g. mark a feed seen). */
	onLoaded?: (response: ReaderPagedResponse<TItem> | null | undefined, page: number) => void;
}

export function useReaderPagedList<TItem>(options: ReaderPagedListOptions<TItem>) {
	const page = useRoutePage();
	const items = ref<TItem[]>([]) as Ref<TItem[]>;
	const pending = ref(true);
	const loadFailed = ref(false);
	const pagination = ref<PaginationInfo | null>(null);
	let loadSeq = 0;

	const { paginationTokens, pageAnnouncement } = usePaginationMeta(() => pagination.value, page);
	usePageClamp(
		() => pagination.value,
		page,
		(last) => ({ ...options.queryParams?.(), page: String(last) }),
	);

	const auth = useReaderAuthPage(options.path, {
		onReady: () => {
			if (!options.beforeFirstLoad) {
				void load();
				return;
			}
			return Promise.resolve(options.beforeFirstLoad()).then(() => {
				void load();
			});
		},
		onSignedOut: () => {
			items.value = [];
			pagination.value = null;
			pending.value = false;
			loadFailed.value = false;
		},
	});

	async function load() {
		if (!auth.isAuthenticated.value) return;
		options.onLoadStart?.();
		const seq = ++loadSeq;
		pending.value = true;
		loadFailed.value = false;
		try {
			const res = await options.fetchPage(page.value);
			if (seq !== loadSeq) return;
			items.value = res?.items ?? [];
			pagination.value = res?.pagination ?? null;
			// Keep the skeleton up while an out-of-range deep link is about to be
			// clamped; the clamp refetch re-enters load() and settles normally.
			const p = res?.pagination;
			const requested = page.value;
			if (!p || Number.isNaN(requested) || requested < 2) {
				pending.value = false;
			} else {
				const last = p.total_pages ?? 1;
				pending.value = requested > last && last >= 1;
			}
			try {
				options.onLoaded?.(res, requested);
			} catch {
				// A page-owned post-load hook is best-effort; never break the list.
			}
		} catch (cause) {
			if (auth.handleStaleSession(cause)) return;
			if (seq !== loadSeq) return;
			items.value = [];
			pagination.value = null;
			loadFailed.value = true;
			pending.value = false;
		}
	}

	watch(page, () => {
		if (auth.isAuthenticated.value) void load();
	});

	function goToPage(pg: number | string) {
		void navigateTo({
			query: {
				...options.queryParams?.(),
				page: pg === 1 ? undefined : String(pg),
			},
		});
		scrollToPageTop();
	}

	function retry() {
		void load();
	}

	return {
		page,
		items,
		pending,
		loadFailed,
		pagination,
		paginationTokens,
		pageAnnouncement,
		load,
		retry,
		goToPage,
		loginTarget: auth.loginTarget,
		isAuthenticated: auth.isAuthenticated,
		handleStaleSession: auth.handleStaleSession,
	};
}
