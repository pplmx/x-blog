<script setup lang="ts">
/**
 * Public, token-authenticated read-only preview.
 *
 * The token is the only credential: no admin/reader session is required and
 * the page never mounts write controls. The API returns no-store/noindex
 * headers; this page adds the same robots directive to the document head so a
 * leaked URL cannot be indexed.
 */
import type { Post } from "~~/api/public/posts";
import { usePreviewPost } from "~~/api/public/posts";
import { parseApiDate } from "~~/composables/apiDate";
import { readingMinutes } from "~~/composables/useReadingTime";

const { t, locale } = useLang();
const route = useRoute();
const token = computed(() => String(route.params.token ?? ""));
const { data: post, pending, error, refresh } = await usePreviewPost(() => token.value);
const failed = computed(() => !pending.value && (!!error.value || !post.value));

if (import.meta.server) {
	// The URL carries the preview token: never cache the rendered page, keep
	// it out of indexes, and stop the token leaking through Referer when a
	// reader clicks an external link in the previewed post.
	useResponseHeader("Cache-Control").value = "no-store";
	useResponseHeader("X-Robots-Tag").value = "noindex, nofollow";
	useResponseHeader("Referrer-Policy").value = "no-referrer";
	if (failed.value) setResponseStatus(404);
}

useHead(() => ({
	title: post.value ? `${post.value.title} — ${t("preview.seoTitle")}` : t("preview.seoTitle"),
	meta: [
		{ name: "robots", content: "noindex, nofollow" },
		{ name: "referrer", content: "no-referrer" },
	],
}));

const publishedAt = computed(() =>
	parseApiDate(post.value?.publish_at ?? post.value?.created_at ?? null),
);
const readingTime = computed(() => readingMinutes(post.value?.content));

function retry() {
	void refresh();
}
</script>

<template>
	<div class="max-w-3xl mx-auto px-4 py-12">
		<div class="mb-8 flex flex-wrap items-center justify-between gap-3">
			<NuxtLink
				to="/"
				class="inline-flex items-center gap-1.5 text-sm text-gray-500 hover:text-blue-600 transition-colors"
			>
				<Icon icon="lucide:arrow-left" class="w-4 h-4" />
				{{ t("preview.backHome") }}
			</NuxtLink>
			<div class="flex items-center gap-2">
				<span
					class="inline-flex items-center gap-1 text-xs px-3 py-1 rounded-full bg-amber-50 dark:bg-amber-900/30 text-amber-700 dark:text-amber-300"
				>
					<Icon icon="lucide:eye" class="w-3.5 h-3.5" />
					{{ t("preview.readOnlyBadge") }}
				</span>
			</div>
		</div>

		<p
			class="mb-8 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50/70 dark:bg-amber-900/20 px-4 py-3 text-sm text-amber-800 dark:text-amber-200"
			role="note"
		>
			{{ t("preview.readOnlyNote") }}
		</p>

		<div v-if="pending" class="space-y-4">
			<div class="h-8 bg-gray-200 dark:bg-gray-800 rounded w-2/3 animate-pulse" />
			<div class="aspect-[2/1] bg-gray-200 dark:bg-gray-800 rounded-2xl animate-pulse" />
			<div class="h-4 bg-gray-200 dark:bg-gray-800 rounded w-full animate-pulse" />
			<div class="h-4 bg-gray-200 dark:bg-gray-800 rounded w-5/6 animate-pulse" />
		</div>

		<div v-else-if="failed || !post" class="text-center py-16">
			<Icon icon="lucide:alert-circle" class="w-10 h-10 mx-auto mb-3 text-red-300" />
			<p class="text-red-500 mb-4">{{ t("preview.linkInvalid") }}</p>
			<div class="flex items-center justify-center gap-3">
				<button
					type="button"
					class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					@click="retry"
				>
					{{ t("common.action.retry") }}
				</button>
				<NuxtLink
					to="/"
					class="px-4 py-2 rounded-lg text-sm font-medium bg-blue-500 text-white hover:bg-blue-600 transition-colors"
				>
					{{ t("preview.backHome") }}
				</NuxtLink>
			</div>
		</div>

		<article v-else>
			<header class="mb-10">
				<div class="flex flex-wrap items-center gap-3 mb-4">
					<span
						v-if="post.category"
						class="inline-flex items-center gap-1 px-3 py-1 bg-blue-50 dark:bg-blue-900/30 text-blue-600 dark:text-blue-400 rounded-full text-xs font-medium"
					>
						<Icon icon="lucide:folder" class="w-3 h-3" />
						{{ post.category.name }}
					</span>
					<span v-if="post.series" class="text-xs text-gray-400">
						{{ post.series.title }}
					</span>
					<span class="text-xs text-gray-400 flex items-center gap-1">
						<Icon icon="lucide:clock" class="w-3 h-3" />
						{{ t("post.readingTime", { count: readingTime }) }}
					</span>
					<span v-if="publishedAt" class="text-xs text-gray-400 flex items-center gap-1">
						<Icon icon="lucide:calendar" class="w-3.5 h-3.5" />
						{{
							publishedAt.toLocaleDateString(locale === "zh" ? "zh-CN" : "en-US", {
								year: "numeric",
								month: "long",
								day: "numeric",
							})
						}}
					</span>
				</div>

				<h1
					:lang="post.language"
					class="text-3xl sm:text-4xl lg:text-5xl font-bold text-gray-900 dark:text-gray-100 leading-tight mb-6 text-balance"
				>
					{{ post.title }}
				</h1>

				<p
					v-if="post.excerpt"
					:lang="post.language"
					class="mt-6 text-lg text-gray-600 dark:text-gray-400 leading-relaxed border-l-4 border-blue-200 dark:border-blue-800 pl-4 italic"
				>
					{{ post.excerpt }}
				</p>
			</header>

			<div class="relative w-full aspect-[2/1] rounded-2xl overflow-hidden mb-10 shadow-lg">
				<CoverArt :title="post.title" />
				<div class="absolute inset-0 bg-gradient-to-t from-black/10 to-transparent" />
			</div>

			<div v-if="post.content" :lang="post.language" class="prose-config">
				<MarkdownContent :content="post.content" :image-metadata="post.image_metadata" />
			</div>

			<footer
				v-if="post.tags.length"
				class="mt-10 pt-8 border-t border-gray-100 dark:border-gray-800"
			>
				<div class="flex flex-wrap gap-2">
					<span
						v-for="tag in post.tags"
						:key="tag.id"
						class="inline-flex items-center gap-1.5 px-3 py-1.5 bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-400 rounded-full text-xs font-medium"
					>
						<Icon icon="lucide:tag" class="w-3 h-3" />
						{{ tag.name }}
					</span>
				</div>
			</footer>
		</article>
	</div>
</template>
