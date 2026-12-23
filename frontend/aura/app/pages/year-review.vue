<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";

import type { ReaderYearReview } from "~~/api/reader/history";
import { getReaderYearReview } from "~~/api/reader/history";
import { browserTimezone } from "~~/composables/apiDate";
import { localeTag } from "~~/composables/i18n";
import { useHydrated } from "~~/composables/useHydrated";
import { useLatestRequest } from "~~/composables/useLatestRequest";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { useReaderStaleSession } from "~~/composables/useReaderStaleSession";
import { useSeo } from "~~/composables/useSeo";

const { t, locale } = useLang();
const { isAuthenticated } = useReaderAuth();
const { handleStaleSession } = useReaderStaleSession();
const route = useRoute();

useSeo(() => ({
	title: t("yearReview.seoTitle"),
	description: t("yearReview.seoDesc"),
	path: "/year-review",
	// Private reader review: crawlers only ever see the signed-out shell.
	noindex: true,
}));

const hydrated = useHydrated();
const review = ref<ReaderYearReview | null>(null);
const loading = ref(false);
const loadFailed = ref(false);
const activeYear = ref<number | null>(null);
const reviewRequest = useLatestRequest();

function parseYearQuery(value: unknown): number | undefined {
	if (typeof value !== "string") return undefined;
	const year = Number(value);
	return Number.isInteger(year) && year >= 2000 && year <= 2100 ? year : undefined;
}

async function loadYear(year?: number): Promise<void> {
	if (!isAuthenticated.value) return;
	const seq = reviewRequest.start();
	loading.value = true;
	loadFailed.value = false;
	try {
		const data = await getReaderYearReview(year, browserTimezone());
		if (!reviewRequest.isCurrent(seq)) return;
		review.value = data;
		activeYear.value = data.year;
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		if (!reviewRequest.isCurrent(seq)) return;
		loadFailed.value = true;
	} finally {
		if (reviewRequest.isCurrent(seq)) loading.value = false;
	}
}

onMounted(() => {
	if (isAuthenticated.value) void loadYear(parseYearQuery(route.query.year));
});

watch(isAuthenticated, (authed) => {
	if (!hydrated.value) return;
	if (authed) {
		if (!review.value && !loading.value) void loadYear(parseYearQuery(route.query.year));
	} else {
		reviewRequest.invalidate();
		review.value = null;
		loading.value = false;
		loadFailed.value = false;
		activeYear.value = null;
	}
});

watch(
	() => route.query.year,
	(value) => {
		if (!hydrated.value || !isAuthenticated.value) return;
		const year = parseYearQuery(value);
		if (year !== undefined && year !== activeYear.value) void loadYear(year);
	},
);

function retry(): void {
	void loadYear(parseYearQuery(route.query.year) ?? activeYear.value ?? undefined);
}

function changeYear(event: Event): void {
	const year = Number((event.target as HTMLSelectElement).value);
	if (!Number.isInteger(year) || year === activeYear.value) return;
	activeYear.value = year;
	void loadYear(year);
	void navigateTo({ query: { ...route.query, year: String(year) } }, { replace: true });
}

const availableYears = computed(() => {
	const years = new Set<number>(review.value?.available_years ?? []);
	if (activeYear.value) years.add(activeYear.value);
	return [...years].sort((a, b) => b - a);
});

const monthLabels = computed(() =>
	Array.from({ length: 12 }, (_, index) =>
		new Intl.DateTimeFormat(localeTag(locale.value), {
			month: "short",
			timeZone: "UTC",
		}).format(new Date(Date.UTC(2024, index, 1))),
	),
);

const maxMonthCount = computed(() => Math.max(1, ...(review.value?.monthly_counts ?? [])));

function monthLabel(index: number): string {
	return monthLabels.value[index] ?? "";
}

function monthBarHeight(count: number): string {
	if (count <= 0) return "4%";
	return `${Math.max(10, Math.round((count / maxMonthCount.value) * 100))}%`;
}

function languageName(code: string): string {
	if (code === "zh") return t("post.languageZh");
	if (code === "en") return t("post.languageEn");
	return code;
}
</script>

