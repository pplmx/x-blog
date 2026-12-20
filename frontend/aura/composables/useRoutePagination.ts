import { computed, toValue, watch } from "vue";
import type { ComputedRef, MaybeRefOrGetter } from "vue";

import { paginationPages } from "./usePagination";
import { useLang } from "./useLang";

export interface PagePaginationLike {
	page?: number | null;
	total_pages?: number | null;
}

/** Sanitize a `?page=` query value: invalid, zero, or negative resolves to 1. */
export function parsePageQuery(raw: unknown): number {
	const value = Array.isArray(raw) ? raw[0] : raw;
	if (value === null || value === undefined || value === "") return 1;
	const parsed = Number.parseInt(String(value), 10);
	return Number.isNaN(parsed) || parsed < 1 ? 1 : parsed;
}

/** Route-driven current page (deep-linkable `?page=`, sanitized). */
export function useRoutePage(): ComputedRef<number> {
	const route = useRoute();
	return computed(() => parsePageQuery(route.query.page));
}

/**
 * Windowed pagination tokens + screen-reader page announcement for an API
 * pagination envelope, falling back to the requested route page before the
 * first response lands.
 */
export function usePaginationMeta<TPagination extends PagePaginationLike>(
	pagination: () => TPagination | null | undefined,
	page: MaybeRefOrGetter<number>,
) {
	const { t } = useLang();
	const paginationTokens = computed(() =>
		paginationPages(pagination()?.total_pages ?? 0, pagination()?.page ?? toValue(page)),
	);
	const pageAnnouncement = computed(() =>
		t("common.state.pageAnnounce", { page: pagination()?.page ?? toValue(page) }),
	);
	return { paginationTokens, pageAnnouncement };
}

export interface PageClampOptions {
	/** Skip clamping unless this returns true (e.g. a scope id is selected). */
	enabled?: () => boolean;
	/** Also rewrite the URL when the result set is empty (total_pages 0). */
	clampEmpty?: boolean;
	/** Pass replace inside the route object (legacy call sites) instead of as the second argument. */
	replaceInQuery?: boolean;
}

/**
 * Replace a stale/out-of-range `?page=` deep link with the last real page (or
 * drop the param when `clampEmpty` handles an empty set). Uses `replace` so
 * Back never returns to the clamped URL.
 */
export function usePageClamp<TPagination extends PagePaginationLike>(
	pagination: () => TPagination | null | undefined,
	page: MaybeRefOrGetter<number>,
	buildQuery: (lastPage: number) => Record<string, string | undefined>,
	options: PageClampOptions = {},
) {
	watch(pagination, (p) => {
		if (!p || (options.enabled && !options.enabled())) return;
		const requested = toValue(page);
		if (requested < 2) return;
		const last = p.total_pages ?? 1;
		if (requested > last && (last >= 1 || options.clampEmpty)) {
			const query = buildQuery(last);
			if (options.replaceInQuery) {
				void navigateTo({ query, replace: true });
			} else {
				void navigateTo({ query }, { replace: true });
			}
		}
	});
}
