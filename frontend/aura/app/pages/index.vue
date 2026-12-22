<script setup lang="ts">
import type { PostList } from "~~/api/contracts/shared";
import { usePopularPosts, usePosts, useTrendingPosts } from "~~/api/public/posts";
import { useBlogStats } from "~~/api/public/stats";
import { useCategories, useTags } from "~~/api/public/taxonomy";
import type {
	FollowedReaderUpdate,
	FollowedSeriesItem,
	FollowsFeedItem,
} from "~~/api/reader/follows";
import {
	getReaderFollowsFeed,
	getReaderSeriesFollows,
	markReaderFollowsFeedSeen,
} from "~~/api/reader/follows";
import type { ReaderHistoryListResponse, SeriesProgress } from "~~/api/reader/history";
import {
	getReaderInProgress,
	getReaderRecommendations,
	getReaderSeriesProgress,
} from "~~/api/reader/history";
import { localeTag } from "~~/composables/i18n";
import { usePaginationMeta } from "~~/composables/useRoutePagination";
import { scrollToPageTop } from "~~/composables/scrollToTop";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { useRecentlyViewed } from "~~/composables/useRecentlyViewed";
import { useSeo } from "~~/composables/useSeo";
import { readStoredValue } from "~~/utils/safeStorage";
import LanguageFilter from "~~/components/LanguageFilter.vue";
import { defineAsyncComponent, defineComponent, hydrateOnVisible } from "vue";

// Render the feed during SSR, then defer client hydration until its root
// scrolls into view. Vue 3.5 pairs async components with hydration
// strategies; this local wrapper replaces @vercube/vue-lazy-hydration.
const VisibleSlot = defineComponent({
	name: "VisibleSlot",
	setup(_, { slots }) {
		return () => slots.default?.();
	},
});

const LazyVisible = defineAsyncComponent({
	loader: async () => VisibleSlot,
	hydrate: hydrateOnVisible(),
});

const { t, locale } = useLang();
const route = useRoute();
const { language } = useContentLanguageFilter();

// Plain ref for current page — gives us explicit control over re-fetching.
// Synced from route.query.page on init and when browser back/forward runs.
// Clamp an invalid ?page= (non-numeric, zero, negative) to page 1 at source
// (mirror of search.vue:35): `Number("-3") || 1` is -3, so a negative
// deep link previously sent page=-3 to /api/posts → FastAPI 422 → permanent
// dead Retry (the out-of-range watcher below never fires because a failed
// fetch has no pagination). Number.parseInt keeps "3abc" honest too.
const page = ref(
	(() => {
		const raw = route.query.page ? Number.parseInt(String(route.query.page), 10) : 1;
		return Number.isNaN(raw) || raw < 1 ? 1 : raw;
	})(),
);

// Category/tag filter refs, driven by the route query. The sitemap and shared
// links use /?category_id=X and /?tag_id=X as deep-link browse URLs, so the
// home feed must honour them (previously ignored → unfiltered feed).
const categoryId = computed(() => {
	const raw = route.query.category_id ? Number.parseInt(String(route.query.category_id), 10) : NaN;
	return Number.isNaN(raw) || raw < 1 ? undefined : raw;
});
const tagId = computed(() => {
	const raw = route.query.tag_id ? Number.parseInt(String(route.query.tag_id), 10) : NaN;
	return Number.isNaN(raw) || raw < 1 ? undefined : raw;
});

// Build the filter set from the page + filter refs. The reactive getter drives
// useFetch, so a page/category/tag change re-fetches (the type-level comment
// below documents the refetch contract for future maintainers).
const postsFilters = computed(() => ({
	page: page.value,
	limit: 10,
	category_id: categoryId.value,
	tag_id: tagId.value,
	language: language.value,
}));

// Reset to page 1 when the active category/tag/language filter changes, so we
// don't land past the end of a newly filtered result set.
watch([categoryId, tagId, language], () => {
	if (page.value !== 1) page.value = 1;
});

// Start every independent SSR read before awaiting the first one. Top-level
// awaits run sequentially, so the home page previously paid the SUM of six
// backend round-trips (feed, popular, trending, categories, tags, stats)
// before rendering; useFetch starts its request when called, so starting them
// together and awaiting at their original spots overlaps those reads without
// changing any downstream ordering.
const postsQuery = usePosts(postsFilters);
const popularPostsQuery = usePopularPosts();
const trendingPostsQuery = useTrendingPosts();
const categoriesQuery = useCategories(() => language.value);
const tagsQuery = useTags(() => language.value);
const statsQuery = useBlogStats();

const { data: posts, pending, error, refresh: refreshPosts } = await postsQuery;

// A failed home fetch shows the error branch — let the reader retry in place
// rather than forcing a full reload.
function retryLoad() {
	void refreshPosts();
}

// A stale/out-of-range page deep link (e.g. /?page=999 after posts were
// deleted) would otherwise render the "no posts" empty state while the blog
// clearly has content — clamp back to the last real page once pagination is
// known. Loop-safe: the clamp target is valid by construction, so the refetch
// it triggers settles on total_pages === page. The URL is rewritten too
// (replace, preserving filters) so the address bar and the rendered content
// never disagree — a bare local clamp left ?page=999 yielding an empty-state
// flash on every refresh (deep-dive finding; mirrors tags.vue).
watch(
	() => posts.value?.pagination?.total_pages,
	(totalPages) => {
		if (totalPages && totalPages > 0 && page.value > totalPages) {
			page.value = totalPages;
			const query: Record<string, string> = { page: String(totalPages) };
			if (categoryId.value) query.category_id = String(categoryId.value);
			if (tagId.value) query.tag_id = String(tagId.value);
			if (language.value) query.lang = language.value;
			void navigateTo({ query }, { replace: true });
		}
	},
);

