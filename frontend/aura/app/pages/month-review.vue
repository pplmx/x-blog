<script setup lang="ts">
/** Private monthly reading review, mirroring the year-in-review page at month granularity. */
import { computed, onMounted, ref, watch } from "vue";

import type { ReaderMonthReview } from "~~/api/reader/history";
import { getReaderMonthReview } from "~~/api/reader/history";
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
	title: t("monthReview.seoTitle"),
	description: t("monthReview.seoDesc"),
	path: "/month-review",
	// Private reader review: crawlers only ever see the signed-out shell.
	noindex: true,
}));

const hydrated = useHydrated();
const review = ref<ReaderMonthReview | null>(null);
const loading = ref(false);
const loadFailed = ref(false);
const activeKey = ref<string | null>(null);
const reviewRequest = useLatestRequest();

function monthKey(year: number, month: number): string {
	return `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}`;
}

function requestedTimezone(): string | undefined {
	const queryTz = route.query.tz;
	return typeof queryTz === "string" && queryTz.trim() ? queryTz.trim() : browserTimezone();
}

function parseMonthQuery(value: unknown): string | undefined {
	if (typeof value !== "string") return undefined;
	const match = /^(\d{4})-(\d{2})$/.exec(value);
	if (!match) return undefined;
	const year = Number(match[1]);
	const month = Number(match[2]);
	return year >= 2000 && year <= 2100 && month >= 1 && month <= 12 ? value : undefined;
}

async function loadMonth(key?: string): Promise<void> {
	if (!isAuthenticated.value) return;
	const seq = reviewRequest.start();
	loading.value = true;
	loadFailed.value = false;
	try {
		let year: number | undefined;
		let month: number | undefined;
		if (key) {
			const [rawYear, rawMonth] = key.split("-");
			year = Number(rawYear);
			month = Number(rawMonth);
		}
		const data = await getReaderMonthReview(year, month, requestedTimezone());
		if (!reviewRequest.isCurrent(seq)) return;
		review.value = data;
		activeKey.value = monthKey(data.year, data.month);
	} catch (cause) {
		if (handleStaleSession(cause)) return;
		if (!reviewRequest.isCurrent(seq)) return;
		loadFailed.value = true;
	} finally {
		if (reviewRequest.isCurrent(seq)) loading.value = false;
	}
}

onMounted(() => {
	if (isAuthenticated.value) void loadMonth(parseMonthQuery(route.query.month));
});

watch(isAuthenticated, (authed) => {
	if (!hydrated.value) return;
	if (authed) {
		if (!review.value && !loading.value) void loadMonth(parseMonthQuery(route.query.month));
	} else {
		reviewRequest.invalidate();
		review.value = null;
		loading.value = false;
		loadFailed.value = false;
		activeKey.value = null;
	}
});

watch(
	() => route.query.month,
	(value) => {
		if (!hydrated.value || !isAuthenticated.value) return;
		const key = parseMonthQuery(value);
		if (key !== undefined && key !== activeKey.value) void loadMonth(key);
	},
);

function retry(): void {
	void loadMonth(parseMonthQuery(route.query.month) ?? activeKey.value ?? undefined);
}

function changeMonth(event: Event): void {
	const key = (event.target as HTMLSelectElement).value;
	if (!key || key === activeKey.value) return;
	activeKey.value = key;
	void loadMonth(key);
	void navigateTo({ query: { ...route.query, month: key } }, { replace: true });
}

const availableMonths = computed(() => {
	const keys = new Set<string>(review.value?.available_months ?? []);
	if (activeKey.value) keys.add(activeKey.value);
	return [...keys].sort().reverse();
});

function formatMonthKey(key: string): string {
	const [year, month] = key.split("-").map(Number);
	return new Intl.DateTimeFormat(localeTag(locale.value), {
		year: "numeric",
		month: "long",
		timeZone: "UTC",
	}).format(new Date(Date.UTC(year ?? 2024, (month ?? 1) - 1, 1)));
}

