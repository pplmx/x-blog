<script setup lang="ts">
import { computed, ref } from "vue";
import { type ArchiveEntry, usePostArchive, usePosts } from "~~/api/public/posts";
import { effectivePublishTs, formatPostDate } from "~~/composables/apiDate";
import { scrollToPageTop } from "~~/composables/scrollToTop";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { paginationPages } from "~~/composables/usePagination";
import { useSeo } from "~~/composables/useSeo";
import LanguageFilter from "~~/components/LanguageFilter.vue";

const { t, locale } = useLang();
const route = useRoute();
const { language } = useContentLanguageFilter();
// Reactive sources so SPA navigation that changes only query params
// (year / month / page) refetches — the computed URL drives useFetch.
const year = computed(() =>
	route.query.year ? Number.parseInt(String(route.query.year), 10) : undefined,
);
const month = computed(() =>
	route.query.month ? Number.parseInt(String(route.query.month), 10) : undefined,
);
const page = computed(() => (route.query.page ? Number.parseInt(String(route.query.page), 10) : 1));

// Only fetch posts when a year/month is actually selected (index view has no
// post list). `enabled: false` makes Nuxt skip the request without firing it.
const hasPeriod = computed(() => !!year.value || !!month.value);

// The posts endpoint only accepts years 2000–2100 and months 1–12
// (`backend/nova/app/routers/posts.py`). A hand-edited or stale deep link
// outside that range would 422, which the page rendered as a load failure with
// a Retry button that can never succeed. Treat it as an empty period instead of
// asking the API. NaN (from `?year=abc`) already falls out via `hasPeriod`.
const MIN_ARCHIVE_YEAR = 2000;
const MAX_ARCHIVE_YEAR = 2100;
const periodIsValid = computed(() => {
	if (
		year.value !== undefined &&
		(!Number.isInteger(year.value) ||
			year.value < MIN_ARCHIVE_YEAR ||
			year.value > MAX_ARCHIVE_YEAR)
	) {
		return false;
	}
	if (month.value === undefined) return true;
	// Month alone is a valid filter (`/archive?month=3`), so it must be validated
	// independently — a month-only link previously skipped this guard and 422'd.
	return Number.isInteger(month.value) && month.value >= 1 && month.value <= 12;
});

// Year/month/page filters mirror the previous URL construction: `withQuery`
// omits undefined values, so page 1, an empty year, or an empty month leave no
// trailing query params behind.
const postsFilters = computed(() => ({
	year: year.value,
	month: month.value,
	page: page.value > 1 ? page.value : undefined,
	language: language.value,
}));
const archiveFilters = computed(() => ({ language: language.value }));

const {
	data: archive,
	pending: archivePending,
	error: archiveError,
	refresh: refreshArchive,
} = await usePostArchive(archiveFilters);
const {
	data: posts,
	pending: postsPending,
	error: postsError,
	refresh: refreshPosts,
} = await usePosts(postsFilters, {
	enabled: computed(() => hasPeriod.value && periodIsValid.value),
});
// The archive-index fetch and the posts fetch are independent. A year→month SPA
// navigation refetches only the posts (the archive URL never changes), so the
// index view must NOT be gated on the combined pending — it would flash a
// whole-page skeleton and unmount the year/month list on every switch. Gate the
// index view on the archive fetch alone, and the period view's results region
// on the posts pending/error instead (search.vue pattern).
function retryArchive() {
	void refreshArchive();
}
function retryPosts() {
	void refreshPosts();
}

// Paging from the bottom of the grid swaps it in place; return the reader to
// the top so the new page is visible above the fold (same behaviour the home
// feed established for its pagination).
function goToPage(pg: number | string) {
	navigateTo({
		query: {
			...(year.value ? { year: String(year.value) } : {}),
			...(month.value ? { month: String(month.value) } : {}),
			...(language.value ? { lang: language.value } : {}),
			page: pg,
		},
	});
	scrollToPageTop();
}

const archiveEmptyText = computed(() =>
	language.value ? t(`languageFilter.empty.${language.value}`) : t("archive.empty"),
);
const archivePostsEmptyText = computed(() =>
	language.value ? t(`languageFilter.empty.${language.value}`) : t("archive.postsEmpty"),
);
const archiveIndexHref = computed(() =>
	language.value ? `/archive?lang=${language.value}` : "/archive",
);
function archiveLinkQuery(extra: Record<string, string>): Record<string, string> {
	return { ...extra, ...(language.value ? { lang: language.value } : {}) };
}

