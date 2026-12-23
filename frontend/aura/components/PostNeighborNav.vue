<script setup lang="ts">
import type { AdjacentPosts } from "~~/api/public/posts";
import { useLang } from "~~/composables/useLang";

interface SeriesNav {
	series: { id: number; title: string; slug: string };
	position: number;
	total: number;
	previous: { slug: string; title: string } | null | undefined;
	next: { slug: string; title: string } | null | undefined;
}

defineProps<{
	adjacent: AdjacentPosts | null | undefined;
	adjacentPending: boolean;
	seriesNav: SeriesNav | null;
	seriesPending: boolean;
}>();

const { t } = useLang();
</script>

<template>
	<nav
		v-if="!adjacentPending && (adjacent?.previous || adjacent?.next)"
		class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800 grid gap-4 sm:grid-cols-2"
		:aria-label="t('post.navigation')"
	>
		<NuxtLink
			v-if="adjacent?.previous"
			:to="`/posts/${adjacent.previous.slug}`"
			class="group p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-blue-200 dark:hover:border-blue-800 hover:shadow-lg transition-all duration-200"
		>
			<span
				class="inline-flex items-center gap-1.5 text-xs text-gray-600 dark:text-gray-300 group-hover:text-blue-600 transition-colors"
			>
				<Icon icon="lucide:arrow-left" class="w-3.5 h-3.5" />
				{{ t("post.previousPost") }}
			</span>
			<h3
				class="mt-2 font-semibold text-gray-900 dark:text-gray-100 group-hover:text-blue-600 dark:group-hover:text-blue-400 transition-colors line-clamp-2"
			>
				{{ adjacent.previous.title }}
			</h3>
		</NuxtLink>

		<NuxtLink
			v-if="adjacent?.next"
			:to="`/posts/${adjacent.next.slug}`"
			class="group p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-blue-200 dark:hover:border-blue-800 hover:shadow-lg transition-all duration-200 sm:text-right"
		>
			<span
				class="inline-flex items-center gap-1.5 text-xs text-gray-600 dark:text-gray-300 group-hover:text-blue-600 transition-colors sm:flex-row-reverse"
			>
				{{ t("post.nextPost") }}
				<Icon icon="lucide:arrow-right" class="w-3.5 h-3.5" />
			</span>
			<h3
				class="mt-2 font-semibold text-gray-900 dark:text-gray-100 group-hover:text-blue-600 dark:group-hover:text-blue-400 transition-colors line-clamp-2"
			>
				{{ adjacent.next.title }}
			</h3>
		</NuxtLink>
	</nav>

	<nav
		v-if="!seriesPending && seriesNav"
		class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800"
		:aria-label="t('series.serialLabel')"
	>
		<div class="flex items-center justify-between gap-4 mb-4">
			<NuxtLink
				:to="`/series/${seriesNav.series.slug}`"
				class="inline-flex items-center gap-1.5 text-sm font-medium text-indigo-600 dark:text-indigo-400 hover:text-indigo-700 dark:hover:text-indigo-300 transition-colors"
			>
				<Icon icon="lucide:layers" class="w-4 h-4" />
				<span>{{ t("series.serialLabel") }} — {{ seriesNav.series.title }}</span>
			</NuxtLink>
			<span class="flex items-center gap-3 shrink-0">
				<!-- In-place series-follow: a signed-in reader reading part N can
                     subscribe to future parts without leaving the post. -->
				<SeriesFollowButton
					:series-id="seriesNav.series.id"
					:series-title="seriesNav.series.title"
				/>
				<span class="text-xs text-gray-600 dark:text-gray-300">
					{{ t("series.partLabel", { position: seriesNav.position, count: seriesNav.total }) }}
				</span>
			</span>
		</div>
		<div class="grid gap-4 sm:grid-cols-2">
			<NuxtLink
				v-if="seriesNav.previous"
				:to="`/posts/${seriesNav.previous.slug}`"
				class="group p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-indigo-200 dark:hover:border-indigo-800 hover:shadow-lg transition-all duration-200"
			>
				<span
					class="inline-flex items-center gap-1.5 text-xs text-gray-600 dark:text-gray-300 group-hover:text-indigo-600 transition-colors"
				>
					<Icon icon="lucide:arrow-left" class="w-3.5 h-3.5" />
					{{ t("series.previousPart") }}
				</span>
				<h3
					class="mt-2 font-semibold text-gray-900 dark:text-gray-100 group-hover:text-indigo-600 dark:group-hover:text-indigo-400 transition-colors line-clamp-2"
				>
					{{ seriesNav.previous.title }}
				</h3>
			</NuxtLink>
			<NuxtLink
				v-if="seriesNav.next"
				:to="`/posts/${seriesNav.next.slug}`"
				class="group p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-indigo-200 dark:hover:border-indigo-800 hover:shadow-lg transition-all duration-200 sm:text-right"
			>
				<span
					class="inline-flex items-center gap-1.5 text-xs text-gray-600 dark:text-gray-300 group-hover:text-indigo-600 transition-colors sm:flex-row-reverse"
				>
					{{ t("series.nextPart") }}
					<Icon icon="lucide:arrow-right" class="w-3.5 h-3.5" />
				</span>
				<h3
					class="mt-2 font-semibold text-gray-900 dark:text-gray-100 group-hover:text-indigo-600 dark:group-hover:text-indigo-400 transition-colors line-clamp-2"
				>
					{{ seriesNav.next.title }}
				</h3>
			</NuxtLink>
		</div>
	</nav>
</template>
