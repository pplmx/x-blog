<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import type { ContentLanguage, PostList } from "~~/api/contracts/shared";
import { getAuthors } from "~~/api/public/authors";
import { usePostSearch } from "~~/api/public/posts";
import {
	type AllSearchItem,
	type CommentSearchItem,
	type SearchSuggestion,
	getSearchSuggestions,
	useAllSearch,
	useCommentSearch,
} from "~~/api/public/search";
import { getSeries } from "~~/api/public/series";
import { getCategories, getTags } from "~~/api/public/taxonomy";
import { effectivePublishTs, formatPostDate } from "~~/composables/apiDate";
import { scrollToPageTop } from "~~/composables/scrollToTop";
import { useBlockedReaderIds } from "~~/composables/useBlockedReaderIds";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { useLatestRequest } from "~~/composables/useLatestRequest";
import { loadPurify, sanitizeHtml } from "~~/composables/useMarkdown";
import { usePageClamp, usePaginationMeta, useRoutePage } from "~~/composables/useRoutePagination";
import { useRecentSearches } from "~~/composables/useRecentSearches";
import { useSeo } from "~~/composables/useSeo";
import { commentAuthorName } from "~~/utils/commentAuthorName";
import { buildSearchFeedHref } from "~~/utils/searchFeed";
import { onTablistKeydown } from "~~/utils/tablist";
import SearchSavedSearches from "~~/components/SearchSavedSearches.vue";

const { t, locale } = useLang();
// Device-local last searches, shown under the bare landing's prompt. Read on
// mount only (see the composable), so SSR output stays prompt-plus-input.
const { recentSearches, remember: rememberSearch, clear: clearSearchHistory } = useRecentSearches();
// used in template v-html (Biome cannot see template usage)
void sanitizeHtml;

const route = useRoute();
// Reactive sources: SPA navigation that only changes query params (e.g.
// /search?q=a → /search?q=b or page=2) must refetch. The computed URL below
// is passed to useFetch, which re-runs when its URL changes.
const query = computed(() => ((route.query.q as string) || "").trim());
// A single CJK character has no bigram/trigram accelerator and would scan the
// whole corpus (~5s on the 50k benchmark). The backend rejects it too; this
// guard keeps the browser from firing the doomed request and explains why.
function isSingleCjkChar(value: string): boolean {
	const chars = [...value];
	const first = chars[0];
	if (chars.length !== 1 || !first) return false;
	const code = first.codePointAt(0) ?? 0;
	return (
		(code >= 0x3400 && code <= 0x4dbf) ||
		(code >= 0x4e00 && code <= 0x9fff) ||
		(code >= 0xf900 && code <= 0xfaff)
	);
}
const queryTooShort = computed(() => isSingleCjkChar(query.value));
const MAX_QUERY_TERMS = 10;
const queryTooManyTerms = computed(
	() => query.value.split(/\s+/).filter(Boolean).length > MAX_QUERY_TERMS,
);
// Clamp an invalid ?page= to page 1; the search request never carries NaN/0.
const page = useRoutePage();

// Search MODE: ?type=comments searches the DISCUSSION
// (approved comments on public posts) instead of posts — the blog's thread is
// its second content asset and used to be unsearchable. ?type=all searches
// posts + series + published static pages + author archives together (combined
// search). Lives in the URL so a share link deep-links into the right mode;
// anything else is post search (the pre-existing default).
type SearchMode = "posts" | "comments" | "all";
const mode = computed<SearchMode>(() =>
	route.query.type === "comments" ? "comments" : route.query.type === "all" ? "all" : "posts",
);

// Content-language filter: All (absent) / 中文 (zh) / English (en). Lives in the
// shared `?lang=` query so search matches every other list; the legacy
// `?language=` share link is still accepted and normalized on navigation.
const LANGUAGE_OPTIONS: { value: ContentLanguage | undefined; labelKey: string }[] = [
	{ value: undefined, labelKey: "search.language.all" },
	{ value: "zh", labelKey: "search.language.zh" },
	{ value: "en", labelKey: "search.language.en" },
];
function sanitizeLanguage(raw: unknown): ContentLanguage | "" {
	return raw === "zh" || raw === "en" ? raw : "";
}

// Filter state lives in the URL query so a filtered search is shareable and
// survives reload: category/tag by name, series by slug, author by id, sort,
// and an effective publish-time date range (publish_at ?? created_at, matching
// the feed). Each is bound to the route; changing one resets to page 1.
const filterCategory = computed(() => (route.query.category as string) || "");
const filterTag = computed(() => (route.query.tag as string) || "");
const filterSeries = computed(() => (route.query.series as string) || "");
function sanitizeAuthorId(raw: unknown): number | undefined {
	if (typeof raw !== "string" || !/^\d+$/.test(raw)) return undefined;
	const value = Number(raw);
	return Number.isSafeInteger(value) && value > 0 ? value : undefined;
}
const filterAuthorId = computed(() => sanitizeAuthorId(route.query.author_id));
// Sort and date filters arrive from share links, so an unknown sort or a
// malformed date must not reach the API: the backend answers 422 for both,
// which turns the results region into a dead Retry. Fall back to the defaults
// the API already applies and ignore unusable dates instead.
const SEARCH_SORTS = ["relevance", "newest", "oldest", "views"] as const;
type SearchSort = (typeof SEARCH_SORTS)[number];
function sanitizeSort(raw: unknown): SearchSort {
	return typeof raw === "string" && (SEARCH_SORTS as readonly string[]).includes(raw)
		? (raw as SearchSort)
		: "relevance";
}
const DATE_FILTER_RE =
	/^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})?)?$/;
/** Accept only the ISO shapes the backend's datetime.fromisoformat handles. */
function sanitizeDateFilter(raw: unknown): string {
	if (typeof raw !== "string") return "";
	const value = raw.trim();
	const match = DATE_FILTER_RE.exec(value);
	if (!match) return "";
	const [, year, month, day, hour = "0", minute = "0", second = "0"] = match;
	const probe = new Date(
		Date.UTC(
			Number(year),
			Number(month) - 1,
			Number(day),
			Number(hour),
			Number(minute),
			Number(second),
		),
	);
	const sameWallClock =
		probe.getUTCFullYear() === Number(year) &&
		probe.getUTCMonth() === Number(month) - 1 &&
		probe.getUTCDate() === Number(day) &&
		probe.getUTCHours() === Number(hour) &&
		probe.getUTCMinutes() === Number(minute) &&
		probe.getUTCSeconds() === Number(second);
	return sameWallClock ? value : "";
}
const filterSort = computed(() => sanitizeSort(route.query.sort));
const filterDateFrom = computed(() => sanitizeDateFilter(route.query.date_from));
const filterDateTo = computed(() => sanitizeDateFilter(route.query.date_to));