// Group flat (year, month, count) buckets into years, newest first.
const years = computed<{ year: number; months: ArchiveEntry[] }[]>(() => {
	const map = new Map<number, ArchiveEntry[]>();
	for (const entry of archive.value ?? []) {
		const list = map.get(entry.year) ?? [];
		list.push(entry);
		map.set(entry.year, list);
	}
	return [...map.entries()]
		.sort((a, b) => b[0] - a[0])
		.map(([year, months]) => ({ year, months: months.sort((a, b) => b.month - a.month) }));
});

// Bar widths are relative to the busiest month, so a timeline row reads as a
// volume cue instead of a lone number. Guarded at 1 to avoid dividing by zero
// on an empty archive.
const maxMonthCount = computed(() =>
	Math.max(1, ...years.value.flatMap((y) => y.months.map((m) => m.count))),
);
function yearTotal(months: ArchiveEntry[]): number {
	return months.reduce((sum, m) => sum + m.count, 0);
}

/** Localized month name; the year lives in the section heading above. */
function monthName(month: number): string {
	// locale is a Ref — comparing the ref itself to "zh" was always false and
	// rendered English month names in the Chinese UI.
	return new Date(Date.UTC(2000, month - 1, 1)).toLocaleString(
		locale.value === "zh" ? "zh-CN" : "en-US",
		{ month: "long" },
	);
}

// Archive index narrowing filter (survey finding): on a multi-year blog the
// year/month pill stack is long and unscannable with no way to jump — the
// exact problem tags/categories fixed. Filter the month pills by
// label/years text (localized label + year/month digits).
const archiveQuery = ref("");
const filteredYears = computed<{ year: number; months: ArchiveEntry[] }[]>(() => {
	const q = archiveQuery.value.trim().toLowerCase();
	if (!q) return years.value;
	const label = (m: ArchiveEntry) =>
		new Date(Date.UTC(m.year, m.month - 1, 1)).toLocaleString(
			locale.value === "zh" ? "zh-CN" : "en-US",
			{ month: "long" },
		);
	const matches = (m: ArchiveEntry) =>
		label(m).toLowerCase().includes(q) || String(m.year).includes(q) || String(m.month).includes(q);
	return years.value
		.map((y) => ({ year: y.year, months: y.months.filter(matches) }))
		.filter((y) => y.months.length > 0);
});

// Look up month label for display/SEO. Always returns a string so the i18n
// translator receives a concrete value (never undefined).
const monthLabel = computed(() => {
	if (!month.value) return "";
	return new Date(Date.UTC(2000, month.value - 1, 1)).toLocaleString(
		locale.value === "zh" ? "zh-CN" : "en-US",
		{ month: "long" },
	);
});

// Flatten the year buckets into one chronologically-ordered list of months that
// actually hold posts, newest first — the navigation bounds for paging between
// archive months. Ordering derived from `years` (already grouped/sorted).
const populatedMonths = computed<{ year: number; month: number }[]>(() =>
	years.value.flatMap((y) => y.months.map((m) => ({ year: y.year, month: m.month }))),
);

// Adjacent-month navigation (deep-dive finding): a selected month view
// previously dead-ended in a single "back to all" link — paging chronologically
// meant back → scan the pills → click each time. Now compute the previous and
// next month that actually has posts and link them directly, preserving the
// period query, so a reader browsing old content steps month-to-month. The link
// is omitted when there is no month with content in that direction (the archive
// bounds). monthLabel reuses the same UTC-locale formatting as the index pills.
const prevAdjacent = computed(() => {
	if (month.value == null) return null;
	const idx = populatedMonths.value.findIndex(
		(p) => p.year === year.value && p.month === month.value,
	);
	if (idx < 0 || idx >= populatedMonths.value.length - 1) return null;
	return populatedMonths.value[idx + 1];
});
const nextAdjacent = computed(() => {
	if (month.value == null) return null;
	const idx = populatedMonths.value.findIndex(
		(p) => p.year === year.value && p.month === month.value,
	);
	if (idx <= 0) return null;
	return populatedMonths.value[idx - 1];
});

function adjacentLabel(p: { year: number; month: number } | null): string {
	if (!p) return "";
	return new Date(Date.UTC(p.year, p.month - 1, 1)).toLocaleString(
		locale.value === "zh" ? "zh-CN" : "en-US",
		{ month: "long", year: "numeric" },
	);
}

