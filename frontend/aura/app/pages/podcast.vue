<script setup lang="ts">
/**
 * Public podcast episode index.
 *
 * Makes audio episodes discoverable outside the Podcast RSS feed: a paginated
 * list of published posts with audio, inline playable player, duration, date,
 * and a link to the article/transcript. Public, no auth.
 */
import { computed } from "vue";
import { usePodcastEpisodes } from "~~/api/public/podcast";
import { formatPostDate } from "~~/composables/apiDate";
import { scrollToPageTop } from "~~/composables/scrollToTop";
import { useContentLanguageFilter } from "~~/composables/useContentLanguageFilter";
import { usePageClamp, usePaginationMeta, useRoutePage } from "~~/composables/useRoutePagination";
import { useSeo } from "~~/composables/useSeo";
import { formatAudioDuration } from "~~/utils/duration";
import LanguageFilter from "~~/components/LanguageFilter.vue";

const { t, locale } = useLang();
const { language } = useContentLanguageFilter();

const feedXmlHref = computed(() =>
	language.value ? `/rss/podcast.xml?lang=${language.value}` : "/rss/podcast.xml",
);
const feedJsonHref = computed(() =>
	language.value ? `/rss/podcast.json?lang=${language.value}` : "/rss/podcast.json",
);

useHead(() => ({
	link: [
		{
			rel: "alternate",
			type: "application/rss+xml",
			title: "Podcast RSS",
			href: feedXmlHref.value,
		},
		{
			rel: "alternate",
			type: "application/feed+json",
			title: "Podcast JSON Feed",
			href: feedJsonHref.value,
		},
	],
}));

const page = useRoutePage();
const { data: feed, pending, error, refresh } = await usePodcastEpisodes(page, 12, language);

function podcastPath(pg: number): string {
	const params = new URLSearchParams();
	if (pg > 1) params.set("page", String(pg));
	if (language.value) params.set("lang", language.value);
	const query = params.toString();
	return query ? `/podcast?${query}` : "/podcast";
}

useSeo(() => ({
	title: t("podcast.seo.title"),
	description: t("podcast.seo.description"),
	path: podcastPath(page.value),
	locale: locale.value,
	pagination: {
		page: page.value || 1,
		totalPages: feed.value?.pagination?.total_pages ?? 1,
		pagePath: (pg) => podcastPath(pg),
	},
}));

const episodes = computed(() => feed.value?.items ?? []);

usePageClamp(
	() => feed.value?.pagination,
	page,
	(last): Record<string, string> => {
		const query: Record<string, string> = {};
		if (last >= 1) query.page = String(last);
		if (language.value) query.lang = language.value;
		return query;
	},
	{ clampEmpty: true },
);

function retry() {
	void refresh();
}

function goToPage(pg: number | string) {
	const query: Record<string, string> = {};
	if (pg !== 1) query.page = String(pg);
	if (language.value) query.lang = language.value;
	void navigateTo({ query });
	scrollToPageTop();
}

function episodeDate(episode: { publish_at?: string | null; created_at?: string | null }): string {
	return formatPostDate(episode.publish_at ?? episode.created_at ?? "", locale.value);
}

const { paginationTokens, pageAnnouncement } = usePaginationMeta(
	() => feed.value?.pagination,
	page,
);
</script>

