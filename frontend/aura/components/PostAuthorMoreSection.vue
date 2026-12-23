<script setup lang="ts">
import type { PostList } from "~~/api/contracts/shared";
import type { PostDetail } from "~~/api/public/posts";
import { useLang } from "~~/composables/useLang";

defineProps<{
	author: NonNullable<PostDetail["author"]>;
	posts: PostList[];
}>();

const { t } = useLang();
</script>

<template>
	<section class="mt-12 pt-8 border-t border-gray-100 dark:border-gray-800">
		<h2 class="text-xl font-bold text-gray-900 dark:text-gray-100 mb-6 flex items-center gap-2">
			<img
				v-if="author.avatar_url"
				:src="author.avatar_url"
				alt=""
				class="w-6 h-6 rounded-full object-cover"
			/>
			<Icon v-else icon="lucide:user" class="w-5 h-5 text-fuchsia-500" />
			{{ t("post.moreFromAuthor", { author: author.display_name }) }}
			<NuxtLink
				:to="`/authors/${author.id}`"
				class="ml-auto inline-flex items-center gap-1 text-xs font-medium text-fuchsia-600 dark:text-fuchsia-400 hover:text-fuchsia-700 dark:hover:text-fuchsia-300 transition-colors"
			>
				{{ t("post.moreFromAuthorAll") }}
				<Icon icon="lucide:arrow-right" class="w-3.5 h-3.5" />
			</NuxtLink>
		</h2>
		<div class="grid gap-4 sm:grid-cols-2">
			<NuxtLink
				v-for="ap in posts"
				:key="ap.id"
				:to="`/posts/${ap.slug}`"
				class="group relative p-5 rounded-2xl border border-gray-100 dark:border-gray-800 hover:border-fuchsia-200 dark:hover:border-fuchsia-800 hover:shadow-lg transition-all duration-200"
			>
				<h3
					class="font-semibold text-gray-900 dark:text-gray-100 group-hover:text-fuchsia-600 dark:group-hover:text-fuchsia-400 transition-colors line-clamp-2"
				>
					{{ ap.title }}
				</h3>
				<p v-if="ap.excerpt" class="text-sm text-gray-600 dark:text-gray-400 mt-2 line-clamp-2">
					{{ ap.excerpt }}
				</p>
				<div class="flex items-center gap-3 mt-3 text-xs text-gray-600 dark:text-gray-300">
					<span v-if="ap.category">{{ ap.category.name }}</span>
					<span>{{ t("post.views", { count: ap.views }) }}</span>
				</div>
			</NuxtLink>
		</div>
	</section>
</template>