// Windowed tokens + screen-reader announcement: pagination swaps the whole
// feed silently, so a polite live region announces which page is showing.
const { paginationTokens, pageAnnouncement } = usePaginationMeta(
	() => posts.value?.pagination,
	page,
);

const { data: popularPosts } = await popularPostsQuery;

// Time-windowed fresh-content discovery: "what's being
// read this week", distinct from the all-time Popular row below. Server-renders
// on the same SSR pass; hides entirely when the window is empty (a fresh
// install tracks post_views_daily forward only, so there is nothing to rank).
const { data: trendingPosts } = await trendingPostsQuery;

// Personalized "Recommended for you": shown only to
// signed-in readers, sourced from their history/bookmark category+tag affinity.
const recommendedPosts = ref<PostList[]>([]);
const recommending = ref(false);
const recSignedIn = computed(() => !!readStoredValue("reader_token"));
onMounted(async () => {
	showContinueRow.value = true;
	if (!recSignedIn.value) return;
	recommending.value = true;
	try {
		const recs = await getReaderRecommendations(6);
		recommendedPosts.value = recs ?? [];
	} catch {
		recommendedPosts.value = [];
	} finally {
		recommending.value = false;
	}
	await loadFollowedSeries();
	await loadFollowsFeed();
	await loadInProgress();
});

// "Latest from your follows" (paginated):
// newest updates from the reader's followed categories/series/tags/authors
// plus approved comments from followed readers. Page 1 of 12 — the /follows
// page browses the post feed.
const followsFeed = ref<FollowsFeedItem[]>([]);
const followsReaderUpdates = ref<FollowedReaderUpdate[]>([]);
const followsFeedLoading = ref(false);
const followsNewCount = computed(
	() =>
		followsFeed.value.filter((post) => post.is_new).length +
		followsReaderUpdates.value.filter((update) => update.is_new).length,
);
// The loading flag must gate the section too, or the skeleton never renders:
// during the slow first fetch the arrays are still empty so the whole section
// (and its `v-if=followsFeedLoading` skeleton) would be absent, making the
// section pop in with a layout jump (deep-dive finding).
const followsFeedVisible = computed(
	() =>
		recSignedIn.value &&
		(followsFeedLoading.value ||
			followsFeed.value.length > 0 ||
			followsReaderUpdates.value.length > 0),
);

let followsFeedSeq = 0;

async function loadFollowsFeed() {
	if (!recSignedIn.value) return;
	const seq = ++followsFeedSeq;
	followsFeedLoading.value = true;
	try {
		const res = await getReaderFollowsFeed(12, 1, language.value);
		if (seq !== followsFeedSeq) return;
		followsFeed.value = res?.items ?? [];
		followsReaderUpdates.value = res?.reader_updates ?? [];
		// Best-effort cursor advance after the snapshot is in hand; a transient
		// failure keeps the previous cursor so new markers are not lost.
		void markReaderFollowsFeedSeen().catch(() => {});
	} catch {
		if (seq !== followsFeedSeq) return;
		followsFeed.value = [];
		followsReaderUpdates.value = [];
	} finally {
		if (seq === followsFeedSeq) followsFeedLoading.value = false;
	}
}

watch(language, () => {
	if (recSignedIn.value) void loadFollowsFeed();
});

// Personalized "Your series": a signed-in reader who
// follows series sees each one with reading progress and a
// continue deep link, so they can resume several ongoing series in one place.
const followedSeries = ref<FollowedSeriesItem[]>([]);
const followedProgress = ref<Record<string, SeriesProgress | null>>({});
const followedLoading = ref(false);
// Same skeleton-gate as followsFeedVisible: the loading flag must render the
// section (and its skeleton) during the slow first fetch, not just after the
// data lands (deep-dive finding).
const followedVisible = computed(
	() => recSignedIn.value && (followedLoading.value || followedSeries.value.length > 0),
);

function seriesProgressPercent(p: SeriesProgress): number {
	if (!p || p.total <= 0) return 0;
	return Math.min(100, Math.round((p.read_count / p.total) * 100));
}

async function loadFollowedSeries() {
	if (!recSignedIn.value) return;
	followedLoading.value = true;
	try {
		const res = await getReaderSeriesFollows();
		const items = res?.items ?? [];
		followedSeries.value = items;
		const entries = await Promise.all(
			items.map(async (s) => {
				try {
					const p = await getReaderSeriesProgress(s.slug);
					return [s.slug, p ?? null] as const;
				} catch {
					return [s.slug, null] as const;
				}
			}),
		);
		followedProgress.value = Object.fromEntries(entries);
	} catch {
		followedSeries.value = [];
		followedProgress.value = {};
	} finally {
		followedLoading.value = false;
	}
}

// Look up active filter labels for the "filtered by" indicator (deep-link UX).
const {
	data: categories,
	error: categoriesError,
	refresh: refreshCategories,
} = await categoriesQuery;
const { data: tags, error: tagsError, refresh: refreshTags } = await tagsQuery;
const { data: statsData, error: statsError, refresh: refreshStats } = await statsQuery;
// A failed taxonomy/stats fetch must not masquerade as "no categories/tags"
// or "0 posts" — the browse card and hero totals silently collapsed to empty
// on a transient failure (search.vue already distinguishes the two; index
// was the inconsistent holdout).
const taxonomyFailed = computed(() => Boolean(categoriesError.value) || Boolean(tagsError.value));
function retryTaxonomy() {
	void refreshCategories();
	void refreshTags();
}
const activeFilterLabel = computed(() => {
	if (categoryId.value && categories.value) {
		const name = categories.value.find((c) => c.id === categoryId.value)?.name;
		if (name) return name;
	}
	if (tagId.value && tags.value) {
		const name = tags.value.find((tg) => tg.id === tagId.value)?.name;
		if (name) return name;
	}
	return undefined;
});
// A deep-link filter is active even when its category/tag no longer resolves
// (deleted since the link was shared): the chip must still render so the
// reader can clear the dead-end filter instead of being stuck on an empty or
// filtered feed with no affordance to leave (surfaced in deep-dive review).
const hasActiveFilter = computed(() => Boolean(categoryId.value || tagId.value));
const filterIndicatorText = computed(() =>
	activeFilterLabel.value
		? t("home.sections.filtered", { label: activeFilterLabel.value })
		: t("home.sections.filteredUnknown"),
);

