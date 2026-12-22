<script setup lang="ts">
/**
 * /start — reader onboarding and topic paths.
 *
 * Composes existing public content into a reader-first entry point:
 * featured (pinned) posts, ordered series paths, topic links and latest posts.
 * No separate content store: editors curate via existing pinned posts, series,
 * categories and tags, and the page respects the shared language filter.
 */
import { computed } from "vue";
import { usePosts } from "~~/api/public/posts";
import { useSeries } from "~~/api/public/series";
import { useCategories, useTags } from "~~/api/public/taxonomy";
import LanguageFilter from "~~/components/LanguageFilter.vue";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { useSeo } from "~~/composables/useSeo";

const { t, locale } = useLang();
const { language } = useContentLanguageFilter();

const postsFilters = computed(() => ({
	page: 1,
	limit: 30,
	language: language.value,
}));

// Start every independent read before awaiting the first one (same
// parallel-SSR pattern as the home page).
const postsQuery = usePosts(postsFilters);
const seriesQuery = useSeries();
const categoriesQuery = useCategories(() => language.value);
const tagsQuery = useTags(() => language.value);

const {
	data: postsResponse,
	pending: postsPending,
	error: postsError,
	refresh: refreshPosts,
} = await postsQuery;
const { data: seriesList, error: seriesError, refresh: refreshSeries } = await seriesQuery;
const {
	data: categories,
	error: categoriesError,
	refresh: refreshCategories,
} = await categoriesQuery;
const { data: tags, error: tagsError, refresh: refreshTags } = await tagsQuery;

const posts = computed(() => postsResponse.value?.items ?? []);
const pinnedPosts = computed(() => posts.value.filter((post) => post.pinned).slice(0, 6));
const hasPinnedPosts = computed(() => pinnedPosts.value.length > 0);
const featuredPosts = computed(() =>
	hasPinnedPosts.value ? pinnedPosts.value : posts.value.slice(0, 3),
);
const featuredNote = computed(() =>
	hasPinnedPosts.value ? t("start.featured.note") : t("start.featured.fallbackNote"),
);
const featuredIds = computed(() => new Set(featuredPosts.value.map((post) => post.id)));
const latestPosts = computed(() =>
	posts.value.filter((post) => !featuredIds.value.has(post.id)).slice(0, 6),
);

const orderedSeries = computed(() =>
	[...(seriesList.value ?? [])]
		.filter((series) => series.post_count > 0)
		.sort(
			(a, b) =>
				(b.post_count ?? 0) - (a.post_count ?? 0) || a.title.localeCompare(b.title, locale.value),
		)
		.slice(0, 6),
);
const orderedCategories = computed(() =>
	[...(categories.value ?? [])]
		.filter((category) => (category.post_count ?? 0) > 0)
		.sort(
			(a, b) =>
				(b.post_count ?? 0) - (a.post_count ?? 0) || a.name.localeCompare(b.name, locale.value),
		)
		.slice(0, 8),
);
const orderedTags = computed(() =>
	[...(tags.value ?? [])]
		.filter((tag) => (tag.post_count ?? 0) > 0)
		.sort(
			(a, b) =>
				(b.post_count ?? 0) - (a.post_count ?? 0) || a.name.localeCompare(b.name, locale.value),
		)
		.slice(0, 12),
);
const hasTopics = computed(
	() => orderedCategories.value.length > 0 || orderedTags.value.length > 0,
);
const sectionsFailed = computed(() =>
	Boolean(seriesError.value || categoriesError.value || tagsError.value),
);
const isEmpty = computed(
	() => posts.value.length === 0 && orderedSeries.value.length === 0 && !hasTopics.value,
);
const initialLoading = computed(() => postsPending.value && !postsResponse.value);

function langQuery(): Record<string, string> {
	return language.value ? { lang: language.value } : {};
}

function categoryLink(id: number) {
	return { path: "/categories", query: { category_id: String(id), ...langQuery() } };
}

function tagLink(id: number) {
	return { path: "/tags", query: { tag_id: String(id), ...langQuery() } };
}

function seriesLink(slug: string): string {
	return language.value ? `/series/${slug}?lang=${language.value}` : `/series/${slug}`;
}

function seriesIndexLink(): string {
	return language.value ? `/series?lang=${language.value}` : "/series";
}

function startPath(): string {
	return language.value ? `/start?lang=${language.value}` : "/start";
}

function retryLoad(): void {
	void Promise.all([refreshPosts(), refreshSeries(), refreshCategories(), refreshTags()]);
}

useSeo(() => ({
	title: t("start.seo.title"),
	description: t("start.seo.description"),
	path: startPath(),
	locale: locale.value,
}));
</script>