// Windowed, ellipsis-aware pagination buttons (same pattern as home/search):
// a month with 50+ pages of posts must not render one button per page.
const paginationTokens = computed(() =>
	paginationPages(posts.value?.pagination?.total_pages ?? 0, posts.value?.pagination?.page ?? 1),
);

// Screen-reader page announcement: pagination
// swaps the list in place, which is invisible to assistive tech — announce the
// landed page when it changes.
const pageAnnouncement = computed(() =>
	t("common.state.pageAnnounce", { page: posts.value?.pagination?.page ?? page.value }),
);

// A stale/out-of-range page deep link (e.g. /archive?year=2020&month=1&page=999
// after posts were deleted) would otherwise render the "no posts" empty state
// while earlier pages still hold content — clamp back to the last real page
// once pagination is known, preserving the year/month period (home/search
// already do this; deep-dive finding). Loop-safe: the clamp target is
// valid by construction, so the refetch settles on total_pages === page.
watch(
	() => posts.value?.pagination,
	(p) => {
		const requested = Number.parseInt(String(route.query.page), 10);
		if (!p || Number.isNaN(requested) || requested < 2) return;
		const last = p.total_pages ?? 1;
		if (requested > last && last >= 1) {
			navigateTo({
				query: {
					...(year.value ? { year: String(year.value) } : {}),
					...(month.value ? { month: String(month.value) } : {}),
					...(language.value ? { lang: language.value } : {}),
					page: String(last),
				},
				replace: true,
			});
		}
	},
);

// Build the archive page's canonical path for a given page: page 1 of the bare
// archive drops stray query, and a selected period stays URL-visible so the
// month view is its own canonical page (never merged onto the index stub —
// deep-dive finding).
function archivePagePath(pg: number): string {
	const parts: string[] = [];
	if (year.value) parts.push(`year=${year.value}`);
	if (month.value) parts.push(`month=${month.value}`);
	if (language.value) parts.push(`lang=${language.value}`);
	if (hasPeriod.value && pg > 1) parts.push(`page=${pg}`);
	return parts.length > 0 ? `/archive?${parts.join("&")}` : "/archive";
}

useSeo(() => ({
	title: hasPeriod.value
		? t("archive.monthTitle", { year: year.value ?? "", month: monthLabel.value })
		: t("archive.title"),
	description: hasPeriod.value
		? t("archive.monthDesc", { year: year.value ?? "", month: monthLabel.value })
		: t("archive.desc"),
	path: archivePagePath(page.value || 1),
	locale: locale.value,
	pagination: hasPeriod.value
		? {
				page: page.value || 1,
				totalPages: posts.value?.pagination?.total_pages ?? 1,
				pagePath: archivePagePath,
			}
		: undefined,
}));
</script>