/** Drop malformed share-link filters before a language switch preserves the query. */
function sanitizeSearchQuery(current: Record<string, unknown>): Record<string, string> {
	const out: Record<string, string> = {};
	for (const [key, raw] of Object.entries(current)) {
		if (typeof raw !== "string" || !raw) continue;
		if (key === "language") continue; // legacy key is replaced by canonical `lang`
		if (key === "sort" && sanitizeSort(raw) !== raw) continue;
		if ((key === "date_from" || key === "date_to") && !sanitizeDateFilter(raw)) continue;
		if (key === "lang" && !sanitizeLanguage(raw)) continue;
		if (key === "author_id" && sanitizeAuthorId(raw) === undefined) continue;
		out[key] = raw;
	}
	return out;
}

const { language: filterLanguage, setLanguage } = useContentLanguageFilter({
	legacyQueryKey: "language",
	sanitizeQuery: sanitizeSearchQuery,
});
const languageLabel = computed(() =>
	filterLanguage.value ? t(`search.language.${filterLanguage.value}`) : "",
);

function setFilter(key: string, value: string): void {
	const merged: Record<string, string> = {};
	for (const [k, v] of Object.entries(route.query)) {
		if (typeof v === "string" && v) {
			if (k === "language") continue; // normalized to `lang` below
			if (k === "sort" && sanitizeSort(v) !== v) continue;
			if ((k === "date_from" || k === "date_to") && !sanitizeDateFilter(v)) continue;
			if (k === "lang" && !sanitizeLanguage(v)) continue;
			if (k === "author_id" && sanitizeAuthorId(v) === undefined) continue;
			merged[k] = v;
		}
	}
	const legacyLanguage = sanitizeLanguage(route.query.language);
	if (!merged.lang && legacyLanguage) merged.lang = legacyLanguage;
	if (value) merged[key] = value;
	else delete merged[key];
	merged.page = "1"; // a filter change starts a fresh result set
	navigateTo({ query: merged });
	// A filter change resets to page 1, so carry the reader back to the top of
	// the results — without this, a reader at the bottom of a long page-3 set
	// who changes sort/category sees the URL reset but the viewport stay put,
	// which reads as "nothing happened" (survey finding).
	scrollToPageTop();
}

// The current filter set (everything except q/page), reused when paging so
// page-sized navigation never drops an active category/tag/sort/date filter.
const activeFilters = computed(() => {
	const out: Record<string, string> = {};
	for (const [k, v] of Object.entries(route.query)) {
		if (typeof v !== "string" || !v) continue;
		// q/page are navigation, not filters.
		if (k === "q" || k === "page") continue;
		// Legacy `language=` is folded into canonical `lang` below.
		if (k === "language") continue;
		// The search mode is not a narrowing filter (see the hasActiveFilters
		// comment below): in ?type=comments there are no taxonomy/date/sort
		// dimensions at all, so it must not light up the "clear filters"
		// affordance — and its navigation target is identical to the current
		// URL, making the button a dead no-op.
		if (k === "type") continue;
		// Malformed share-link values are not filters either: they would 422 on
		// the next page turn, and the API already ignores what falls back to its
		// defaults.
		if (k === "sort" && sanitizeSort(v) !== v) continue;
		if ((k === "date_from" || k === "date_to") && !sanitizeDateFilter(v)) continue;
		if (k === "lang" && !sanitizeLanguage(v)) continue;
		if (k === "author_id" && sanitizeAuthorId(v) === undefined) continue;
		// A default `relevance` sort is not a narrowing filter: it is what the
		// API does anyway (searchParams omits it too), so it must not light up
		// the "clear filters" button or survive a clear. (search-filters e2e)
		if (k === "sort" && v === "relevance") continue;
		out[k] = v;
	}
	const legacyLanguage = sanitizeLanguage(route.query.language);
	if (!out.lang && legacyLanguage) out.lang = legacyLanguage;
	return out;
});

// True when any narrowing filter (category/tag/sort/date) is active — gates the
// one-click "clear filters" affordance so a filtered search isn't a trap that
// needs every select manually reset (deep-dive finding). The search MODE
// (?type=comments) is not a narrowing filter, so it never lights this up.
const hasActiveFilters = computed(() => Object.keys(activeFilters.value).length > 0);

// Every navigation that must survive a page turn or a mode switch goes through
// these: pageQuery preserves the active post filters, the search mode, and q.
const modeParam = computed(() =>
	mode.value === "comments" ? { type: "comments" } : mode.value === "all" ? { type: "all" } : {},
);
function pageQuery(extra: Record<string, string | undefined>): Record<string, string | undefined> {
	return { ...activeFilters.value, ...modeParam.value, ...extra };
}

function clearFilters(): void {
	// Drop every narrowing filter but keep the query and search mode.
	// Deliberately NOT pageQuery: that merges activeFilters back in, which
	// would make the "clear" button a no-op for the filters it clears.
	navigateTo({ query: { ...modeParam.value, q: query.value, page: "1" } });
}

function setMode(next: SearchMode): void {
	if (next === mode.value) return;
	if (next === "comments" || next === "all") {
		// The content-language filter applies to every mode, so it survives a
		// mode switch (unlike the posts-only taxonomy/sort/date filters).
		const q: Record<string, string | undefined> = { q: query.value, type: next, page: "1" };
		if (filterLanguage.value) q.lang = filterLanguage.value;
		navigateTo({ query: q });
	} else {
		const q: Record<string, string | undefined> = {
			q: query.value,
			page: "1",
			...activeFilters.value,
		};
		delete q.type;
		navigateTo({ query: q });
	}
	scrollToPageTop();
}

// Search params mirror the previous URL construction: `withQuery` omits empty
// strings and undefined values, so a default `relevance` sort and empty
// category/tag/series/author/date filters leave no trailing query params behind.
// `q` is always sent (it is the search term).
const searchParams = computed(() => ({
	q: query.value,
	category: filterCategory.value,
	tag: filterTag.value,
	series: filterSeries.value,
	author_id: filterAuthorId.value,
	sort: filterSort.value !== "relevance" ? filterSort.value : undefined,
	date_from: filterDateFrom.value,
	date_to: filterDateTo.value,
	language: filterLanguage.value || undefined,
	page: page.value,
	limit: 10,
}));