// Getter form so an in-app language switch re-localizes <title>/og meta
// without a reload (tags.vue/categories.vue/search.vue pass getters; a static
// object froze the initial language into useHead — deep-dive finding).
// A filtered/filtered-page home canonicalizes to the CURRENT URL — a ?page=3
// share link must not collapse onto the index canonical, and /?category_id=X
// is its own content-bearing page (deep-dive finding).
function homePagePath(pg: number): string {
	const parts: string[] = [];
	if (categoryId.value) parts.push(`category_id=${categoryId.value}`);
	if (tagId.value) parts.push(`tag_id=${tagId.value}`);
	if (language.value) parts.push(`lang=${language.value}`);
	if (pg > 1) parts.push(`page=${pg}`);
	return parts.length > 0 ? `/?${parts.join("&")}` : "/";
}

useSeo(() => ({
	title: t("home.seo.title"),
	description: t("home.seo.description"),
	// homePagePath(1) with no filter is "/" (no parts) — so the canonical is
	// the query-free root exactly when it should be, and any filter/page-query
	// builds the content-bearing URL.
	path: homePagePath(page.value || 1),
	locale: locale.value,
	pagination: {
		page: page.value || 1,
		totalPages: posts.value?.pagination?.total_pages ?? 1,
		pagePath: homePagePath,
	},
}));

// Continue-reading trail: recently opened posts, rendered
// as a compact row on the home page when the visitor has read something.
const { recent: recentPosts } = useRecentlyViewed();

// Server-trail Continue reading: the row above is a purely
// LOCALSTORAGE trail, so a signed-in reader on a NEW device sees an empty row
// even though the server-side reading trail holds the resume positions they
// left on another device. Signed-in readers therefore prefer the server trail
// (posts with a saved resume position, newest-first); each link opens the post,
// which restores the saved spot via useResumeReading on mount. Guests keep the
// lightweight device-local row. Deliberate: the server trail is authoritative
// for a signed-in reader (the cloud trace outlives any one device), so it wins
// over this device's local recent rather than merging.
const serverInProgress = ref<ReaderHistoryListResponse["items"]>([]);
// Signed-in readers see the server resume trail (cross-device, authoritative);
// guests keep the device-local row. Both capped at the 6-item row.
const continueItems = computed(() =>
	recSignedIn.value ? serverInProgress.value.slice(0, 6) : recentPosts.value.slice(0, 6),
);
const continueVisible = computed(() => continueItems.value.length > 0);
// The guest trail lives in localStorage, so it must not decide SSR markup:
// rendering it during hydration for a returning reader would insert nodes the
// server never sent. Reveal the row only after the client has mounted.
const showContinueRow = ref(false);

async function loadInProgress() {
	if (!recSignedIn.value) return;
	try {
		const res = await getReaderInProgress(6);
		serverInProgress.value = res?.items ?? [];
	} catch {
		serverInProgress.value = [];
	}
}

function fetchPosts(pageNum: number) {
	// Update page ref first — this triggers useFetch re-fetch via watch
	page.value = pageNum;
	// Then update the URL so the page is bookmarkable (preserve active filters)
	const query: Record<string, string> = { page: String(pageNum) };
	if (categoryId.value) query.category_id = String(categoryId.value);
	if (tagId.value) query.tag_id = String(tagId.value);
	if (language.value) query.lang = language.value;
	navigateTo({ query });
	// Paging from the bottom of the feed re-renders in place; return the reader
	// to the top so the new page is visible above the fold (else the swap looked
	// like "nothing happened" while the content changed off-screen). Shared
	// helper (SSR-safe), matching archive/search/category/tag/follows/highlights.
	scrollToPageTop();
}

// Sync page ref from URL when browser back / forward changes the route
watch(
	() => route.query.page,
	(newPage) => {
		const p = Number(newPage) || 1;
		if (p !== page.value) {
			page.value = p;
		}
	},
);

const postsEmptyText = computed(() =>
	language.value ? t(`languageFilter.empty.${language.value}`) : t("home.empty.posts"),
);

function clearBrowseFilter() {
	void navigateTo({
		query: { page: "1", ...(language.value ? { lang: language.value } : {}) },
	});
}

// Hero/global stats — sourced from the real /api/stats aggregates (site-wide),
// not the current page's items. Summing the first page's 10 items presented a
// per-page number as a site total and changed with pagination.
const statsFailed = computed(() => Boolean(statsError.value));
// Locale-grouped digits per the selected site language, not the browser's
// (a de-DE browser would otherwise dot-group inside a zh/en UI).
function formatCount(value: number): string {
	return value.toLocaleString(localeTag(locale.value));
}
const stats = computed(() => {
	// The stats endpoint is the source of the site-wide total. Falling back to
	// `posts.pagination.total` under an ACTIVE filter (?category_id=X /
	// ?tag_id=Y / ?lang=zh|en) re-introduces the original bug: the filtered
	// feed's total (a handful of rows) would masquerade as the whole site's post
	// count. The fallback is only legitimate on the UNFILTERED feed, where
	// page-1's total IS the site total (deep-dive finding).
	const hasFilter =
		categoryId.value !== undefined || tagId.value !== undefined || language.value !== undefined;
	const total =
		statsData.value?.total_posts ?? (hasFilter ? 0 : (posts.value?.pagination?.total ?? 0));
	return [
		{ labelKey: "home.stats.posts", value: formatCount(total) },
		{ labelKey: "home.stats.totalViews", value: formatCount(statsData.value?.total_views ?? 0) },
		{ labelKey: "home.stats.totalLikes", value: formatCount(statsData.value?.total_likes ?? 0) },
		{
			labelKey: "home.stats.totalComments",
			value: formatCount(statsData.value?.total_comments ?? 0),
		},
	];
});
// The sidebar summary deliberately covers breadth (what the archive holds)
// instead of repeating the hero's reach numbers (views/likes) verbatim.
const sidebarStats = computed(() => [
	{ labelKey: "home.stats.posts", value: formatCount(statsData.value?.total_posts ?? 0) },
	{ labelKey: "home.stats.categories", value: formatCount(statsData.value?.total_categories ?? 0) },
	{ labelKey: "home.stats.tags", value: formatCount(statsData.value?.total_tags ?? 0) },
	{
		labelKey: "home.stats.totalComments",
		value: formatCount(statsData.value?.total_comments ?? 0),
	},
]);
</script>