<template>
	<div class="max-w-4xl mx-auto px-4 py-8 sm:py-12">
		<div class="flex flex-wrap items-start justify-between gap-4 mb-8">
			<div>
				<h1
					class="text-3xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
				>
					{{ t("podcast.header") }}
				</h1>
				<p class="text-gray-500 dark:text-gray-400 mt-2">
					{{ t("podcast.subtitle") }}
				</p>
				<div class="mt-3 flex flex-wrap items-center gap-4">
					<a
						data-testid="podcast-subscribe"
						:href="feedXmlHref"
						type="application/rss+xml"
						class="inline-flex items-center gap-1.5 text-sm text-gray-500 dark:text-gray-400 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
						:title="t('podcast.subscribe')"
					>
						<Icon icon="lucide:rss" class="w-4 h-4" />
						{{ t("podcast.subscribe") }}
					</a>
					<a
						data-testid="podcast-subscribe-json"
						:href="feedJsonHref"
						type="application/feed+json"
						class="inline-flex items-center gap-1.5 text-sm text-gray-500 dark:text-gray-400 hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
						:title="t('podcast.subscribeJson')"
					>
						<Icon icon="lucide:braces" class="w-4 h-4" />
						{{ t("podcast.subscribeJson") }}
					</a>
				</div>
			</div>
			<LanguageFilter />
		</div>

		<div v-if="pending" class="space-y-4" role="status" aria-busy="true">
			<div
				v-for="i in 4"
				:key="i"
				class="bg-gray-100 dark:bg-gray-800 animate-pulse h-28 rounded-xl"
			/>
		</div>

		<div v-else-if="error" class="text-center py-16">
			<p class="text-gray-500 dark:text-gray-400 mb-4" role="alert">
				{{ t("podcast.loadFailed") }}
			</p>
			<button
				type="button"
				class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="retry"
			>
				<Icon icon="lucide:refresh-cw" class="w-4 h-4" />
				{{ t("common.action.retry") }}
			</button>
		</div>

		<div
			v-else-if="!feed || !episodes.length"
			data-testid="podcast-empty"
			class="flex flex-col items-center justify-center py-16 rounded-2xl border border-gray-100 dark:border-gray-800"
		>
			<Icon icon="lucide:headphones" class="w-10 h-10 text-gray-300 dark:text-gray-600 mb-4" />
			<p class="text-gray-700 dark:text-gray-300 font-medium">
				{{ language ? t(`languageFilter.empty.${language}`) : t("podcast.empty") }}
			</p>
			<p class="text-sm text-gray-500 dark:text-gray-400 mt-1">{{ t("podcast.emptyHint") }}</p>
		</div>

		<div v-else class="space-y-4">
			<span role="status" aria-live="polite" class="sr-only">{{ pageAnnouncement }}</span>
			<article
				v-for="episode in episodes"
				:key="episode.id"
				data-testid="podcast-episode"
				class="rounded-xl border border-gray-200 bg-white p-5 shadow-sm transition-shadow hover:shadow-md dark:border-gray-800 dark:bg-gray-900"
			>
				<div class="flex flex-wrap items-start justify-between gap-2">
					<h2 class="text-lg font-semibold text-gray-900 dark:text-gray-100">
						<NuxtLink
							:to="`/posts/${episode.slug}`"
							class="hover:text-blue-600 dark:hover:text-blue-400 transition-colors"
						>
							{{ episode.title }}
						</NuxtLink>
					</h2>
					<span
						v-if="formatAudioDuration(episode.audio_duration_seconds)"
						class="inline-flex items-center gap-1 shrink-0 text-xs text-gray-500 dark:text-gray-400"
					>
						<Icon icon="lucide:clock" class="w-3.5 h-3.5" />
						{{ formatAudioDuration(episode.audio_duration_seconds) }}
					</span>
				</div>
				<p class="mt-1 text-xs text-gray-500 dark:text-gray-400">
					{{ episodeDate(episode) }}
				</p>
				<p
					v-if="episode.excerpt"
					class="mt-2 text-sm text-gray-600 dark:text-gray-300 line-clamp-3"
				>
					{{ episode.excerpt }}
				</p>
				<audio
					controls
					preload="metadata"
					:src="episode.audio_url"
					class="mt-4 w-full"
					:aria-label="t('podcast.playerLabel', { title: episode.title })"
				></audio>
				<div class="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
					<NuxtLink
						:to="`/posts/${episode.slug}`"
						class="inline-flex items-center gap-1 text-blue-600 hover:underline dark:text-blue-400"
					>
						<Icon
							:icon="episode.has_transcript ? 'lucide:file-text' : 'lucide:book-open'"
							class="w-3.5 h-3.5"
						/>
						{{ episode.has_transcript ? t("podcast.readTranscript") : t("podcast.readArticle") }}
					</NuxtLink>
					<NuxtLink
						v-if="episode.category"
						:to="`/categories?category_id=${episode.category.id}`"
						class="inline-flex items-center gap-1 text-gray-500 hover:text-blue-600 dark:text-gray-400 dark:hover:text-blue-400"
					>
						<Icon icon="lucide:folder" class="w-3.5 h-3.5" />
						{{ episode.category.name }}
					</NuxtLink>
				</div>
			</article>

			<div v-if="feed.pagination.total_pages > 1" class="flex justify-center gap-2 mt-8">
				<button
					v-for="(pg, i) in paginationTokens"
					:key="pg === '…' ? `ellipsis-${i}` : pg"
					:disabled="pg === '…' || pg === page"
					:aria-current="pg !== '…' && pg === page ? 'page' : undefined"
					:class="[
						'px-3 py-1 rounded',
						pg === '…'
							? 'cursor-default text-gray-400'
							: pg === page
								? 'bg-blue-600 text-white cursor-default'
								: 'border dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800',
					]"
					@click="pg !== '…' && pg !== page && goToPage(pg)"
				>
					{{ pg }}
				</button>
			</div>
		</div>
	</div>
</template>