<template>
	<div class="max-w-5xl mx-auto">
		<!-- Archive index view (no year/month selected). Gates on the archive
         fetch alone: the index URL never changes on year→month SPA navigation,
         so this branch stays mounted instead of flashing a whole-page skeleton
         the way the combined pending/error did (which also unmounted the
         year/month list mid-refetch). -->
		<div v-if="!hasPeriod">
			<div v-if="archivePending" class="space-y-4" role="status" aria-busy="true">
				<div class="bg-gray-100 dark:bg-gray-800 animate-pulse h-8 rounded-lg mb-4 w-1/3" />
				<div class="space-y-2">
					<div
						v-for="i in 6"
						:key="i"
						class="bg-gray-100 dark:bg-gray-800 animate-pulse h-4 rounded w-2/3"
					/>
				</div>
			</div>

			<!-- Index load failed — distinct from "empty": never tell the reader the
           archive has no years when we simply couldn't load it. -->
			<div v-else-if="archiveError" class="text-center py-12" role="alert">
				<p class="text-gray-500 dark:text-gray-400 mb-4">{{ t("common.state.loadFailed") }}</p>
				<button
					type="button"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="retryArchive"
				>
					{{ t("common.action.retry") }}
				</button>
			</div>

			<div v-else class="space-y-8">
				<div>
					<div class="flex flex-wrap items-center justify-between gap-3 mb-2">
						<h1
							class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
						>
							{{ t("archive.title") }}
						</h1>
						<LanguageFilter />
					</div>
					<p class="text-gray-500 dark:text-gray-400">
						{{ t("archive.desc") }}
					</p>
				</div>

				<div v-if="years.length" class="space-y-6">
					<!-- Narrowing filter (survey finding): matches the tags/categories
               filter the fix added — a long multi-year archive is
               otherwise unscannable. Rendered only when there is something to
               filter. -->
					<div class="relative max-w-sm">
						<Icon
							icon="lucide:search"
							class="absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400 pointer-events-none"
						/>
						<input
							v-model="archiveQuery"
							type="search"
							:placeholder="t('archive.searchPlaceholder')"
							:aria-label="t('archive.searchAria')"
							class="w-full pl-10 pr-4 py-2.5 border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-xl focus:outline-none focus:ring-2 focus:ring-purple-500 transition-colors"
						/>
					</div>
					<p
						v-if="archiveQuery.trim() && filteredYears.length === 0"
						class="text-sm text-gray-500 dark:text-gray-400"
					>
						{{ t("archive.noResults") }}
					</p>

					<section v-for="y in filteredYears" :key="y.year">
						<div class="mb-3 flex items-baseline justify-between gap-3">
							<h2 class="text-xl font-bold text-gray-800 dark:text-gray-100">
								{{ y.year }}
							</h2>
							<span class="text-sm tabular-nums text-gray-500 dark:text-gray-400">
								{{ t("archive.countLabel", { count: yearTotal(y.months) }) }}
							</span>
						</div>
						<div class="space-y-2">
							<NuxtLink
								v-for="m in y.months"
								:key="m.month"
								:to="{
									query: archiveLinkQuery({ year: String(m.year), month: String(m.month) }),
								}"
								:aria-label="`${monthName(m.month)} · ${t('archive.countLabel', { count: m.count })}`"
								class="group flex items-center gap-4 rounded-xl border border-gray-100 px-4 py-3 transition-colors hover:border-purple-200 hover:bg-purple-50/60 dark:border-gray-800 dark:hover:border-purple-900 dark:hover:bg-purple-950/30"
							>
								<span class="w-16 shrink-0 text-sm font-medium text-gray-700 dark:text-gray-200">
									{{ monthName(m.month) }}
								</span>
								<span
									class="h-2 flex-1 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800"
									aria-hidden="true"
								>
									<span
										class="block h-full rounded-full bg-gradient-to-r from-purple-500 to-indigo-500"
										:style="{
											width: `${Math.max(4, Math.round((m.count / maxMonthCount) * 100))}%`,
										}"
									/>
								</span>
								<span
									class="archive-count w-8 shrink-0 text-right text-sm font-semibold tabular-nums text-gray-600 dark:text-gray-300"
								>
									{{ m.count }}
								</span>
								<Icon
									icon="lucide:arrow-right"
									class="h-4 w-4 shrink-0 text-gray-300 opacity-0 transition-opacity group-hover:opacity-100 dark:text-gray-600"
								/>
							</NuxtLink>
						</div>
					</section>
				</div>

				<div v-else class="text-center py-12 text-gray-500">
					{{ archiveEmptyText }}
				</div>
			</div>
		</div>

		<!-- Posts for a selected year/month. Chrome — back link, adjacent-month
         navigation, title, count — stays mounted across year/month SPA
         navigation; only the posts region below reflects pending/error, so a
         period switch refreshes the list without the header flickering away
         (search.vue pattern). -->
		<div v-else>
			<div class="mb-8">
				<div class="flex items-center justify-between gap-3 mb-4">
					<NuxtLink
						:to="archiveIndexHref"
						class="inline-flex items-center gap-1.5 text-sm text-gray-500 hover:text-purple-600 transition-colors"
					>
						<Icon icon="lucide:arrow-left" class="w-4 h-4" />
						{{ t("archive.backToAll") }}
					</NuxtLink>
					<!-- Adjacent-month navigation: the selected-month view used
               to dead-end in "back to all" — step to the previous/next month
               that actually has posts directly, bounded at the archive ends. -->
					<div class="flex items-center gap-2">
						<NuxtLink
							v-if="prevAdjacent"
							:to="{
								query: archiveLinkQuery({
									year: String(prevAdjacent.year),
									month: String(prevAdjacent.month),
								}),
							}"
							class="inline-flex items-center gap-1 text-sm text-gray-500 hover:text-purple-600 transition-colors"
						>
							<Icon icon="lucide:chevron-left" class="w-4 h-4" />
							{{ adjacentLabel(prevAdjacent) }}
						</NuxtLink>
						<NuxtLink
							v-if="nextAdjacent"
							:to="{
								query: archiveLinkQuery({
									year: String(nextAdjacent.year),
									month: String(nextAdjacent.month),
								}),
							}"
							class="inline-flex items-center gap-1 text-sm text-gray-500 hover:text-purple-600 transition-colors text-right"
						>
							{{ adjacentLabel(nextAdjacent) }}
							<Icon icon="lucide:chevron-right" class="w-4 h-4" />
						</NuxtLink>
					</div>
				</div>
				<div class="flex flex-wrap items-center justify-between gap-3">
					<h1
						class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
					>
						{{ t("archive.monthTitle", { year: year ?? "", month: monthLabel }) }}
					</h1>
					<LanguageFilter />
				</div>
				<p class="text-gray-500 dark:text-gray-400 mt-1">
					{{ t("archive.countLabel", { count: posts?.pagination?.total ?? 0 }) }}
				</p>
			</div>

			<!-- Posts region: only this swaps on pending/error — the chrome above
           stays mounted while a year→month (or page) navigation refetches. -->
			<span role="status" aria-live="polite" class="sr-only">{{ pageAnnouncement }}</span>
			<div v-if="postsPending" class="space-y-4">
				<div class="bg-gray-100 dark:bg-gray-800 animate-pulse h-8 rounded-lg mb-4 w-1/3" />
				<div class="space-y-2">
					<div
						v-for="i in 6"
						:key="i"
						class="bg-gray-100 dark:bg-gray-800 animate-pulse h-4 rounded w-2/3"
					/>
				</div>
			</div>

			<!-- Out-of-range deep link (?year=1900, ?month=13): the API accepts
           only 2000–2100 / 1–12, so this is not a load failure — show the empty
           period with the period view's back-to-archive link above. -->
			<div v-else-if="!periodIsValid" class="text-center py-12 text-gray-500 dark:text-gray-400">
				{{ archivePostsEmptyText }}
			</div>

			<!-- Posts load failed — distinct from "empty": never tell the reader this
           period has no posts when we simply couldn't load them. -->
			<div v-else-if="postsError" class="text-center py-12" role="alert">
				<p class="text-gray-500 dark:text-gray-400 mb-4">{{ t("common.state.loadFailed") }}</p>
				<button
					type="button"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="retryPosts"
				>
					{{ t("common.action.retry") }}
				</button>
			</div>

			<!-- Posts list -->
			<div v-else-if="posts?.items?.length" class="space-y-6">
				<div
					v-for="post in posts.items"
					:key="post.id"
					class="rounded-xl border border-gray-200 bg-white p-6 shadow-sm transition-shadow hover:shadow-md dark:border-gray-800 dark:bg-gray-900"
				>
					<NuxtLink :to="`/posts/${post.slug}`" class="text-xl font-bold hover:text-purple-600">
						{{ post.title }}
					</NuxtLink>
					<p v-if="post.excerpt" class="text-gray-600 dark:text-gray-300 mt-2 line-clamp-2">
						{{ post.excerpt }}
					</p>
					<div class="flex gap-4 mt-3 text-sm text-gray-500 dark:text-gray-400">
						<span v-if="post.category">
							{{ post.category.name }}
						</span>
						<span>
							{{ formatPostDate(effectivePublishTs(post), locale) }}
						</span>
						<span>{{ t("archive.views", { count: post.views }) }}</span>
					</div>
				</div>

				<!-- Pagination (windowed with ellipsis, matching home/search) -->
				<div
					v-if="posts && posts.pagination.total_pages > 1"
					class="flex items-center justify-center gap-2 mt-8"
				>
					<button
						v-for="(pg, i) in paginationTokens"
						:key="pg === '…' ? `ellipsis-${i}` : pg"
						:disabled="pg === '…' || pg === page"
						:aria-current="pg !== '…' && pg === page ? 'page' : undefined"
						:class="[
							'px-3 py-1 rounded transition-colors',
							pg === '…'
								? 'cursor-default text-gray-400'
								: pg === page
									? 'bg-purple-600 text-white cursor-default'
									: 'border dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800',
						]"
						@click="pg !== '…' && pg !== page && goToPage(pg)"
					>
						{{ pg }}
					</button>
				</div>
			</div>

			<!-- Empty posts -->
			<div v-else class="text-center py-12 text-gray-500">
				{{ archivePostsEmptyText }}
			</div>
		</div>
	</div>
</template>
