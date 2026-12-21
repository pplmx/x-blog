<script setup lang="ts">
import { computed } from "vue";

import type { PostListResponse } from "~~/api/contracts/shared";
import { effectivePublishTs, formatPostDate } from "~~/composables/apiDate";

const props = withDefaults(
	defineProps<{
		posts: PostListResponse | null | undefined;
		pending: boolean;
		error: boolean;
		page: number;
		paginationTokens: readonly (number | string)[];
		emptyText: string;
		viewsKey: "archive" | "categories" | "tags";
		accent?: "purple" | "blue";
		skeleton?: "lines" | "cards";
		invalidPeriod?: boolean;
		activePage?: number;
	}>(),
	{
		accent: "purple",
		skeleton: "cards",
		invalidPeriod: false,
	},
);

const emit = defineEmits<{ retry: []; page: [page: number | string] }>();

const { t, locale } = useLang();

const currentPage = computed(() => props.activePage ?? props.page);
const titleHoverClass = computed(() =>
	props.accent === "blue" ? "hover:text-blue-600" : "hover:text-purple-600",
);
const activePageClass = computed(() =>
	props.accent === "blue"
		? "bg-blue-600 text-white cursor-default"
		: "bg-purple-600 text-white cursor-default",
);
</script>

<template>
	<div v-if="pending" class="space-y-4">
		<template v-if="skeleton === 'lines'">
			<div class="bg-gray-100 dark:bg-gray-800 animate-pulse h-8 rounded-lg mb-4 w-1/3" />
			<div class="space-y-2">
				<div
					v-for="i in 6"
					:key="i"
					class="bg-gray-100 dark:bg-gray-800 animate-pulse h-4 rounded w-2/3"
				/>
			</div>
		</template>
		<template v-else>
			<div
				v-for="i in 3"
				:key="i"
				class="bg-gray-100 dark:bg-gray-800 animate-pulse h-24 rounded-lg"
			/>
		</template>
	</div>

	<!-- Distinct from empty: never tell the reader there are no posts when the
       request actually failed. -->
	<div v-else-if="invalidPeriod" class="text-center py-12 text-gray-500 dark:text-gray-400">
		{{ emptyText }}
	</div>

	<div v-else-if="error" class="text-center py-12" role="alert">
		<p class="text-gray-500 dark:text-gray-400 mb-4">{{ t("common.state.loadFailed") }}</p>
		<button
			type="button"
			class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
			@click="emit('retry')"
		>
			{{ t("common.action.retry") }}
		</button>
	</div>

	<div v-else-if="posts?.items?.length" class="space-y-6">
		<div
			v-for="post in posts.items"
			:key="post.id"
			class="rounded-xl border border-gray-200 bg-white p-6 shadow-sm transition-shadow hover:shadow-md dark:border-gray-800 dark:bg-gray-900"
		>
			<NuxtLink :to="`/posts/${post.slug}`" class="text-xl font-bold" :class="titleHoverClass">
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
				<span>{{ t(`${viewsKey}.views`, { count: post.views }) }}</span>
			</div>
		</div>

		<!-- Pagination (windowed with ellipsis, matching home/search) -->
		<div
			v-if="posts.pagination.total_pages > 1"
			class="flex items-center justify-center gap-2 mt-8"
		>
			<button
				v-for="(pg, i) in paginationTokens"
				:key="pg === '…' ? `ellipsis-${i}` : pg"
				:disabled="pg === '…' || pg === currentPage"
				:aria-current="pg !== '…' && pg === currentPage ? 'page' : undefined"
				:class="[
					'px-3 py-1 rounded transition-colors',
					pg === '…'
						? 'cursor-default text-gray-400'
						: pg === currentPage
							? activePageClass
							: 'border dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800',
				]"
				@click="pg !== '…' && pg !== currentPage && emit('page', pg)"
			>
				{{ pg }}
			</button>
		</div>
	</div>

	<div v-else class="text-center py-12 text-gray-500">
		{{ emptyText }}
	</div>
</template>
