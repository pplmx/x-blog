<script setup lang="ts">
/**
 * Public, token-authenticated read-only preview for a draft static page.
 *
 * The token is the only credential: no admin/reader session is required and
 * the page never mounts write controls. The API returns no-store/noindex
 * headers; this page adds the same robots directive to the document head so a
 * leaked URL cannot be indexed.
 */
import { usePreviewPage } from "~~/api/public/pages";
import { formatPostDate } from "~~/composables/apiDate";

const { t, locale } = useLang();
const route = useRoute();
const token = computed(() => String(route.params.token ?? ""));
const { data: page, pending, error, refresh } = await usePreviewPage(() => token.value);
const failed = computed(() => !pending.value && (!!error.value || !page.value));

if (import.meta.server) {
	// The URL carries the preview token: never cache the rendered page, keep
	// it out of indexes, and stop the token leaking through Referer.
	useResponseHeader("Cache-Control").value = "no-store";
	useResponseHeader("X-Robots-Tag").value = "noindex, nofollow";
	useResponseHeader("Referrer-Policy").value = "no-referrer";
	if (failed.value) setResponseStatus(404);
}

useHead(() => ({
	title: page.value
		? `${page.value.title} — ${t("preview.pageSeoTitle")}`
		: t("preview.pageSeoTitle"),
	meta: [
		{ name: "robots", content: "noindex, nofollow" },
		{ name: "referrer", content: "no-referrer" },
	],
}));

const updatedLabel = computed(() => formatPostDate(page.value?.updated_at, locale.value));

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
			<span
				class="inline-flex items-center gap-1 text-xs px-3 py-1 rounded-full bg-amber-50 dark:bg-amber-900/30 text-amber-700 dark:text-amber-300"
			>
				<Icon icon="lucide:eye" class="w-3.5 h-3.5" />
				{{ t("preview.readOnlyBadge") }}
			</span>
		</div>

		<p
			class="mb-8 rounded-xl border border-amber-200 dark:border-amber-800 bg-amber-50/70 dark:bg-amber-900/20 px-4 py-3 text-sm text-amber-800 dark:text-amber-200"
			role="note"
		>
			{{ t("preview.pageReadOnlyNote") }}
		</p>

		<div v-if="pending" class="space-y-4">
			<div class="h-8 bg-gray-200 dark:bg-gray-800 rounded w-2/3 animate-pulse" />
			<div class="h-4 bg-gray-200 dark:bg-gray-800 rounded w-full animate-pulse" />
			<div class="h-4 bg-gray-200 dark:bg-gray-800 rounded w-5/6 animate-pulse" />
		</div>

		<div v-else-if="failed || !page" class="text-center py-16">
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
			<header class="mb-8">
				<h1
					:lang="page.language"
					class="text-3xl sm:text-4xl font-bold text-gray-900 dark:text-gray-100 leading-tight text-balance"
				>
					{{ page.title }}
				</h1>
				<p v-if="updatedLabel" class="mt-3 text-sm text-gray-500 dark:text-gray-400">
					{{ t("pages.updatedAt", { date: updatedLabel }) }}
				</p>
			</header>

			<div v-if="page.content" :lang="page.language" class="prose-config">
				<MarkdownContent :content="page.content" :image-metadata="page.image_metadata" />
			</div>
		</article>
	</div>
</template>