// With no query there is nothing to search: `enabled: false` makes Nuxt skip
// the request (reactively re-enabling on SPA nav to ?q=...). Without this the
// empty URL fired a guaranteed-422 request per bare /search visit (the backend
// requires q with min_length=1), burning a rate-limit slot on every hit.
// `query` is trimmed at the computed, so a whitespace-only ?q=%20 is the bare
// landing: the backend rejects blank terms with 422, and a space-only share
// link must show the idle prompt rather than an empty result page.
const {
	data: searchResult,
	pending,
	error,
	refresh: refreshSearch,
} = await usePostSearch(searchParams, {
	// Post search only fires in posts mode — the comments mode fetches its own
	// result set and must not burn a rate-limit slot on /api/search too.
	enabled: computed(
		() =>
			mode.value === "posts" &&
			!!query.value.trim() &&
			!queryTooShort.value &&
			!queryTooManyTerms.value,
	),
	// watch:mode — toggling the search mode back to posts must refetch even
	// though the underlying query params (q/page) are unchanged. Nuxt's
	// `enabled` watcher only aborts when it flips to false; flipping it back to
	// true does NOT re-run the fetch, and the URL getter is mode-independent,
	// so without this watch the mode switch leaves the previous result set
	// frozen.
	watch: [mode],
});
function retrySearch() {
	void refreshSearch();
}

// Comment search: the reactive URL pattern is identical
// to usePostSearch — a computed params object refetches on q/page/mode change.
const commentSearchParams = computed(() => ({
	q: query.value,
	language: filterLanguage.value || undefined,
	page: page.value,
	limit: 10,
}));
const {
	data: commentResult,
	pending: commentsPending,
	error: commentsError,
	refresh: refreshComments,
} = await useCommentSearch(commentSearchParams, {
	enabled: computed(
		() => mode.value === "comments" && !!query.value.trim() && !queryTooShort.value,
	),
	// watch:mode — flipping INTO comments mode must fire the comment search
	// (see the post-search watch:mode note above).
	watch: [mode],
});
function retryComments() {
	void refreshComments();
}

// Combined search (?type=all): posts + series + published static pages +
// author archives in one mixed list, each hit carrying a type tag + deep-link
// path. Same reactive URL contract as the other two modes.
const allSearchParams = computed(() => ({
	q: query.value,
	language: filterLanguage.value || undefined,
	page: page.value,
	limit: 10,
}));
const {
	data: allResult,
	pending: allPending,
	error: allError,
	refresh: refreshAll,
} = await useAllSearch(allSearchParams, {
	enabled: computed(
		() =>
			mode.value === "all" &&
			!!query.value.trim() &&
			!queryTooShort.value &&
			!queryTooManyTerms.value,
	),
	watch: [mode],
});
function retryAll() {
	void refreshAll();
}

// The ACTIVE result set is whatever the current mode renders: the post search
// result or the comment search result. Every results-area binding goes through
// these so a mode switch rides one rendering pipeline.
const activeResult = computed(() =>
	mode.value === "comments"
		? commentResult.value
		: mode.value === "all"
			? allResult.value
			: searchResult.value,
);
const activePending = computed(() =>
	mode.value === "comments"
		? commentsPending.value
		: mode.value === "all"
			? allPending.value
			: pending.value,
);
const activeError = computed(() =>
	mode.value === "comments"
		? commentsError.value
		: mode.value === "all"
			? allError.value
			: error.value,
);

// Trigger "did you mean" only after the active mode settles at zero hits.
// Imperative $fetch because useFetch does not refire when enabled flips true.
const SUGGEST_LIMIT = 4;
const shouldSuggest = computed(
	() =>
		!!query.value.trim() &&
		!queryTooShort.value &&
		!queryTooManyTerms.value &&
		// `!error` not `=== null`: Nuxt's useFetch `error` ref is `undefined`
		// until a failure happens (debug: the SSR-rendered empty
		// state had total=0 but error=undefined, so a strict null check made
		// shouldSuggest stay false and the suggestion request never fired).
		!activeError.value &&
		// No data yet → treat as non-zero (a zero-hit page is the ONLY trigger:
		// suggestions share the search rate-limit bucket, so they must never
		// fire for a search that actually returned hits).
		(activeResult.value?.pagination.total ?? 1) === 0,
);
const suggestions = ref<SearchSuggestion[]>([]);
const suggestRequest = useLatestRequest();
watch(
	// Both sources: a zero-hit→zero-hit term change keeps shouldSuggest true
	// (Nuxt useFetch PRESERVES the previous zero-hit payload during the refetch),
	// so a shouldSuggest-only watcher never re-fires and the OLD term's chips
	// stick under the box, wrong for the new term (deep-dive finding). Watching
	// the term too re-requests suggestions on every committed query change while
	// the state stays zero-hit.
	[shouldSuggest, () => query.value, () => filterLanguage.value],
	async ([now]) => {
		const seq = suggestRequest.start();
		if (!now) {
			// Leaving the zero-hit state (new term landed with results, or the
			// reader cleared the query) clears the chips.
			suggestions.value = [];
			return;
		}
		try {
			const resp = await getSearchSuggestions({
				q: query.value,
				limit: SUGGEST_LIMIT,
				language: filterLanguage.value,
			});
			if (!suggestRequest.isCurrent(seq)) return; // a newer watch fired; drop the stale reply
			// `?? []` guards a malformed/empty payload — the render reads
			// `suggestions.length`, so an undefined here would crash it.
			suggestions.value = resp?.suggestions ?? [];
		} catch {
			if (suggestRequest.isCurrent(seq)) suggestions.value = [];
		}
	},
	// immediate is REQUIRED, not an optimization: landing on /search?q=tyop is
	// the primary flow, and there the posts query resolves to zero hits BEFORE
	// the watch exists — shouldSuggest is already true, so a transition-only
	// watch would never fire and the suggestion request would never go out.
	{ immediate: true },
);

// Tap a suggestion to retry the search with the corrected term. Goes through
// pageQuery so any active category/tag/sort/date narrowing and the search mode
// survive — a suggestion is a term fix, not a reset.
function applySuggestion(term: string) {
	navigateTo({ query: pageQuery({ q: term, page: "1" }) });
}