<template>
	<div class="max-w-6xl mx-auto">
		<!-- Reader onboarding hero -->
		<section
			class="relative overflow-hidden rounded-3xl bg-gradient-to-br from-blue-600 via-indigo-600 to-purple-700 mb-10 p-8 sm:p-12"
		>
			<div class="absolute inset-0 opacity-10" aria-hidden="true">
				<div class="absolute top-10 left-10 w-32 h-32 bg-white rounded-full blur-3xl" />
				<div class="absolute bottom-10 right-10 w-48 h-48 bg-white rounded-full blur-3xl" />
			</div>
			<div class="relative z-10 max-w-2xl">
				<div
					class="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-white/15 text-white/90 text-xs font-medium mb-5 backdrop-blur-sm"
				>
					<Icon icon="lucide:compass" class="w-3.5 h-3.5" />
					{{ t("start.hero.badge") }}
				</div>
				<h1 class="text-3xl sm:text-4xl font-bold text-white leading-tight mb-4">
					{{ t("start.hero.title") }}
				</h1>
				<p class="text-base sm:text-lg text-white/80 leading-relaxed mb-7">
					{{ t("start.hero.description") }}
				</p>
				<div class="flex flex-wrap items-center gap-3">
					<NuxtLink
						to="/search"
						class="inline-flex items-center gap-2 px-5 py-2.5 bg-white text-indigo-700 rounded-xl font-semibold hover:bg-indigo-50 transition-colors"
					>
						<Icon icon="lucide:search" class="w-4 h-4" />
						{{ t("start.hero.searchAction") }}
					</NuxtLink>
					<NuxtLink
						to="/archive"
						class="inline-flex items-center gap-2 px-5 py-2.5 bg-indigo-700 text-white rounded-xl font-medium hover:bg-indigo-800 transition-colors"
					>
						<Icon icon="lucide:archive" class="w-4 h-4" />
						{{ t("start.hero.archiveAction") }}
					</NuxtLink>
					<LanguageFilter />
				</div>
			</div>
		</section>

		<!-- Initial loading -->
		<div v-if="initialLoading" class="space-y-6" role="status" aria-busy="true">
			<div class="bg-gray-100 dark:bg-gray-800 animate-pulse h-8 rounded-lg w-1/3" />
			<div class="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
				<div
					v-for="i in 3"
					:key="i"
					class="bg-gray-100 dark:bg-gray-800 animate-pulse h-64 rounded-2xl"
				/>
			</div>
		</div>

		<!-- Primary feed load failure -->
		<div v-else-if="postsError && !postsResponse" class="text-center py-16" role="alert">
			<p class="text-gray-500 dark:text-gray-400 mb-4">{{ t("common.state.loadFailed") }}</p>
			<button
				type="button"
				class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="retryLoad"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<!-- Completely empty blog -->
		<div v-else-if="isEmpty" class="text-center py-16">
			<p class="text-gray-500 dark:text-gray-400 mb-4">{{ t("start.empty") }}</p>
			<NuxtLink
				to="/archive"
				class="inline-flex items-center gap-1.5 text-sm font-medium text-blue-600 dark:text-blue-400 hover:underline"
			>
				{{ t("start.hero.archiveAction") }}
				<Icon icon="lucide:arrow-right" class="w-4 h-4" />
			</NuxtLink>
		</div>

		<div v-else class="space-y-12">
			<!-- Partial resource failure is visible without blocking usable sections -->
			<p
				v-if="sectionsFailed"
				role="alert"
				class="flex flex-wrap items-center gap-3 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-900/20 px-4 py-3 text-sm text-amber-800 dark:text-amber-200"
			>
				{{ t("start.partialLoadFailed") }}
				<button type="button" class="font-semibold underline hover:no-underline" @click="retryLoad">
					{{ t("common.action.retry") }}
				</button>
			</p>

			<!-- Featured / pinned posts -->
			<section v-if="featuredPosts.length" aria-labelledby="start-featured-heading">
				<div class="mb-5">
					<h2
						id="start-featured-heading"
						class="text-xl font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2"
					>
						<Icon icon="lucide:sparkles" class="w-5 h-5 text-orange-500" />
						{{ t("start.featured.title") }}
					</h2>
					<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">{{ featuredNote }}</p>
				</div>
				<div class="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
					<PostCard v-for="post in featuredPosts" :key="post.id" :post="post" />
				</div>
			</section>

			<!-- Ordered series reading paths -->
			<section v-if="orderedSeries.length" aria-labelledby="start-series-heading">
				<div class="flex flex-wrap items-end justify-between gap-3 mb-5">
					<div>
						<h2
							id="start-series-heading"
							class="text-xl font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2"
						>
							<Icon icon="lucide:layers" class="w-5 h-5 text-violet-500" />
							{{ t("start.series.title") }}
						</h2>
						<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
							{{ t("start.series.note") }}
						</p>
					</div>
					<NuxtLink
						:to="seriesIndexLink()"
						class="inline-flex items-center gap-1 text-xs text-gray-500 dark:text-gray-400 hover:text-violet-500 transition-colors"
					>
						{{ t("start.series.viewAll") }}
						<Icon icon="lucide:chevron-right" class="w-3.5 h-3.5" />
					</NuxtLink>
				</div>
				<div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
					<NuxtLink
						v-for="series in orderedSeries"
						:key="series.id"
						:to="seriesLink(series.slug)"
						class="group flex gap-4 rounded-2xl border border-gray-200 bg-white p-5 shadow-sm transition-all duration-200 hover:-translate-y-0.5 hover:border-violet-300 hover:shadow-md dark:border-gray-800 dark:bg-gray-900 dark:hover:border-violet-700"
					>
						<div
							class="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-violet-50 text-violet-600 dark:bg-violet-950/50 dark:text-violet-300"
						>
							<Icon icon="lucide:layers" class="w-5 h-5" />
						</div>
						<div class="min-w-0 flex-1">
							<h3
								class="font-bold text-gray-900 dark:text-gray-100 group-hover:text-violet-600 dark:group-hover:text-violet-400 transition-colors line-clamp-2"
							>
								{{ series.title }}
							</h3>
							<p
								v-if="series.description"
								class="text-sm text-gray-500 dark:text-gray-400 mt-1.5 line-clamp-2"
							>
								{{ series.description }}
							</p>
							<p class="text-xs text-gray-600 dark:text-gray-400 mt-3">
								{{ t("series.postsCount", { count: series.post_count }) }}
							</p>
						</div>
					</NuxtLink>
				</div>
			</section>

			<!-- Topic exploration -->
			<section v-if="hasTopics" aria-labelledby="start-topics-heading">
				<h2
					id="start-topics-heading"
					class="text-xl font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2"
				>
					<Icon icon="lucide:compass" class="w-5 h-5 text-blue-500" />
					{{ t("start.topics.title") }}
				</h2>
				<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">{{ t("start.topics.note") }}</p>
				<div class="mt-5 space-y-5">
					<div v-if="orderedCategories.length">
						<h3 class="text-sm font-semibold text-gray-500 dark:text-gray-400 mb-2">
							{{ t("start.topics.categories") }}
						</h3>
						<div class="flex flex-wrap gap-2">
							<NuxtLink
								v-for="category in orderedCategories"
								:key="category.id"
								:to="categoryLink(category.id)"
								class="inline-flex items-center gap-2 rounded-full border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 px-3.5 py-1.5 text-sm text-gray-700 dark:text-gray-200 hover:border-blue-300 hover:text-blue-600 dark:hover:border-blue-700 dark:hover:text-blue-400 transition-colors"
							>
								<Icon icon="lucide:folder" class="w-3.5 h-3.5 text-blue-500" />
								{{ category.name }}
								<span class="text-xs text-gray-600 dark:text-gray-400">
									{{ t("categories.postCount", { count: category.post_count }) }}
								</span>
							</NuxtLink>
						</div>
					</div>
					<div v-if="orderedTags.length">
						<h3 class="text-sm font-semibold text-gray-500 dark:text-gray-400 mb-2">
							{{ t("start.topics.tags") }}
						</h3>
						<div class="flex flex-wrap gap-2">
							<NuxtLink
								v-for="tag in orderedTags"
								:key="tag.id"
								:to="tagLink(tag.id)"
								class="inline-flex items-center gap-1.5 rounded-full bg-blue-50 dark:bg-blue-950/40 px-3 py-1.5 text-sm text-blue-700 dark:text-blue-300 hover:bg-blue-100 dark:hover:bg-blue-950/70 transition-colors"
							>
								#{{ tag.name }}
								<span class="text-xs text-blue-700 dark:text-blue-300">
									{{ t("tags.postsCount", { count: tag.post_count }) }}
								</span>
							</NuxtLink>
						</div>
					</div>
				</div>
			</section>

			<!-- Latest posts, excluding already-featured cards -->
			<section v-if="latestPosts.length" aria-labelledby="start-latest-heading">
				<div class="flex flex-wrap items-end justify-between gap-3 mb-5">
					<div>
						<h2
							id="start-latest-heading"
							class="text-xl font-bold text-gray-900 dark:text-gray-100 flex items-center gap-2"
						>
							<Icon icon="lucide:clock" class="w-5 h-5 text-blue-500" />
							{{ t("start.latest.title") }}
						</h2>
						<p class="mt-1 text-sm text-gray-500 dark:text-gray-400">
							{{ t("start.latest.note") }}
						</p>
					</div>
					<NuxtLink
						to="/archive"
						class="inline-flex items-center gap-1 text-xs text-gray-500 dark:text-gray-400 hover:text-blue-500 transition-colors"
					>
						{{ t("start.latest.viewAll") }}
						<Icon icon="lucide:chevron-right" class="w-3.5 h-3.5" />
					</NuxtLink>
				</div>
				<div class="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
					<PostCard v-for="post in latestPosts" :key="post.id" :post="post" />
				</div>
			</section>
		</div>
	</div>
</template>