<template>
	<div class="max-w-4xl mx-auto px-4 py-8 sm:py-12">
		<div v-if="!hydrated" class="space-y-4" aria-hidden="true">
			<div class="h-8 w-56 rounded-lg bg-gray-100 dark:bg-gray-800 animate-pulse" />
			<div class="h-32 rounded-2xl bg-gray-100 dark:bg-gray-800 animate-pulse" />
		</div>

		<div
			v-else-if="!isAuthenticated"
			class="rounded-2xl border border-gray-100 dark:border-gray-800 p-8 text-center"
		>
			<Icon
				icon="lucide:sparkles"
				class="w-10 h-10 text-violet-500 mx-auto mb-3"
				aria-hidden="true"
			/>
			<p class="text-gray-600 dark:text-gray-300 mb-4">{{ t("yearReview.signInPrompt") }}</p>
			<NuxtLink
				to="/login?redirect=/year-review"
				class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-violet-600 hover:bg-violet-700 transition-colors"
			>
				{{ t("yearReview.signInLink") }}
			</NuxtLink>
		</div>

		<template v-else>
			<div class="flex flex-wrap items-start justify-between gap-4 mb-8">
				<div>
					<NuxtLink
						to="/history"
						class="inline-flex items-center gap-1.5 text-sm text-gray-500 dark:text-gray-400 hover:text-violet-600 dark:hover:text-violet-400 transition-colors mb-3"
					>
						<Icon icon="lucide:arrow-left" class="w-4 h-4" />
						{{ t("yearReview.backToHistory") }}
					</NuxtLink>
					<h1
						class="text-2xl sm:text-3xl font-bold text-gray-900 dark:text-gray-100 flex flex-wrap items-center gap-2"
					>
						<Icon icon="lucide:sparkles" class="w-7 h-7 text-violet-500" />
						{{ t("yearReview.title") }}
						<span
							v-if="review"
							data-testid="year-review-year"
							class="text-violet-600 dark:text-violet-400"
							>{{ review.year }}</span
						>
					</h1>
					<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
						{{ t("yearReview.subtitle") }}
					</p>
				</div>
				<label v-if="availableYears.length" class="flex items-center gap-2 text-sm">
					<span class="sr-only">{{ t("yearReview.yearSelectLabel") }}</span>
					<select
						data-testid="year-review-select"
						:value="activeYear ?? review?.year"
						:aria-label="t('yearReview.yearSelectLabel')"
						class="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 px-3 py-2 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-violet-500"
						@change="changeYear"
					>
						<option v-for="year in availableYears" :key="year" :value="year">
							{{ year }}
						</option>
					</select>
				</label>
			</div>

			<div
				v-if="loading"
				role="status"
				class="flex items-center gap-2 text-sm text-gray-500 dark:text-gray-400 py-12"
			>
				<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
				{{ t("yearReview.loading") }}
			</div>

			<div
				v-else-if="loadFailed"
				class="rounded-2xl border border-red-200 dark:border-red-800 bg-red-50/60 dark:bg-red-900/20 p-6 text-center"
			>
				<p role="alert" class="text-sm text-red-700 dark:text-red-300">
					{{ t("yearReview.loadFailed") }}
				</p>
				<button
					type="button"
					class="mt-4 inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="retry"
				>
					<Icon icon="lucide:refresh-cw" class="w-4 h-4" />
					{{ t("yearReview.retry") }}
				</button>
			</div>

			<template v-else-if="review">
				<div
					v-if="review.total_posts === 0"
					data-testid="year-review-empty"
					class="rounded-2xl border border-gray-100 dark:border-gray-800 p-10 text-center"
				>
					<Icon
						icon="lucide:book-open"
						class="w-10 h-10 text-gray-300 dark:text-gray-600 mx-auto mb-3"
						aria-hidden="true"
					/>
					<p class="text-gray-500 dark:text-gray-400">{{ t("yearReview.empty") }}</p>
					<NuxtLink
						to="/"
						class="mt-4 inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					>
						{{ t("yearReview.emptyAction") }}
					</NuxtLink>
				</div>

				<template v-else>
					<div class="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
						<div
							data-testid="year-review-posts"
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-violet-50 to-transparent dark:from-violet-900/20"
						>
							<p
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-1"
							>
								{{ t("yearReview.postsRead") }}
							</p>
							<p class="text-3xl font-bold text-gray-900 dark:text-gray-100">
								{{ review.total_posts }}
							</p>
						</div>
						<div
							data-testid="year-review-minutes"
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-blue-50 to-transparent dark:from-blue-900/20"
						>
							<p
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-1"
							>
								{{ t("yearReview.readingMinutes") }}
							</p>
							<p class="text-3xl font-bold text-gray-900 dark:text-gray-100">
								{{ review.total_reading_minutes }}
							</p>
						</div>
						<div
							data-testid="year-review-active-days"
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-emerald-50 to-transparent dark:from-emerald-900/20"
						>
							<p
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-1"
							>
								{{ t("yearReview.activeDays") }}
							</p>
							<p class="text-3xl font-bold text-gray-900 dark:text-gray-100">
								{{ review.active_days }}
							</p>
						</div>
						<div
							data-testid="year-review-streak"
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-amber-50 to-transparent dark:from-amber-900/20"
						>
							<p
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-1"
							>
								{{ t("yearReview.longestStreak") }}
							</p>
							<p class="text-3xl font-bold text-gray-900 dark:text-gray-100">
								{{ review.longest_streak }}
								<span class="text-base font-medium text-gray-500 dark:text-gray-400 ml-1">{{
									t("yearReview.days")
								}}</span>
							</p>
						</div>
					</div>

					<div
						class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-blue-50/60 to-transparent dark:from-blue-900/15 mb-6"
					>
						<h2 class="text-sm font-semibold text-gray-800 dark:text-gray-200 mb-4">
							{{ t("yearReview.monthlyTitle") }}
						</h2>
						<div
							role="img"
							:aria-label="t('yearReview.monthlyAria')"
							class="flex items-end gap-2 h-36"
						>
							<div
								v-for="(count, index) in review.monthly_counts"
								:key="index"
								class="flex-1 min-w-0 flex flex-col items-center gap-1"
								:title="t('yearReview.monthlyCount', { month: monthLabel(index), count })"
							>
								<div class="w-full flex-1 flex items-end">
									<div
										class="w-full rounded-t transition-all"
										:class="
											count > 0
												? 'bg-blue-500/80 dark:bg-blue-400/80'
												: 'bg-gray-200 dark:bg-gray-700'
										"
										:style="{ height: monthBarHeight(count) }"
										aria-hidden="true"
									/>
								</div>
								<span class="text-[10px] text-gray-500 dark:text-gray-400 truncate">{{
									monthLabel(index)
								}}</span>
							</div>
						</div>
					</div>

					<div class="grid grid-cols-1 md:grid-cols-3 gap-4 mb-6">
						<div
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-teal-50 to-transparent dark:from-teal-900/20"
						>
							<h2
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-3"
							>
								{{ t("yearReview.topCategories") }}
							</h2>
							<div v-if="review.top_categories.length" class="flex flex-wrap gap-2">
								<span
									v-for="item in review.top_categories"
									:key="item.name"
									class="inline-flex items-center gap-1.5 rounded-full bg-gray-100 dark:bg-gray-800 px-2.5 py-1 text-xs font-medium text-gray-700 dark:text-gray-300"
								>
									{{ item.name }}
									<span class="text-gray-500 dark:text-gray-400">{{ item.count }}</span>
								</span>
							</div>
							<p v-else class="text-sm text-gray-500 dark:text-gray-400">
								{{ t("yearReview.noData") }}
							</p>
						</div>
						<div
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-indigo-50 to-transparent dark:from-indigo-900/20"
						>
							<h2
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-3"
							>
								{{ t("yearReview.topTags") }}
							</h2>
							<div v-if="review.top_tags.length" class="flex flex-wrap gap-2">
								<span
									v-for="item in review.top_tags"
									:key="item.name"
									class="inline-flex items-center gap-1.5 rounded-full bg-gray-100 dark:bg-gray-800 px-2.5 py-1 text-xs font-medium text-gray-700 dark:text-gray-300"
								>
									{{ item.name }}
									<span class="text-gray-500 dark:text-gray-400">{{ item.count }}</span>
								</span>
							</div>
							<p v-else class="text-sm text-gray-500 dark:text-gray-400">
								{{ t("yearReview.noData") }}
							</p>
						</div>
						<div
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-amber-50 to-transparent dark:from-amber-900/20"
						>
							<h2
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-3"
							>
								{{ t("yearReview.topLanguages") }}
							</h2>
							<div v-if="review.top_languages.length" class="flex flex-wrap gap-2">
								<span
									v-for="item in review.top_languages"
									:key="item.language"
									class="inline-flex items-center gap-1.5 rounded-full bg-gray-100 dark:bg-gray-800 px-2.5 py-1 text-xs font-medium text-gray-700 dark:text-gray-300"
								>
									{{ languageName(item.language) }}
									<span class="text-gray-500 dark:text-gray-400">{{ item.count }}</span>
								</span>
							</div>
							<p v-else class="text-sm text-gray-500 dark:text-gray-400">
								{{ t("yearReview.noData") }}
							</p>
						</div>
					</div>

					<div class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800">
						<h2 class="text-sm font-semibold text-gray-800 dark:text-gray-200 mb-4">
							{{ t("yearReview.footprints") }}
						</h2>
						<div class="grid grid-cols-3 gap-4">
							<div class="text-center">
								<p class="text-2xl font-bold text-gray-900 dark:text-gray-100">
									{{ review.highlights_count }}
								</p>
								<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
									{{ t("yearReview.highlights") }}
								</p>
							</div>
							<div class="text-center">
								<p class="text-2xl font-bold text-gray-900 dark:text-gray-100">
									{{ review.bookmarks_count }}
								</p>
								<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
									{{ t("yearReview.bookmarks") }}
								</p>
							</div>
							<div class="text-center">
								<p class="text-2xl font-bold text-gray-900 dark:text-gray-100">
									{{ review.comments_count }}
								</p>
								<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
									{{ t("yearReview.comments") }}
								</p>
							</div>
						</div>
						<p class="mt-5 text-center text-xs text-gray-400 dark:text-gray-500">
							{{ t("yearReview.privateNote") }}
						</p>
					</div>
				</template>
			</template>
		</template>
	</div>
</template>