// Typed per-mode result lists so the template loops (posts vs comments) always
// see the item shape their branch renders — the union on activeResult cannot
// be narrowed by `mode` inside v-for.
const activePosts = computed<PostList[]>(() =>
	mode.value === "posts" ? (searchResult.value?.items ?? []) : [],
);
// Blocked-reader suppression: a signed-in viewer's block
// list (receiver-side opt-out) filters blocked authors' hits out of
// comment search results, exactly like the thread and the discussion feed.
const { blockedReaderIds, loadBlockedReaderIds } = useBlockedReaderIds();
onMounted(() => {
	void loadBlockedReaderIds();
});
const activeComments = computed<CommentSearchItem[]>(() => {
	const items = mode.value === "comments" ? (commentResult.value?.items ?? []) : [];
	return items.filter((c) => !c.reader || !blockedReaderIds.value.has(c.reader.id));
});
const activeAll = computed<AllSearchItem[]>(() =>
	mode.value === "all" ? (allResult.value?.items ?? []) : [],
);
// Per-type accent + icon for the combined result cards (type tag the backend
// stamps on every hit), so the mixed list scans by colour and icon.
function typeBadgeClass(type: AllSearchItem["type"]): string {
	const map: Record<AllSearchItem["type"], string> = {
		post: "bg-blue-50 text-blue-600 dark:bg-blue-900/30 dark:text-blue-300",
		series: "bg-violet-50 text-violet-600 dark:bg-violet-900/30 dark:text-violet-300",
		page: "bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300",
		author: "bg-amber-50 text-amber-600 dark:bg-amber-900/30 dark:text-amber-300",
	};
	return map[type];
}
function typeIcon(type: AllSearchItem["type"]): string {
	const map: Record<AllSearchItem["type"], string> = {
		post: "lucide:file-text",
		series: "lucide:layers",
		page: "lucide:file",
		author: "lucide:user",
	};
	return map[type];
}

// Windowed, ellipsis-aware pagination buttons.
const { paginationTokens } = usePaginationMeta(() => activeResult.value?.pagination, page);

// Screen-reader announcement: pagination
// swaps the results in place, which is invisible to assistive tech, and the
// visible "<p>" summary is not live — so the region below announces the
// settled result count the moment a query lands, the empty state, and the
// landed page when navigation changes it (HeaderSearch pattern). Deliberately
// persistent: only a text *change* triggers a polite announcement, so a stable
// result set stays silent while pending swaps announce "Loading".
const pageAnnouncement = computed(() => {
	if (queryTooShort.value) return t("search.tooShort");
	if (queryTooManyTerms.value) return t("search.tooManyTerms");
	const pagination = activeResult.value?.pagination;
	if (activePending.value || activeError.value || !pagination) {
		return t("common.state.loading");
	}
	const count = pagination.total ?? 0;
	const summaryKey =
		mode.value === "comments"
			? "search.results.commentsSummary"
			: mode.value === "all"
				? "search.results.allSummary"
				: "search.results.summary";
	const summary =
		count === 0
			? filterLanguage.value
				? t("search.noResults.languageTitle", { language: languageLabel.value })
				: t("search.noResults.title")
			: t(summaryKey, { query: query.value, count });
	const page =
		(pagination.total_pages ?? 1) > 1
			? ` — ${t("common.state.pageAnnounce", { page: pagination.page ?? 1 })}`
			: "";
	return `${summary}${page}`;
});

// Out-of-range deep link (e.g. /search?q=foo&page=5 on a dataset that now has
// 2 pages): the backend returns an empty list with total_pages < requested, and
// the empty-state block hides the pagination bar — a dead end with no way back
// except hand-editing the URL. When the server reports the last page we're past
// it, jump the URL to that last page so the reader lands on real results.
usePageClamp(
	() => activeResult.value?.pagination,
	page,
	(last) => pageQuery({ q: query.value, page: String(last) }),
	{ replaceInQuery: true },
);

// Upgrade snippet sanitization to DOMPurify as soon as it loads (results that
// arrive later re-render through the stronger sanitizer), and preload the
// category/tag/series/author lists for the filter selects.
const categories = ref<{ id: number; name: string }[]>([]);
const tags = ref<{ id: number; name: string }[]>([]);
const seriesOptions = ref<{ id: number; title: string; slug: string }[]>([]);
const authors = ref<{ id: number; display_name: string }[]>([]);
// A taxonomy fetch failure must not look like "there are no categories/tags":
// the selects would silently shrink to just "All" with no explanation (survey
// finding). Flag it and offer a retry right by the filters.
const taxonomyFailed = ref(false);
async function loadTaxonomy() {
	taxonomyFailed.value = false;
	await Promise.all([
		getCategories()
			.then((v) => {
				categories.value = v ?? [];
			})
			.catch(() => {
				taxonomyFailed.value = true;
			}),
		getTags()
			.then((v) => {
				tags.value = v ?? [];
			})
			.catch(() => {
				taxonomyFailed.value = true;
			}),
		getSeries()
			.then((v) => {
				seriesOptions.value = v ?? [];
			})
			.catch(() => {
				taxonomyFailed.value = true;
			}),
		getAuthors()
			.then((v) => {
				authors.value = v ?? [];
			})
			.catch(() => {
				taxonomyFailed.value = true;
			}),
	]);
}
onMounted(() => {
	void loadPurify();
	void loadTaxonomy();
});

// SEO: set dynamic head metadata based on search query. Passed as a getter so
// SPA navigation between ?q= values updates the <title>/canonical => SeoOptions).
useSeo(() => ({
	title: query.value
		? t("search.seo.titleWithQuery", { query: query.value })
		: t("search.seo.title"),
	description: query.value
		? t("search.seo.descWithQuery", { query: query.value })
		: t("search.seo.description"),
	path: query.value ? `/search?q=${encodeURIComponent(query.value)}` : "/search",
	noindex: true,
	locale: locale.value,
}));

// Search input handler: navigate to /search?q=keyword on Enter.
// IMPORTANT: submitting a NEW query must reset page to 1 — navigateTo with a
// query object merges into the current route, so without this a search fired
// from /search?q=foo&page=3 would land on /search?q=bar&page=3 (an out-of-range
// page of the new results).
const searchInput = ref("");
// Keep the input in sync with the current query so an SPA navigation to
// /search?q=foo (e.g. from the header search link) AND a fresh deep-link
// load both show the term in the box (immediate:true covers the initial
// mount — previously a /search?q=... landing showed a blank results-view
// input despite results being for that query).
watch(
	query,
	(q) => {
		searchInput.value = q;
	},
	{ immediate: true },
);
function handleSearchInput() {
	const q = searchInput.value.trim();
	if (!q) {
		// Empty term in the results view means "clear the search": there was no
		// way back to the bare /search landing from the results view — the
		// native type="search" clear (×) left an empty box under stale results
		// and Empty+Enter was a silent no-op. The empty-query landing's input is
		// unaffected (nothing to clear, query already empty → no-op below).
		handleTermCleared();
		return;
	}
	// Remember every submitted term (even one matching the current query, so a
	// re-run promotes it back to the front of the list).
	rememberSearch(q);
	if (q !== query.value) {
		// New term: merge into the existing filters (category/tag/sort/date)
		// and search mode instead of replacing the whole query — dropping them
		// on every Enter made a refined search silently lose its filters
		// (deep-dive finding). Page resets to 1 for the fresh result set.
		navigateTo({ query: pageQuery({ q, page: "1" }) });
	}
}

/**
 * Jump straight to a remembered term from the bare landing. Promotes it to the
 * front of the list first, so the chip row reflects the new click order.
 */