const activeLabel = computed(() =>
	review.value ? formatMonthKey(monthKey(review.value.year, review.value.month)) : "",
);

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
				icon="lucide:calendar"
				class="w-10 h-10 text-violet-500 mx-auto mb-3"
				aria-hidden="true"
			/>
			<p class="text-gray-600 dark:text-gray-300 mb-4">{{ t("monthReview.signInPrompt") }}</p>
			<NuxtLink
				to="/login?redirect=/month-review"
				class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-violet-600 hover:bg-violet-700 transition-colors"
			>
				{{ t("monthReview.signInLink") }}
			</NuxtLink>
		</div>

		<template v-else>
			<div class="flex flex-wrap items-start justify-between gap-4 mb-8">
				<div>
					<div class="flex flex-wrap items-center gap-x-4 gap-y-1 mb-3">
						<NuxtLink
							to="/history"
							class="inline-flex items-center gap-1.5 text-sm text-gray-500 dark:text-gray-400 hover:text-violet-600 dark:hover:text-violet-400 transition-colors"
						>
							<Icon icon="lucide:arrow-left" class="w-4 h-4" />
							{{ t("monthReview.backToHistory") }}
						</NuxtLink>
						<NuxtLink
							:to="
								review
									? { path: '/year-review', query: { year: String(review.year) } }
									: '/year-review'
							"
							class="inline-flex items-center gap-1.5 text-sm text-gray-500 dark:text-gray-400 hover:text-violet-600 dark:hover:text-violet-400 transition-colors"
						>
							<Icon icon="lucide:sparkles" class="w-4 h-4" />
							{{ t("monthReview.yearReviewLink") }}
						</NuxtLink>
					</div>
					<h1
						class="text-2xl sm:text-3xl font-bold text-gray-900 dark:text-gray-100 flex flex-wrap items-center gap-2"
					>
						<Icon icon="lucide:calendar" class="w-7 h-7 text-violet-500" />
						{{ t("monthReview.title") }}
						<span
							v-if="review"
							data-testid="month-review-label"
							class="text-violet-600 dark:text-violet-400"
							>{{ activeLabel }}</span
						>
					</h1>
					<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
						{{ t("monthReview.subtitle") }}
					</p>
				</div>
				<label v-if="availableMonths.length" class="flex items-center gap-2 text-sm">
					<span class="sr-only">{{ t("monthReview.monthSelectLabel") }}</span>
					<select
						data-testid="month-review-select"
						:value="activeKey ?? (review ? monthKey(review.year, review.month) : '')"
						:aria-label="t('monthReview.monthSelectLabel')"
						class="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 px-3 py-2 text-gray-700 dark:text-gray-200 focus:outline-none focus:ring-2 focus:ring-violet-500"
						@change="changeMonth"
					>
						<option v-for="key in availableMonths" :key="key" :value="key">
							{{ formatMonthKey(key) }}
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
				{{ t("monthReview.loading") }}
			</div>

			<div
				v-else-if="loadFailed"
				class="rounded-2xl border border-red-200 dark:border-red-800 bg-red-50/60 dark:bg-red-900/20 p-6 text-center"
			>
				<p role="alert" class="text-sm text-red-700 dark:text-red-300">
					{{ t("monthReview.loadFailed") }}
				</p>
				<button
					type="button"
					class="mt-4 inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="retry"
				>
					<Icon icon="lucide:refresh-cw" class="w-4 h-4" />
					{{ t("monthReview.retry") }}
				</button>
			</div>

			<template v-else-if="review">
				<div
					v-if="review.total_posts === 0"
					data-testid="month-review-empty"
					class="rounded-2xl border border-gray-100 dark:border-gray-800 p-10 text-center"
				>
					<Icon
						icon="lucide:book-open"
						class="w-10 h-10 text-gray-300 dark:text-gray-600 mx-auto mb-3"
						aria-hidden="true"
					/>
					<p class="text-gray-500 dark:text-gray-400">{{ t("monthReview.empty") }}</p>
					<NuxtLink
						to="/"
						class="mt-4 inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					>
						{{ t("monthReview.emptyAction") }}
					</NuxtLink>
				</div>

				<template v-else>
					<div class="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
						<div
							data-testid="month-review-posts"
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-violet-50 to-transparent dark:from-violet-900/20"
						>
							<p
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-1"
							>
								{{ t("monthReview.postsRead") }}
							</p>
							<p class="text-3xl font-bold text-gray-900 dark:text-gray-100">
								{{ review.total_posts }}
							</p>
						</div>
						<div
							data-testid="month-review-minutes"
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-blue-50 to-transparent dark:from-blue-900/20"
						>
							<p
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-1"
							>
								{{ t("monthReview.readingMinutes") }}
							</p>
							<p class="text-3xl font-bold text-gray-900 dark:text-gray-100">
								{{ review.total_reading_minutes }}
							</p>
						</div>
						<div
							data-testid="month-review-active-days"
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-emerald-50 to-transparent dark:from-emerald-900/20"
						>
							<p
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-1"
							>
								{{ t("monthReview.activeDays") }}
							</p>
							<p class="text-3xl font-bold text-gray-900 dark:text-gray-100">
								{{ review.active_days }}
							</p>
						</div>
						<div
							data-testid="month-review-streak"
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-amber-50 to-transparent dark:from-amber-900/20"
						>
							<p
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-1"
							>
								{{ t("monthReview.longestStreak") }}
							</p>
							<p class="text-3xl font-bold text-gray-900 dark:text-gray-100">
								{{ review.longest_streak }}
								<span class="text-base font-medium text-gray-500 dark:text-gray-400 ml-1">{{
									t("monthReview.days")
								}}</span>
							</p>
						</div>
					</div>

					<div
						data-testid="month-review-previous"
						class="mb-6 flex items-center justify-between gap-3 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-blue-50/60 to-transparent dark:from-blue-900/15 px-5 py-3 text-sm text-gray-600 dark:text-gray-300"
					>
						<span class="font-medium">{{ t("monthReview.previousLabel") }}</span>
						<span>{{
							t("monthReview.previousSummary", {
								posts: review.previous_total_posts,
								minutes: review.previous_total_reading_minutes,
							})
						}}</span>
					</div>

					<div class="grid grid-cols-1 md:grid-cols-3 gap-4 mb-6">
						<div
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-teal-50 to-transparent dark:from-teal-900/20"
						>
							<h2
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-3"
							>
								{{ t("monthReview.topCategories") }}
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
								{{ t("monthReview.noData") }}
							</p>
						</div>
						<div
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-indigo-50 to-transparent dark:from-indigo-900/20"
						>
							<h2
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-3"
							>
								{{ t("monthReview.topTags") }}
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
								{{ t("monthReview.noData") }}
							</p>
						</div>
						<div
							class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800 bg-gradient-to-br from-amber-50 to-transparent dark:from-amber-900/20"
						>
							<h2
								class="text-xs font-medium text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-3"
							>
								{{ t("monthReview.topLanguages") }}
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
								{{ t("monthReview.noData") }}
							</p>
						</div>
					</div>

					<div class="p-5 rounded-2xl border border-gray-100 dark:border-gray-800">
						<h2 class="text-sm font-semibold text-gray-800 dark:text-gray-200 mb-4">
							{{ t("monthReview.footprints") }}
						</h2>
						<div class="grid grid-cols-3 gap-4">
							<div class="text-center">
								<p class="text-2xl font-bold text-gray-900 dark:text-gray-100">
									{{ review.highlights_count }}
								</p>
								<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
									{{ t("monthReview.highlights") }}
								</p>
							</div>
							<div class="text-center">
								<p class="text-2xl font-bold text-gray-900 dark:text-gray-100">
									{{ review.bookmarks_count }}
								</p>
								<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
									{{ t("monthReview.bookmarks") }}
								</p>
							</div>
							<div class="text-center">
								<p class="text-2xl font-bold text-gray-900 dark:text-gray-100">
									{{ review.comments_count }}
								</p>
								<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
									{{ t("monthReview.comments") }}
								</p>
							</div>
						</div>
						<p class="mt-5 text-center text-xs text-gray-500 dark:text-gray-400">
							{{ t("monthReview.privateNote") }}
						</p>
					</div>
				</template>
			</template>
		</template>
	</div>
</template>
