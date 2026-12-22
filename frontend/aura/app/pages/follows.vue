<script setup lang="ts">
/**
 * Reader follows-feed page.
 *
 * The home page caps "Latest from your follows" at 12 posts with no way to
 * browse the rest; this page is the full, paginated feed of every new post
 * from the reader's followed categories, series, tags and authors, with the
 * active content-language filter and since-last-visit badges. The shared paged
 * list owns the auth gate, deep-linkable pagination, stale-response guard
 * and out-of-range clamp.
 */
import { computed, watch } from "vue";
import type { FollowsFeedItem } from "~~/api/reader/follows";
import { getReaderFollowsFeed, markReaderFollowsFeedSeen } from "~~/api/reader/follows";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { useReaderPagedList } from "~~/composables/useReaderPagedList";
import { useSeo } from "~~/composables/useSeo";
import LanguageFilter from "~~/components/LanguageFilter.vue";

const { t } = useLang();
const { language } = useContentLanguageFilter();

useSeo(() => ({
	title: t("follows.seoTitle"),
	description: t("follows.seoDesc"),
	path: "/follows",
	// Private subscription feed; crawlers see only the sign-in card.
	noindex: true,
}));

const {
	page,
	items,
	pending,
	loadFailed,
	pagination,
	paginationTokens,
	pageAnnouncement,
	retry,
	goToPage,
	load,
} = useReaderPagedList<FollowsFeedItem>({
	path: "/follows",
	queryParams: () => (language.value ? { lang: language.value } : {}),
	fetchPage: (pg) => getReaderFollowsFeed(12, pg, language.value),
	onLoaded: () => {
		void markReaderFollowsFeedSeen().catch(() => {});
	},
});
const newCount = computed(() => items.value.filter((post) => post.is_new).length);
watch(language, () => {
	void load();
});
</script>

<template>
	<div class="max-w-4xl mx-auto px-4 py-8 sm:py-12">
		<div class="flex items-center gap-3 mb-6">
			<span class="text-emerald-600 dark:text-emerald-400">
				<Icon icon="lucide:rss" class="w-7 h-7" />
			</span>
			<div>
				<h1 class="text-2xl sm:text-3xl font-bold text-gray-900 dark:text-gray-100">
					{{ t("follows.title") }}
				</h1>
				<p class="text-gray-500 dark:text-gray-400 mt-1 text-sm">
					{{ t("follows.subtitle") }}
				</p>
			</div>
		</div>
		<div class="flex flex-wrap items-center gap-3 mb-6">
			<LanguageFilter />
			<NuxtLink
				to="/notifications#notification-preferences"
				data-testid="follows-prefs-link"
				class="inline-flex items-center gap-1.5 text-xs font-medium text-gray-500 hover:text-emerald-600 dark:text-gray-400 dark:hover:text-emerald-400 transition-colors"
			>
				<Icon icon="lucide:bell" class="w-3.5 h-3.5" />
				{{ t("follows.notificationPrefs") }}
			</NuxtLink>
		</div>

		<!-- Load failure: a failed fetch must NOT fall through to the empty
		     state and be mistaken for "no follows" — surface it with a retry. -->
		<div v-if="loadFailed" class="text-center py-12">
			<p class="text-gray-500" role="alert">{{ t("follows.loadFailed") }}</p>
			<button
				type="button"
				class="mt-4 inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="retry"
			>
				<Icon icon="lucide:refresh-cw" class="w-4 h-4" />
				{{ t("follows.retry") }}
			</button>
		</div>

		<!-- Loading skeleton -->
		<div v-else-if="pending" class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
			<div
				v-for="i in 6"
				:key="i"
				class="h-24 rounded-xl border border-gray-100 dark:border-gray-800 animate-pulse"
			/>
		</div>

		<template v-else>
			<span role="status" aria-live="polite" class="sr-only">{{ pageAnnouncement }}</span>
			<p v-if="pagination" class="text-sm text-gray-400 mb-4 flex flex-wrap items-center gap-2">
				{{ t("follows.countLabel", { count: pagination.total }) }}
				<span
					v-if="newCount > 0"
					data-testid="follows-new-count"
					class="rounded-full bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300"
				>
					{{ t("follows.newCount", { count: newCount }) }}
				</span>
			</p>

			<div v-if="items.length" class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
				<NuxtLink
					v-for="post in items"
					:key="post.id"
					:to="`/posts/${post.slug}`"
					class="group p-4 rounded-xl border border-gray-100 dark:border-gray-800 hover:border-emerald-200 dark:hover:border-emerald-800 hover:shadow-md transition-all duration-200"
				>
					<div class="flex items-start justify-between gap-2">
						<h2
							class="text-sm font-semibold text-gray-900 dark:text-gray-100 group-hover:text-emerald-600 dark:group-hover:text-emerald-400 transition-colors line-clamp-2"
						>
							{{ post.title }}
						</h2>
						<span
							v-if="post.is_new"
							data-testid="follows-new-badge"
							class="shrink-0 rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300"
						>
							{{ t("follows.newBadge") }}
						</span>
					</div>
					<div class="mt-2 flex items-center gap-2 text-xs text-gray-400">
						<span v-if="post.author" class="inline-flex items-center gap-1">
							<Icon icon="lucide:user" class="w-3 h-3" />
							{{ post.author.display_name }}
						</span>
						<span v-if="post.category" class="inline-flex items-center gap-1">
							<Icon icon="lucide:folder" class="w-3 h-3" />
							{{ post.category.name }}
						</span>
						<span v-if="post.series" class="inline-flex items-center gap-1">
							<Icon icon="lucide:layers" class="w-3 h-3" />
							{{ post.series.title }}
						</span>
						<span>{{ post.views }} {{ t("home.posts.views") }}</span>
					</div>
				</NuxtLink>
			</div>

			<!-- Empty state -->
			<div v-else class="text-center py-12">
				<Icon icon="lucide:rss" class="w-10 h-10 text-gray-300 dark:text-gray-600 mx-auto mb-3" />
				<p class="text-gray-500">{{ t("follows.empty") }}</p>
				<NuxtLink
					to="/categories"
					class="mt-4 inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				>
					<Icon icon="lucide:folder-open" class="w-4 h-4" />
					{{ t("follows.emptyAction") }}
				</NuxtLink>
			</div>

			<!-- Pagination (windowed with ellipsis, matching home/search/archive) -->
			<div
				v-if="pagination && pagination.total_pages > 1"
				class="flex items-center justify-center gap-2 mt-8"
				role="navigation"
				:aria-label="t('follows.title')"
			>
				<button
					v-for="(pg, i) in paginationTokens"
					:key="pg === '…' ? `ellipsis-${i}` : pg"
					type="button"
					:disabled="pg === '…' || pg === page"
					:aria-current="pg !== '…' && pg === page ? 'page' : undefined"
					:aria-label="
						pg !== '…' ? t('follows.paginationAnnounce', { page: String(pg) }) : undefined
					"
					:class="[
						'px-3 py-1 rounded transition-colors',
						pg === '…'
							? 'cursor-default text-gray-400'
							: pg === page
								? 'bg-emerald-600 text-white cursor-default'
								: 'border dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800',
					]"
					@click="pg !== '…' && pg !== page && goToPage(pg)"
				>
					{{ pg }}
				</button>
			</div>
		</template>
	</div>
</template>