// Subscription links encode the exact current post-search query and filters,
// so a reader can save the search as an RSS/JSON feed in their feed reader.
const canSubscribeSearch = computed(
	() =>
		mode.value === "posts" &&
		Boolean(query.value) &&
		!queryTooShort.value &&
		!queryTooManyTerms.value,
);

const savedSearchCurrent = computed(() => {
	if (!canSubscribeSearch.value) return null;
	return {
		q: query.value,
		category: filterCategory.value || undefined,
		tag: filterTag.value || undefined,
		series: filterSeries.value || undefined,
		author_id: filterAuthorId.value,
		language: filterLanguage.value || undefined,
		sort: filterSort.value,
		date_from: filterDateFrom.value || undefined,
		date_to: filterDateTo.value || undefined,
	};
});

function searchFeedHref(format: "rss" | "json"): string {
	return buildSearchFeedHref(
		{
			q: query.value,
			category: filterCategory.value,
			tag: filterTag.value,
			series: filterSeries.value,
			author_id: filterAuthorId.value,
			language: filterLanguage.value,
			sort: filterSort.value,
			date_from: filterDateFrom.value,
			date_to: filterDateTo.value,
		},
		format,
	);
}

function searchRecentTerm(term: string) {
	rememberSearch(term);
	navigateTo({ query: { q: term } });
}

/**
 * Return from a live search to the bare /search landing. Only acts when the
 * box is actually empty AND a query is showing (so Enter on the empty-query
 * landing's own box stays a no-op). Tied to the native type="search" clear
 * event (Chromium ×) and to a manually-emptied Enter.
 */
function handleTermCleared() {
	if (searchInput.value.trim() !== "" || !query.value) return;
	navigateTo({ query: {} });
}

// Paging from the bottom of the results list swaps it in place; return the
// reader to the top so the new page is visible above the fold (same behaviour
// the home feed established for its pagination). Keeps every active filter
// and the search mode.
function goToPage(pg: number | string) {
	// paginationTokens are numbers; the URL query is string-typed.
	navigateTo({ query: pageQuery({ q: query.value, page: String(pg) }) });
	scrollToPageTop();
}
</script>