<template>
	<div class="max-w-6xl mx-auto">
		<!-- Hero -->
		<section
			class="relative overflow-hidden rounded-3xl bg-gradient-to-br from-blue-600 via-indigo-600 to-purple-700 mb-12 p-8 sm:p-12 lg:p-16"
		>
			<div class="absolute inset-0 opacity-10">
				<div class="absolute top-10 left-10 w-32 h-32 bg-white rounded-full blur-3xl" />
				<div class="absolute bottom-10 right-10 w-48 h-48 bg-white rounded-full blur-3xl" />
				<div
					class="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-64 h-64 bg-indigo-300 rounded-full blur-3xl"
				/>
			</div>
			<div class="relative z-10">
				<div
					class="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-white/15 text-white/90 text-xs font-medium mb-6 backdrop-blur-sm"
				>
					<Icon icon="lucide:sparkles" class="w-3.5 h-3.5" />
					{{ t("home.hero.badge") }}
				</div>
				<h1 class="text-3xl sm:text-4xl lg:text-5xl font-bold text-white leading-tight mb-4">
					{{ t("home.hero.title") }}
				</h1>
				<p class="text-lg text-white/80 max-w-xl mb-8 leading-relaxed">
					{{ t("home.hero.description") }}
				</p>
				<div class="flex flex-wrap gap-4">
					<NuxtLink
						to="/search"
						class="inline-flex items-center gap-2 px-6 py-3 bg-white text-indigo-700 rounded-xl font-semibold hover:bg-indigo-50 transition-all shadow-lg hover:shadow-xl active:scale-[0.98]"
					>
						<Icon icon="lucide:search" class="w-4 h-4" />
						{{ t("home.hero.searchAction") }}
					</NuxtLink>
					<NuxtLink
						to="/start"
						class="inline-flex items-center gap-2 px-6 py-3 bg-indigo-700 text-white border border-indigo-500 rounded-xl font-medium hover:bg-indigo-800 transition-all backdrop-blur-sm"
					>
						<Icon icon="lucide:compass" class="w-4 h-4" />
						{{ t("home.hero.startAction") }}
					</NuxtLink>
					<NuxtLink
						to="/about"
						class="inline-flex items-center gap-2 px-6 py-3 bg-indigo-900 text-white rounded-xl font-medium hover:bg-indigo-950 transition-all backdrop-blur-sm"
					>
						<Icon icon="lucide:info" class="w-4 h-4" />
						{{ t("home.hero.aboutAction") }}
					</NuxtLink>
				</div>
				<!-- Hero stat strip: two even columns on phones (four 6-digit
             locale-grouped numbers + CJK labels), four across from sm up. -->
				<div
					class="grid grid-cols-2 gap-x-6 gap-y-4 mt-8 pt-8 border-t border-white/15 sm:grid-cols-4 sm:gap-x-8"
				>
					<!-- A stats fetch failure must not read as "this blog has 0 posts":
               show the strip only when the totals are real. -->
					<template v-if="statsFailed">
						<div class="text-sm text-white/70 col-span-2 sm:col-span-4">
							<Icon icon="lucide:alert-triangle" class="w-4 h-4 inline -mt-0.5 mr-1" />
							<button
								type="button"
								class="underline underline-offset-2 hover:text-white transition-colors"
								@click="() => refreshStats()"
							>
								{{ t("home.stats.retry") }}
							</button>
						</div>
					</template>
					<template v-else>
						<div v-for="stat in stats" :key="stat.labelKey" class="text-center">
							<div class="text-2xl font-bold text-white">{{ stat.value }}</div>
							<div class="text-xs text-white/60 mt-1">{{ t(stat.labelKey) }}</div>
						</div>
					</template>
				</div>
			</div>
		</section>

		<!-- Continue reading (server trail):
         guests see the device-local recent row; signed-in readers see the
         server resume trail, newest-first -->
		<section v-if="showContinueRow && continueVisible" class="mb-10">
			<div class="flex items-center justify-between mb-4">
				<h2 class="text-lg font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2">
					<Icon icon="lucide:history" class="w-5 h-5 text-violet-500" />
					{{ t("home.sections.recent") }}
				</h2>
				<NuxtLink
					to="/history"
					class="inline-flex items-center gap-1 text-xs text-gray-500 dark:text-gray-400 hover:text-violet-500 transition-colors"
				>
					{{ t("reader.nav.history") }}
					<Icon icon="lucide:chevron-right" class="w-3.5 h-3.5" />
				</NuxtLink>
			</div>
			<div class="flex flex-wrap gap-3">
				<NuxtLink
					v-for="item in continueItems"
					:key="item.slug"
					:to="`/posts/${item.slug}`"
					class="group flex items-center gap-2 px-4 py-2 rounded-xl border border-gray-100 dark:border-gray-800 hover:border-violet-200 dark:hover:border-violet-800 hover:shadow-md transition-all duration-200"
				>
					<Icon icon="lucide:book-open" class="w-4 h-4 text-violet-400 shrink-0" />
					<span
						class="text-sm text-gray-700 dark:text-gray-300 group-hover:text-violet-600 dark:group-hover:text-violet-400 truncate max-w-[240px]"
					>
						{{ item.title }}
					</span>
				</NuxtLink>
			</div>
		</section>

		<!-- Recommended for you (personalized, signed-in only: gated on content so an empty-recs reader never sees the
         orphaned heading) -->
		<section v-if="recSignedIn && (recommending || recommendedPosts.length)" class="mb-10">
			<h2 class="text-lg font-bold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2">
				<Icon icon="lucide:sparkles" class="w-5 h-5 text-fuchsia-500" />
				{{ t("home.sections.recommended") }}
			</h2>

			<!-- Loading skeleton -->
			<div v-if="recommending" class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
				<div
					v-for="i in 3"
					:key="i"
					class="h-24 rounded-xl border border-gray-100 dark:border-gray-800 animate-pulse"
				/>
			</div>

			<div v-else-if="recommendedPosts.length" class="grid gap-3 sm:grid-cols-2">
				<NuxtLink
					v-for="post in recommendedPosts.slice(0, 6)"
					:key="post.id"
					:to="`/posts/${post.slug}`"
					class="group p-4 rounded-xl border border-gray-100 dark:border-gray-800 hover:border-fuchsia-200 dark:hover:border-fuchsia-800 hover:shadow-md transition-all duration-200"
				>
					<h3
						class="text-sm font-semibold text-gray-900 dark:text-gray-100 group-hover:text-fuchsia-600 dark:group-hover:text-fuchsia-400 transition-colors line-clamp-2"
					>
						{{ post.title }}
					</h3>
					<div class="mt-2 flex items-center gap-2 text-xs text-gray-500 dark:text-gray-400">
						<span v-if="post.category" class="inline-flex items-center gap-1">
							<Icon icon="lucide:folder" class="w-3 h-3" />
							{{ post.category.name }}
						</span>
						<span>{{ post.views }} {{ t("home.posts.views") }}</span>
					</div>
				</NuxtLink>
			</div>
		</section>

		<!-- Your series: personalized, signed-in followers only -->
		<section v-if="followedVisible" class="mb-10">
			<h2 class="text-lg font-bold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2">
				<Icon icon="lucide:layers" class="w-5 h-5 text-violet-500" />
				{{ t("home.sections.yourSeries") }}
			</h2>

			<!-- Loading skeleton -->
			<div v-if="followedLoading" class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
				<div
					v-for="i in 3"
					:key="i"
					class="h-24 rounded-xl border border-gray-100 dark:border-gray-800 animate-pulse"
				/>
			</div>

			<div v-else class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
				<div
					v-for="sf in followedSeries"
					:key="sf.id"
					class="p-4 rounded-xl border border-gray-100 dark:border-gray-800 hover:border-violet-200 dark:hover:border-violet-800 hover:shadow-md transition-all duration-200"
				>
					<NuxtLink
						:to="`/series/${sf.slug}`"
						class="text-sm font-semibold text-gray-900 dark:text-gray-100 hover:text-violet-600 dark:hover:text-violet-400 transition-colors line-clamp-2"
					>
						{{ sf.title }}
					</NuxtLink>
					<div v-if="followedProgress[sf.slug]" class="mt-3">
						<div
							class="flex items-center justify-between gap-2 text-xs text-gray-500 dark:text-gray-400"
						>
							<span>
								{{
									t("series.readCountLabel", {
										read: followedProgress[sf.slug]!.read_count,
										total: followedProgress[sf.slug]!.total,
									})
								}}
							</span>
							<NuxtLink
								v-if="!followedProgress[sf.slug]!.completed && followedProgress[sf.slug]!.next_slug"
								:to="`/posts/${followedProgress[sf.slug]!.next_slug}`"
								class="inline-flex items-center gap-1 text-violet-500 hover:text-violet-700 transition-colors"
							>
								{{ t("home.sections.continue") }}
								<Icon icon="lucide:arrow-right" class="w-3 h-3" />
							</NuxtLink>
							<span v-else-if="followedProgress[sf.slug]!.completed">{{
								t("series.completed")
							}}</span>
						</div>
						<div class="mt-1.5 h-1.5 rounded-full bg-gray-100 dark:bg-gray-800 overflow-hidden">
							<div
								class="h-full bg-gradient-to-r from-violet-500 to-fuchsia-500"
								:style="{ width: seriesProgressPercent(followedProgress[sf.slug]!) + '%' }"
							/>
						</div>
					</div>
				</div>
			</div>
		</section>

		<!-- Latest from your follows: signed-in followers only -->
		<section v-if="followsFeedVisible" class="mb-10">
			<h2
				class="text-lg font-bold text-gray-900 dark:text-gray-100 mb-4 flex flex-wrap items-center gap-2"
			>
				<Icon icon="lucide:rss" class="w-5 h-5 text-emerald-500" />
				{{ t("home.sections.latestFollows") }}
				<span
					v-if="followsNewCount > 0"
					data-testid="follows-new-count"
					class="rounded-full bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300"
				>
					{{ t("home.sections.newSinceVisit", { count: followsNewCount }) }}
				</span>
				<span class="ml-auto flex items-center gap-3">
					<NuxtLink
						to="/notifications#notification-preferences"
						data-testid="follows-prefs-link"
						class="inline-flex items-center gap-1 text-xs font-medium text-gray-500 hover:text-emerald-600 dark:text-gray-400 dark:hover:text-emerald-400 transition-colors"
					>
						<Icon icon="lucide:bell" class="w-3.5 h-3.5" />
						{{ t("home.sections.notificationPrefs") }}
					</NuxtLink>
					<NuxtLink
						v-if="followsFeed.length"
						to="/follows"
						class="inline-flex items-center gap-1 text-xs font-medium text-emerald-600 dark:text-emerald-400 hover:text-emerald-700 dark:hover:text-emerald-300 transition-colors"
					>
						{{ t("home.sections.viewAllFollows") }}
						<Icon icon="lucide:arrow-right" class="w-3.5 h-3.5" />
					</NuxtLink>
				</span>
			</h2>

			<!-- Loading skeleton -->
			<div v-if="followsFeedLoading" class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
				<div
					v-for="i in 3"
					:key="i"
					class="h-24 rounded-xl border border-gray-100 dark:border-gray-800 animate-pulse"
				/>
			</div>

			<template v-else>
				<div v-if="followsFeed.length" class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
					<NuxtLink
						v-for="post in followsFeed"
						:key="post.id"
						:to="`/posts/${post.slug}`"
						class="group p-4 rounded-xl border border-gray-100 dark:border-gray-800 hover:border-emerald-200 dark:hover:border-emerald-800 hover:shadow-md transition-all duration-200"
					>
						<div class="flex items-start justify-between gap-2">
							<h3
								class="text-sm font-semibold text-gray-900 dark:text-gray-100 group-hover:text-emerald-600 dark:group-hover:text-emerald-400 transition-colors line-clamp-2"
							>
								{{ post.title }}
							</h3>
							<span
								v-if="post.is_new"
								data-testid="follows-new-badge"
								class="shrink-0 rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300"
							>
								{{ t("home.sections.newBadge") }}
							</span>
						</div>
						<div class="mt-2 flex items-center gap-2 text-xs text-gray-500 dark:text-gray-400">
							<span v-if="post.author" class="inline-flex items-center gap-1">
								<Icon icon="lucide:user" class="w-3 h-3" />
								{{ post.author.display_name }}
							</span>
							<span v-if="post.category" class="inline-flex items-center gap-1">
								<Icon icon="lucide:folder" class="w-3 h-3" />
								{{ post.category.name }}
							</span>
							<span>{{ post.views }} {{ t("home.posts.views") }}</span>
						</div>
					</NuxtLink>
				</div>

				<div
					v-if="followsReaderUpdates.length"
					data-testid="follows-reader-updates"
					class="mt-4 rounded-xl border border-gray-100 dark:border-gray-800 p-4"
				>
					<h3
						class="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-gray-500 dark:text-gray-400"
					>
						<Icon icon="lucide:message-circle" class="w-3.5 h-3.5 text-emerald-500" />
						{{ t("home.sections.followedReaderUpdates") }}
					</h3>
					<ul class="mt-2 grid gap-2 sm:grid-cols-2">
						<li v-for="update in followsReaderUpdates" :key="update.comment_id">
							<NuxtLink
								:to="`/posts/${update.post_slug}#comment-${update.comment_id}`"
								class="block rounded-lg p-3 hover:bg-gray-50 dark:hover:bg-gray-800/60 transition-colors"
							>
								<div
									class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-gray-500 dark:text-gray-400"
								>
									<span
										v-if="update.is_new"
										data-testid="follows-reader-new-badge"
										class="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300"
									>
										{{ t("home.sections.newBadge") }}
									</span>
									<span class="font-medium text-gray-700 dark:text-gray-300">
										{{ update.display_name || t("home.sections.readerFallback") }}
									</span>
									<span class="min-w-0 truncate">
										{{ t("home.sections.commentedOn", { title: update.post_title }) }}
									</span>
								</div>
								<p class="mt-1 text-sm text-gray-600 dark:text-gray-400 line-clamp-2">
									{{ update.content_excerpt }}
								</p>
							</NuxtLink>
						</li>
					</ul>
				</div>
			</template>
		</section>

		<div class="flex flex-col lg:flex-row gap-8">
			<!-- Main posts -->
			<div class="flex-1 min-w-0">
				<!-- Trending this week: time-windowed fresh-content
             ranking — distinct from the all-time Popular row below. The section
             vanishes when the window is empty (fresh installs tracks
             post_views_daily forward only). -->
				<div v-if="trendingPosts?.length" class="mb-10">
					<h2
						class="text-lg font-bold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
					>
						<Icon icon="lucide:flame" class="w-5 h-5 text-rose-500" />
						{{ t("home.sections.trending") }}
					</h2>
					<div class="grid gap-3 sm:grid-cols-2">
						<NuxtLink
							v-for="(post, idx) in trendingPosts.slice(0, 4)"
							:key="post.id"
							:to="`/posts/${post.slug}`"
							class="group relative p-4 rounded-xl border border-gray-100 dark:border-gray-800 hover:border-rose-200 dark:hover:border-rose-800 hover:shadow-md transition-all duration-200"
						>
							<div class="flex items-start gap-3">
								<span
									class="flex items-center justify-center w-7 h-7 rounded-lg bg-gradient-to-br from-rose-100 dark:from-rose-900/50 to-red-100 dark:to-red-900/50 text-rose-600 dark:text-rose-400 text-xs font-bold shrink-0"
								>
									{{ idx + 1 }}
								</span>
								<div class="min-w-0">
									<h3
										class="text-sm font-semibold text-gray-900 dark:text-gray-100 group-hover:text-rose-600 dark:group-hover:text-rose-400 transition-colors line-clamp-2"
									>
										{{ post.title }}
									</h3>
									<p class="text-xs text-gray-500 dark:text-gray-400 mt-1">
										{{ t("home.posts.readsThisWeek", { count: post.views_window }) }}
									</p>
								</div>
							</div>
						</NuxtLink>
					</div>
				</div>

				<!-- Popular posts highlight -->
				<div v-if="popularPosts?.length" class="mb-10">
					<h2
						class="text-lg font-bold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
					>
						<Icon icon="lucide:trending-up" class="w-5 h-5 text-orange-500" />
						{{ t("home.sections.popular") }}
					</h2>
					<div class="grid gap-3 sm:grid-cols-2">
						<NuxtLink
							v-for="(post, idx) in popularPosts.slice(0, 4)"
							:key="post.id"
							:to="`/posts/${post.slug}`"
							class="group relative p-4 rounded-xl border border-gray-100 dark:border-gray-800 hover:border-orange-200 dark:hover:border-orange-800 hover:shadow-md transition-all duration-200"
						>
							<div class="flex items-start gap-3">
								<span
									class="flex items-center justify-center w-7 h-7 rounded-lg bg-gradient-to-br from-orange-100 dark:from-orange-900/50 to-amber-100 dark:to-amber-900/50 text-orange-600 dark:text-orange-400 text-xs font-bold shrink-0"
								>
									{{ idx + 1 }}
								</span>
								<div class="min-w-0">
									<h3
										class="text-sm font-semibold text-gray-900 dark:text-gray-100 group-hover:text-orange-600 dark:group-hover:text-orange-400 transition-colors line-clamp-2"
									>
										{{ post.title }}
									</h3>
									<p class="text-xs text-gray-500 dark:text-gray-400 mt-1">
										{{ post.views }} {{ t("home.posts.views") }}
									</p>
								</div>
							</div>
						</NuxtLink>
					</div>
				</div>

				<!-- Section heading -->
				<div class="flex items-center justify-between mb-4 flex-wrap gap-2">
					<h2 class="text-lg font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2">
						<Icon icon="lucide:clock" class="w-5 h-5 text-blue-500" />
						{{ t("home.sections.latest") }}
					</h2>

					<div class="flex items-center gap-2 flex-wrap">
						<LanguageFilter />
						<!-- Active filter indicator (deep-link /?category_id= or /?tag_id=) -->
						<div
							v-if="hasActiveFilter"
							class="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-blue-50 dark:bg-blue-950/50 border border-blue-100 dark:border-blue-900/40 text-sm text-blue-700 dark:text-blue-300"
						>
							{{ filterIndicatorText }}
							<button
								type="button"
								class="text-blue-500 hover:text-blue-700 dark:hover:text-blue-200 transition-colors font-semibold"
								:aria-label="t('home.sections.clearFilter')"
								@click="clearBrowseFilter"
							>
								{{ t("home.sections.clearFilter") }}
							</button>
						</div>
					</div>
				</div>

				<!-- Screen-reader page announcement (kept out of layout; updates when
             pagination refetches so a page change is announced). -->
				<span role="status" aria-live="polite" class="sr-only">{{ pageAnnouncement }}</span>

				<!-- Loading skeleton -->
				<div v-if="pending" class="space-y-4">
					<div
						v-for="i in 3"
						:key="i"
						class="rounded-2xl border border-gray-100 dark:border-gray-800 p-6 space-y-3"
					>
						<div class="h-5 bg-gray-200 dark:bg-gray-800 rounded w-3/4 animate-pulse" />
						<div class="h-3 bg-gray-200 dark:bg-gray-800 rounded w-1/4 animate-pulse" />
						<div class="h-3 bg-gray-200 dark:bg-gray-800 rounded w-full animate-pulse" />
						<div class="h-3 bg-gray-200 dark:bg-gray-800 rounded w-2/3 animate-pulse" />
					</div>
				</div>

				<div v-else-if="error" class="text-center py-16 text-gray-500 dark:text-gray-400">
					<Icon icon="lucide:alert-circle" class="w-12 h-12 mx-auto mb-3 text-gray-300" />
					<p class="mb-4">{{ t("common.state.loadFailed") }}</p>
					<button
						type="button"
						class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
						@click="retryLoad"
					>
						{{ t("common.action.retry") }}
					</button>
				</div>

				<div v-else-if="posts?.items?.length" class="space-y-5">
					<LazyVisible>
						<div class="space-y-5">
							<PostCard v-for="post in posts.items" :key="post.id" :post="post" />

							<!-- Pagination (windowed with ellipsis) -->
							<div
								v-if="posts.pagination.total_pages > 1"
								class="flex items-center justify-center gap-2 mt-8"
							>
								<button
									v-for="(pg, i) in paginationTokens"
									:key="pg === '…' ? `ellipsis-${i}` : pg"
									:disabled="pg === '…' || pg === page"
									:aria-current="pg !== '…' && pg === page ? 'page' : undefined"
									:class="[
										'w-9 h-9 rounded-xl text-sm font-medium transition-all duration-200',
										pg === '…'
											? 'cursor-default text-gray-400 dark:text-gray-500'
											: pg === page
												? 'bg-blue-600 text-white shadow-md shadow-blue-500/20 cursor-default'
												: 'border border-gray-200 dark:border-gray-700 text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-800',
									]"
									@click="pg !== '…' && pg !== posts.pagination.page && fetchPosts(pg)"
								>
									{{ pg }}
								</button>
							</div>
						</div>
					</LazyVisible>
				</div>

				<div v-else class="text-center py-16 text-gray-500 dark:text-gray-400">
					<Icon icon="lucide:file-text" class="w-12 h-12 mx-auto mb-3 text-gray-300" />
					<p>{{ postsEmptyText }}</p>
				</div>
			</div>

			<!-- Sidebar -->
			<aside class="lg:w-72 shrink-0">
				<div class="sticky top-24 space-y-6">
					<!-- Stats card -->
					<div
						class="rounded-2xl bg-gradient-to-br from-blue-50 dark:from-blue-950/50 to-indigo-50 dark:to-indigo-950/50 border border-blue-100 dark:border-blue-900/30 p-5"
					>
						<h3
							class="text-sm font-bold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
						>
							<Icon icon="lucide:activity" class="w-4 h-4 text-blue-500" />
							{{ t("home.sidebar.stats") }}
						</h3>
						<!-- A stats failure must not masquerade as all-zeros here either
                 . -->
						<div
							v-if="statsFailed"
							class="flex items-center gap-2 text-sm text-amber-600 dark:text-amber-400"
						>
							<Icon
								icon="lucide:alert-triangle"
								class="w-4 h-4 shrink-0"
								aria-hidden="true"
								role="presentation"
							/>
							<span>{{ t("home.stats.retry") }}</span>
							<button
								type="button"
								class="px-2 py-1 rounded-lg text-xs font-medium border border-amber-300 dark:border-amber-700 text-amber-700 dark:text-amber-300 hover:bg-amber-100 dark:hover:bg-amber-900/40 transition-colors"
								@click="() => refreshStats()"
							>
								{{ t("common.action.retry") }}
							</button>
						</div>
						<div v-else class="space-y-3">
							<div
								v-for="stat in sidebarStats"
								:key="stat.labelKey"
								class="flex items-center justify-between text-sm"
							>
								<span class="text-gray-500 dark:text-gray-400">{{ t(stat.labelKey) }}</span>
								<span class="font-semibold text-gray-900 dark:text-gray-100">{{ stat.value }}</span>
							</div>
						</div>
					</div>

					<!-- Browse by category / tag -->
					<div class="rounded-2xl border border-gray-100 dark:border-gray-800 p-5">
						<h3
							class="text-sm font-bold text-gray-900 dark:text-gray-100 mb-3 flex items-center gap-2"
						>
							<Icon icon="lucide:compass" class="w-4 h-4 text-indigo-500" />
							{{ t("home.sidebar.browse") }}
						</h3>

						<h4 class="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase mb-2">
							{{ t("home.sidebar.browseCategories") }}
						</h4>
						<!-- A taxonomy failure must not masquerade as "no categories yet":
                 offer the retry instead. -->
						<div v-if="categories?.length" class="flex flex-wrap gap-2 mb-4">
							<NuxtLink
								v-for="cat in categories"
								:key="cat.id"
								:to="{
									query: {
										category_id: String(cat.id),
										page: '1',
										...(language ? { lang: language } : {}),
									},
								}"
								class="px-3 py-1 rounded-full text-xs font-medium transition-all duration-200"
								:class="
									categoryId === cat.id
										? 'bg-gradient-to-r from-purple-500 to-indigo-500 text-white shadow-md'
										: 'bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300 hover:bg-purple-100 dark:hover:bg-purple-900/40 hover:text-purple-600'
								"
							>
								{{ cat.name }}
							</NuxtLink>
						</div>
						<div
							v-else-if="taxonomyFailed"
							class="mb-4 flex items-center gap-2 text-sm text-amber-600 dark:text-amber-400"
						>
							<Icon
								icon="lucide:triangle-alert"
								class="w-4 h-4 shrink-0"
								aria-hidden="true"
								role="presentation"
							/>
							{{ t("home.sidebar.loadFailed") }}
							<button
								type="button"
								class="px-2 py-1 rounded-lg text-xs font-medium border border-amber-300 dark:border-amber-700 text-amber-700 dark:text-amber-300 hover:bg-amber-100 dark:hover:bg-amber-900/40 transition-colors"
								@click="retryTaxonomy"
							>
								{{ t("common.action.retry") }}
							</button>
						</div>
						<div v-else class="mb-4 text-sm text-gray-500 dark:text-gray-400">
							{{ t("home.sidebar.noCategories") }}
						</div>

						<h4 class="text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase mb-2">
							{{ t("home.sidebar.browseTags") }}
						</h4>
						<div v-if="tags?.length" class="flex flex-wrap gap-2">
							<NuxtLink
								v-for="tag in tags"
								:key="tag.id"
								:to="{
									query: {
										tag_id: String(tag.id),
										page: '1',
										...(language ? { lang: language } : {}),
									},
								}"
								class="px-3 py-1 rounded-full text-xs font-medium transition-all duration-200"
								:class="
									tagId === tag.id
										? 'bg-gradient-to-r from-pink-500 to-rose-500 text-white shadow-md'
										: 'bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-300 hover:bg-pink-100 dark:hover:bg-pink-900/40 hover:text-pink-600'
								"
							>
								#{{ tag.name }}
							</NuxtLink>
						</div>
						<div
							v-else-if="taxonomyFailed"
							class="flex items-center gap-2 text-sm text-amber-600 dark:text-amber-400"
						>
							<Icon
								icon="lucide:triangle-alert"
								class="w-4 h-4 shrink-0"
								aria-hidden="true"
								role="presentation"
							/>
							{{ t("home.sidebar.tagsLoadFailed") }}
						</div>
						<div v-else class="text-sm text-gray-500 dark:text-gray-400">
							{{ t("home.sidebar.noTags") }}
						</div>
					</div>

					<!-- Quick links -->
					<div class="rounded-2xl border border-gray-100 dark:border-gray-800 p-5">
						<h3
							class="text-sm font-bold text-gray-900 dark:text-gray-100 mb-3 flex items-center gap-2"
						>
							<Icon icon="lucide:compass" class="w-4 h-4 text-blue-500" />
							{{ t("home.sidebar.quickNav") }}
						</h3>
						<div class="space-y-1">
							<NuxtLink
								to="/"
								class="flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-800 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								<Icon icon="lucide:home" class="w-3.5 h-3.5" />{{ t("common.nav.home") }}
							</NuxtLink>
							<NuxtLink
								to="/about"
								class="flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-800 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								<Icon icon="lucide:user" class="w-3.5 h-3.5" />{{ t("common.nav.about") }}
							</NuxtLink>
							<NuxtLink
								to="/search"
								class="flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-800 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								<Icon icon="lucide:search" class="w-3.5 h-3.5" />{{ t("common.nav.search") }}
							</NuxtLink>
							<a
								href="https://github.com/pplmx/x-blog"
								target="_blank"
								rel="noopener noreferrer"
								class="flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-gray-600 dark:text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-800 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
							>
								<Icon icon="lucide:github" class="w-3.5 h-3.5" />{{ t("common.nav.github") }}
							</a>
						</div>
					</div>
				</div>
			</aside>
		</div>
	</div>
</template>