<template>
	<div class="max-w-5xl mx-auto">
		<SearchSavedSearches :can-save="canSubscribeSearch" :current="savedSearchCurrent" />
		<!-- Empty query state -->
		<div v-if="!query" class="flex flex-col items-center justify-center py-20">
			<div
				class="w-20 h-20 rounded-full bg-gradient-to-br from-gray-100 dark:from-gray-800 to-white dark:to-gray-900 flex items-center justify-center mb-6"
			>
				<Icon icon="lucide:search" class="w-10 h-10 text-gray-400" />
			</div>
			<h2 class="text-xl font-semibold text-gray-700 dark:text-gray-300 mb-2">
				{{ t("search.empty.title") }}
			</h2>
			<p class="text-gray-600 dark:text-gray-300 mb-6">
				{{ t("search.empty.hint") }}
			</p>
			<div class="w-full max-w-md">
				<div class="flex gap-2">
					<div class="relative min-w-0 flex-1">
						<input
							v-model="searchInput"
							type="text"
							:placeholder="t('search.placeholder')"
							:aria-label="t('search.placeholder')"
							class="w-full pl-10 pr-4 py-3 border border-gray-200 dark:border-gray-700 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100"
							@keydown.enter="handleSearchInput"
						/>
						<Icon
							icon="lucide:search"
							class="absolute left-3 top-1/2 -translate-y-1/2 w-5 h-5 text-gray-400"
						/>
					</div>
					<button
						type="button"
						class="shrink-0 rounded-xl bg-blue-600 px-4 py-3 text-sm font-medium text-white transition-colors hover:bg-blue-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-2 dark:bg-blue-700 dark:hover:bg-blue-800"
						@click="handleSearchInput"
					>
						{{ t("search.submit") }}
					</button>
				</div>
				<div v-if="recentSearches.length" class="mt-6">
					<div class="mb-2 flex items-center justify-between">
						<span
							class="text-xs font-medium uppercase tracking-wide text-gray-600 dark:text-gray-300"
						>
							{{ t("search.recent.title") }}
						</span>
						<button
							type="button"
							class="-my-1 rounded px-1 py-1 text-xs text-gray-600 transition-colors hover:text-blue-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 dark:text-gray-400 dark:hover:text-blue-400"
							@click="clearSearchHistory"
						>
							{{ t("search.recent.clear") }}
						</button>
					</div>
					<div class="flex flex-wrap gap-2">
						<button
							v-for="term in recentSearches"
							:key="term"
							type="button"
							:title="term"
							class="max-w-full truncate rounded-full border border-gray-200 bg-white px-3 py-1.5 text-sm text-gray-600 transition-colors hover:border-blue-500 hover:text-blue-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300 dark:hover:border-blue-400 dark:hover:text-blue-400"
							@click="searchRecentTerm(term)"
						>
							{{ term }}
						</button>
					</div>
				</div>
			</div>
		</div>

		<!-- Search results view. Deliberately NOT a top-level pending/error branch:
         the editable query box and every filter below must stay mounted during
         refetches (pagination, filter change, new term) — a whole-block skeleton
         unmounted them, silently dropping keyboard focus to <body> and hiding
         the controls the reader needs mid-interaction. Only the results area
         below reflects pending/error. -->
		<div v-else>
			<!-- Header with an editable query box so a reader who landed on
           /search?q=... (header/home search, or a shared deep link) can refine
           the term in place instead of being stuck with a frozen query. -->
			<div class="mb-6 w-full max-w-md">
				<div class="flex gap-2">
					<div class="relative min-w-0 flex-1">
						<input
							v-model="searchInput"
							type="search"
							:placeholder="t('search.placeholder')"
							:aria-label="t('search.placeholder')"
							class="w-full pl-10 pr-4 py-3 border border-gray-200 dark:border-gray-700 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100"
							@keydown.enter="handleSearchInput"
							@search="handleTermCleared"
						/>
						<Icon
							icon="lucide:search"
							class="absolute left-3 top-1/2 -translate-y-1/2 w-5 h-5 text-gray-400 pointer-events-none"
						/>
					</div>
					<button
						type="button"
						class="shrink-0 rounded-xl bg-blue-600 px-4 py-3 text-sm font-medium text-white transition-colors hover:bg-blue-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-2 dark:bg-blue-700 dark:hover:bg-blue-800"
						@click="handleSearchInput"
					>
						{{ t("search.submit") }}
					</button>
				</div>
			</div>

			<!-- Search mode: posts (default) or comments.
           ?type=comments lives in the URL, so a shared comment-search link
           lands straight on the discussion mode. -->
			<div
				role="tablist"
				:aria-label="t('search.mode.label')"
				class="mb-6 flex w-fit items-center gap-1 rounded-xl bg-gray-100 p-1 dark:bg-gray-900"
				@keydown="onTablistKeydown"
			>
				<button
					type="button"
					role="tab"
					:aria-selected="mode === 'posts'"
					class="rounded-lg px-3 py-1.5 text-sm font-medium transition-colors"
					:class="
						mode === 'posts'
							? 'bg-white dark:bg-gray-700 text-blue-600 dark:text-blue-300 shadow-sm'
							: 'text-gray-600 dark:text-gray-300 hover:text-gray-700 dark:hover:text-gray-200'
					"
					@click="setMode('posts')"
				>
					<Icon icon="lucide:file-text" class="w-3.5 h-3.5 inline-block mr-1" />
					{{ t("search.mode.posts") }}
				</button>
				<button
					type="button"
					role="tab"
					:aria-selected="mode === 'comments'"
					class="rounded-lg px-3 py-1.5 text-sm font-medium transition-colors"
					:class="
						mode === 'comments'
							? 'bg-white dark:bg-gray-700 text-emerald-700 dark:text-emerald-300 shadow-sm'
							: 'text-gray-600 dark:text-gray-300 hover:text-gray-700 dark:hover:text-gray-200'
					"
					@click="setMode('comments')"
				>
					<Icon icon="lucide:message-square" class="w-3.5 h-3.5 inline-block mr-1" />
					{{ t("search.mode.comments") }}
				</button>
				<button
					type="button"
					role="tab"
					:aria-selected="mode === 'all'"
					class="rounded-lg px-3 py-1.5 text-sm font-medium transition-colors"
					:class="
						mode === 'all'
							? 'bg-white dark:bg-gray-700 text-violet-600 dark:text-violet-300 shadow-sm'
							: 'text-gray-600 dark:text-gray-300 hover:text-gray-700 dark:hover:text-gray-200'
					"
					@click="setMode('all')"
				>
					<Icon icon="lucide:layout-grid" class="w-3.5 h-3.5 inline-block mr-1" />
					{{ t("search.mode.all") }}
				</button>
			</div>

			<!-- Content-language filter: All / 中文 / English. Shown in every mode
           because posts, comments, combined search, and suggestions all honor it. -->
			<div
				role="group"
				:aria-label="t('search.language.label')"
				class="mb-6 flex flex-wrap items-center gap-2"
			>
				<span class="text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("search.language.label") }}
				</span>
				<div class="inline-flex items-center gap-1 rounded-xl bg-gray-100 p-1 dark:bg-gray-900">
					<button
						v-for="option in LANGUAGE_OPTIONS"
						:key="option.value || 'all'"
						type="button"
						:aria-pressed="filterLanguage === option.value"
						class="rounded-lg px-3 py-1 text-sm font-medium transition-colors"
						:class="
							filterLanguage === option.value
								? 'bg-white dark:bg-gray-700 text-blue-600 dark:text-blue-300 shadow-sm'
								: 'text-gray-600 dark:text-gray-300 hover:text-gray-700 dark:hover:text-gray-200'
						"
						@click="setLanguage(option.value)"
					>
						{{ t(option.labelKey) }}
					</button>
				</div>
			</div>

			<!-- Header -->
			<div class="mb-8">
				<h1
					class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
				>
					{{
						t(
							mode === "comments"
								? "search.results.commentsTitle"
								: mode === "all"
									? "search.results.allTitle"
									: "search.results.title",
						)
					}}
				</h1>
				<p class="text-gray-600 dark:text-gray-300 mt-2">
					{{
						t(
							mode === "comments"
								? "search.results.commentsSummary"
								: mode === "all"
									? "search.results.allSummary"
									: "search.results.summary",
							{ query, count: activeResult?.pagination?.total || 0 },
						)
					}}
				</p>
				<div
					v-if="canSubscribeSearch"
					data-testid="search-feeds"
					class="mt-3 flex flex-wrap items-center gap-2 text-xs"
				>
					<span class="inline-flex items-center gap-1 text-gray-500 dark:text-gray-400">
						<Icon icon="lucide:rss" class="w-3.5 h-3.5" />
						{{ t("search.feed.label") }}
					</span>
					<a
						data-testid="search-feed-rss"
						:href="searchFeedHref('rss')"
						target="_blank"
						rel="noopener noreferrer"
						:title="t('search.feed.title')"
						class="inline-flex items-center rounded-full border border-gray-200 dark:border-gray-700 px-2.5 py-1 font-medium text-gray-600 dark:text-gray-300 hover:border-blue-500 hover:text-blue-600 dark:hover:border-blue-400 dark:hover:text-blue-400 transition-colors"
					>
						{{ t("search.feed.rss") }}
					</a>
					<a
						data-testid="search-feed-json"
						:href="searchFeedHref('json')"
						target="_blank"
						rel="noopener noreferrer"
						:title="t('search.feed.title')"
						class="inline-flex items-center rounded-full border border-gray-200 dark:border-gray-700 px-2.5 py-1 font-medium text-gray-600 dark:text-gray-300 hover:border-blue-500 hover:text-blue-600 dark:hover:border-blue-400 dark:hover:text-blue-400 transition-colors"
					>
						{{ t("search.feed.json") }}
					</a>
				</div>
			</div>

			<!-- Filters: category/tag/date-range narrowing + sort. Values
           live in the URL so a filtered search is shareable. Posts-only — a
           comment search has no taxonomy/sort/date dimensions. -->
			<div v-if="mode === 'posts'" class="flex flex-wrap items-end gap-3 mb-6">
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("search.filters.category") }}
					<select
						:value="filterCategory"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
						@change="setFilter('category', ($event.target as HTMLSelectElement).value)"
					>
						<option value="">{{ t("search.filters.allCategories") }}</option>
						<option v-for="c in categories" :key="c.id" :value="c.name">{{ c.name }}</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("search.filters.tag") }}
					<select
						:value="filterTag"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
						@change="setFilter('tag', ($event.target as HTMLSelectElement).value)"
					>
						<option value="">{{ t("search.filters.allTags") }}</option>
						<option v-for="tag in tags" :key="tag.id" :value="tag.name">{{ tag.name }}</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("search.filters.series") }}
					<select
						:value="filterSeries"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
						@change="setFilter('series', ($event.target as HTMLSelectElement).value)"
					>
						<option value="">{{ t("search.filters.allSeries") }}</option>
						<option v-for="series in seriesOptions" :key="series.id" :value="series.slug">
							{{ series.title }}
						</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("search.filters.author") }}
					<select
						:value="filterAuthorId ?? ''"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
						@change="setFilter('author_id', ($event.target as HTMLSelectElement).value)"
					>
						<option value="">{{ t("search.filters.allAuthors") }}</option>
						<option v-for="author in authors" :key="author.id" :value="author.id">
							{{ author.display_name }}
						</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("search.filters.sort") }}
					<select
						:value="filterSort"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
						@change="setFilter('sort', ($event.target as HTMLSelectElement).value)"
					>
						<option value="relevance">{{ t("search.filters.sortRelevance") }}</option>
						<option value="newest">{{ t("search.filters.sortNewest") }}</option>
						<option value="oldest">{{ t("search.filters.sortOldest") }}</option>
						<option value="views">{{ t("search.filters.sortViews") }}</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("search.filters.dateFrom") }}
					<input
						:value="filterDateFrom"
						type="date"
						:max="filterDateTo || undefined"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
						@change="setFilter('date_from', ($event.target as HTMLInputElement).value)"
					/>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("search.filters.dateTo") }}
					<input
						:value="filterDateTo"
						type="date"
						:min="filterDateFrom || undefined"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
						@change="setFilter('date_to', ($event.target as HTMLInputElement).value)"
					/>
				</label>
				<!-- One-click reset: a filtered search must never be a trap that needs
             every select manually restored (deep-dive finding). -->
				<button
					v-if="hasActiveFilters"
					type="button"
					class="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium text-blue-600 dark:text-blue-400 border border-blue-200 dark:border-blue-800 rounded-lg hover:bg-blue-50 dark:hover:bg-blue-900/30 transition-colors"
					@click="clearFilters"
				>
					<Icon icon="lucide:filter-x" class="w-3.5 h-3.5" />
					{{ t("search.filters.clearAll") }}
				</button>
			</div>

			<!-- Taxonomy load failure (survey finding): never let a failed category/
           tag fetch look like "there are no categories/tags" — say why the
           selects are thin and offer a retry. -->
			<p
				v-if="mode === 'posts' && taxonomyFailed"
				role="alert"
				class="mb-6 flex items-center gap-2 text-sm text-amber-600 dark:text-amber-400"
			>
				<Icon
					icon="lucide:triangle-alert"
					class="w-4 h-4 shrink-0"
					aria-hidden="true"
					role="presentation"
				/>
				{{ t("search.filters.loadFailed") }}
				<button
					type="button"
					class="px-2 py-1 rounded-lg text-xs font-medium border border-amber-300 dark:border-amber-700 text-amber-700 dark:text-amber-300 hover:bg-amber-100 dark:hover:bg-amber-900/40 transition-colors"
					@click="loadTaxonomy"
				>
					{{ t("common.action.retry") }}
				</button>
			</p>

			<!-- Results area: only here do loading/error swap in, leaving the query
           box and filters mounted (see note at the top of the results view).
           Which result set renders is decided by the active mode. -->
			<span role="status" aria-live="polite" class="sr-only">{{ pageAnnouncement }}</span>
			<div
				v-if="queryTooShort || queryTooManyTerms"
				role="alert"
				class="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800 dark:border-amber-800 dark:bg-amber-900/20 dark:text-amber-200"
			>
				{{ queryTooShort ? t("search.tooShort") : t("search.tooManyTerms") }}
			</div>
			<div v-else-if="activePending" class="space-y-4">
				<div class="bg-gray-100 dark:bg-gray-800 animate-pulse h-8 rounded-lg mb-4 w-1/3" />
				<div
					v-for="i in 3"
					:key="i"
					class="bg-gray-100 dark:bg-gray-800 animate-pulse h-24 rounded-lg"
				/>
			</div>

			<div v-else-if="activeError" role="alert" class="text-center py-12 text-gray-600">
				<p class="mb-4">{{ t("search.error") }}</p>
				<button
					type="button"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="
						mode === 'comments' ? retryComments() : mode === 'all' ? retryAll() : retrySearch()
					"
				>
					{{ t("common.action.retry") }}
				</button>
			</div>

			<!-- Empty results. Gates on the lists that actually render, not the
           server totals: in comments mode that is the blocked-filtered
           activeComments, so a page whose every hit is by a blocked reader
           shows the empty state instead of a blank area under a misleading
           "N results" header. -->
			<div
				v-else-if="!activePosts.length && !activeComments.length && !activeAll.length"
				class="flex flex-col items-center justify-center py-16 bg-gradient-to-br from-gray-50 dark:from-gray-800/50 to-white dark:to-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800"
			>
				<div
					class="w-16 h-16 rounded-full bg-gray-100 dark:bg-gray-800 flex items-center justify-center mb-4"
				>
					<Icon icon="lucide:search-x" class="w-8 h-8 text-gray-400" />
				</div>
				<h3 class="text-lg font-medium text-gray-700 dark:text-gray-300 mb-1">
					{{
						filterLanguage
							? t("search.noResults.languageTitle", { language: languageLabel })
							: t("search.noResults.title")
					}}
				</h3>
				<!-- A negative result caused by a category/tag/date filter must not be
             blamed on the keywords — narrow a filter far enough and "try
             different keywords" misleads the reader away from the actual cause
             . Name the filter and offer the one-click reset. -->
				<p class="text-sm text-gray-600 dark:text-gray-300">
					{{
						filterLanguage
							? t("search.noResults.languageHint")
							: hasActiveFilters
								? t("search.noResults.tryAdjustFilters")
								: t("search.noResults.hint")
					}}
				</p>
				<button
					v-if="hasActiveFilters"
					type="button"
					class="mt-3 inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium text-blue-600 dark:text-blue-400 border border-blue-200 dark:border-blue-800 rounded-lg hover:bg-blue-50 dark:hover:bg-blue-900/30 transition-colors"
					@click="clearFilters"
				>
					<Icon icon="lucide:filter-x" class="w-3.5 h-3.5" />
					{{ t("search.filters.clearAll") }}
				</button>

				<!-- "Did you mean" recovery: the exact-substring
             post search has no fuzzy layer, so a typo'd or half-remembered
             term dead-ends here. Offer edit-distance neighbors from the
             backend; tapping one re-runs the search with the corrected term. -->
				<div
					v-if="suggestions.length"
					role="region"
					:aria-label="t('search.suggest.label')"
					class="mt-6 w-full max-w-md"
				>
					<p class="text-sm font-medium text-gray-600 dark:text-gray-300 mb-2">
						{{ t("search.suggest.label") }}
					</p>
					<div class="flex flex-wrap justify-center gap-2">
						<button
							v-for="s in suggestions"
							:key="`${s.kind}:${s.text}`"
							type="button"
							class="inline-flex items-center gap-1.5 rounded-full border border-blue-200 dark:border-blue-800 bg-blue-50 dark:bg-blue-900/30 px-3 py-1.5 text-sm font-medium text-blue-700 dark:text-blue-300 hover:bg-blue-100 dark:hover:bg-blue-900/50 transition-colors"
							@click="applySuggestion(s.text)"
						>
							{{ s.text }}
							<span v-if="s.hits > 1" class="text-xs text-blue-600 dark:text-blue-400">
								{{ t("search.suggest.postsCount", { count: s.hits }) }}
							</span>
						</button>
					</div>
				</div>

				<!-- Comments-mode recovery: a zero-hit COMMENT
             search had no route out — the term still might match article
             titles/bodies, and the sibling Posts mode is one click away. Offer
             that hop even when there are no suggestions to correct to (they
             come from the same corpus, but a valid phrase can still miss the
             comments only). -->
				<button
					v-if="mode === 'comments'"
					type="button"
					class="mt-4 inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium text-blue-600 dark:text-blue-400 border border-blue-200 dark:border-blue-800 rounded-lg hover:bg-blue-50 dark:hover:bg-blue-900/30 transition-colors"
					@click="setMode('posts')"
				>
					<Icon icon="lucide:file-text" class="w-3.5 h-3.5" />
					{{ t("search.noResults.searchPostsInstead") }}
				</button>
			</div>

			<!-- Results list -->
			<div v-else class="space-y-6">
				<!-- POST results (default mode) -->
				<template v-if="mode === 'posts'">
					<div
						v-for="post in activePosts"
						:key="post.id"
						class="rounded-xl border border-gray-200 bg-white p-6 shadow-sm transition-shadow hover:shadow-md dark:border-gray-800 dark:bg-gray-900"
					>
						<NuxtLink
							:to="`/posts/${post.slug}`"
							class="text-xl font-bold text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400"
						>
							{{ post.title }}
						</NuxtLink>
						<p
							v-if="post.snippet"
							class="text-gray-600 dark:text-gray-300 mt-2 line-clamp-3"
							v-html="sanitizeHtml(post.snippet)"
						/>
						<p v-else-if="post.excerpt" class="text-gray-600 dark:text-gray-300 mt-2 line-clamp-2">
							{{ post.excerpt }}
						</p>
						<div class="flex gap-4 mt-3 text-sm text-gray-600 dark:text-gray-300">
							<span v-if="post.category">
								{{ post.category.name }}
							</span>
							<span>
								{{ formatPostDate(effectivePublishTs(post), locale) }}
							</span>
							<span>{{ post.views }} {{ t("search.posts.views") }}</span>
						</div>
					</div>
				</template>

				<!-- COMMENT results: a hit carries the post brief
             and deep-links ONTO the comment, never just the post. -->
				<template v-else-if="mode === 'comments'">
					<div
						v-for="comment in activeComments"
						:key="comment.id"
						class="rounded-xl border border-gray-200 bg-white p-6 shadow-sm transition-shadow hover:shadow-md dark:border-gray-800 dark:bg-gray-900"
					>
						<NuxtLink
							:to="comment.post ? `/posts/${comment.post.slug}#comment-${comment.id}` : '#'"
							class="inline-flex items-center gap-2 text-lg font-bold text-gray-900 dark:text-gray-100 hover:text-emerald-700 dark:hover:text-emerald-300"
						>
							<Icon icon="lucide:message-square" class="w-4 h-4 text-emerald-700 shrink-0" />
							{{ comment.post?.title ?? t("search.comments.orphanPost") }}
						</NuxtLink>
						<!-- The backend snippet is mark-safe (escaped before <mark>); go
                 through sanitizeHtml like the post snippets. -->
						<p
							v-if="comment.snippet"
							class="text-gray-600 dark:text-gray-300 mt-2 line-clamp-3"
							v-html="sanitizeHtml(comment.snippet)"
						/>
						<p v-else class="text-gray-600 dark:text-gray-300 mt-2 line-clamp-3">
							{{ comment.content }}
						</p>
						<div class="flex flex-wrap gap-4 mt-3 text-sm text-gray-600 dark:text-gray-300">
							<span class="inline-flex items-center gap-1">
								<Icon icon="lucide:user" class="w-3.5 h-3.5" aria-hidden="true" />
								{{ commentAuthorName(comment, t("components.commentList.readerNoName")) }}
							</span>
							<span>
								{{ formatPostDate(comment.created_at, locale) }}
							</span>
							<span class="text-emerald-700 dark:text-emerald-400">
								{{ t("search.comments.jumpTo") }}
							</span>
						</div>
					</div>
				</template>

				<!-- COMBINED results (?type=all): posts + series + published static
             pages + author archives in one list. Every card carries a type
             tag and deep-links to its real page (/posts, /series, /pages,
             /authors), so a term that lives only in a series title, a page
             body or a pen name still lands the reader somewhere. -->
				<template v-else>
					<div
						v-for="item in activeAll"
						:key="`${item.type}-${item.id}`"
						class="rounded-xl border border-gray-200 bg-white p-6 shadow-sm transition-shadow hover:shadow-md dark:border-gray-800 dark:bg-gray-900"
					>
						<div class="flex items-center gap-2 mb-2">
							<span
								class="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium"
								:class="typeBadgeClass(item.type)"
							>
								<Icon :icon="typeIcon(item.type)" class="w-3 h-3" aria-hidden="true" />
								{{ t(`search.allTypes.${item.type}`) }}
							</span>
						</div>
						<NuxtLink
							:to="item.path"
							class="text-xl font-bold text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400"
						>
							{{ item.title }}
						</NuxtLink>
						<p
							v-if="item.snippet"
							class="text-gray-600 dark:text-gray-300 mt-2 line-clamp-3"
							v-html="sanitizeHtml(item.snippet)"
						/>
					</div>
				</template>

				<!-- Pagination (windowed with ellipsis) — shared by both
             modes; the active result set decides the page count. -->
				<div v-if="activeResult!.pagination.total_pages > 1" class="flex justify-center gap-2 mt-8">
					<button
						v-for="(pg, i) in paginationTokens"
						:key="pg === '…' ? `ellipsis-${i}` : pg"
						:disabled="pg === '…' || pg === activeResult!.pagination.page"
						:aria-current="pg !== '…' && pg === activeResult!.pagination.page ? 'page' : undefined"
						:class="[
							'px-3 py-1 rounded',
							pg === '…'
								? 'cursor-default text-gray-400'
								: pg === activeResult!.pagination.page
									? 'bg-blue-600 text-white cursor-default'
									: 'border dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800',
						]"
						@click="pg !== '…' && pg !== activeResult!.pagination.page && goToPage(pg)"
					>
						{{ pg }}
					</button>
				</div>
			</div>
		</div>
	</div>
</template>
