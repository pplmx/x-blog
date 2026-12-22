<script setup lang="ts">
/** Anonymous read-only share page for an explicitly public highlight. */
import { computed, ref } from "vue";

import { apiErrorStatus } from "~~/api/errors";
import { getPublicHighlight } from "~~/api/public/highlights";
import { formatPostDate } from "~~/composables/apiDate";
import { useClipboardCopy } from "~~/composables/useClipboardCopy";
import { useSeo } from "~~/composables/useSeo";

const { t, locale } = useLang();
const route = useRoute();
const highlightId = computed(() => Number(route.params.id));

const highlight = ref<Awaited<ReturnType<typeof getPublicHighlight>> | null>(null);
const loading = ref(true);
const notFound = ref(false);
const loadFailed = ref(false);
const { copiedKey, copy } = useClipboardCopy();

useSeo(() => {
	if (notFound.value) {
		return {
			title: t("highlights.sharedNotFoundTitle"),
			description: t("highlights.sharedNotFoundDesc"),
			path: `/highlights/${highlightId.value}`,
			noindex: true,
			locale: locale.value,
		};
	}
	if (!highlight.value) {
		return {
			title: t("highlights.seoTitle"),
			description: t("highlights.seoDesc"),
			path: `/highlights/${highlightId.value}`,
			noindex: true,
			locale: locale.value,
		};
	}
	return {
		title: t("highlights.sharedSeoTitle", { post: highlight.value.post.title }),
		description: t("highlights.sharedSeoDesc", {
			quote: highlight.value.text,
			post: highlight.value.post.title,
		}),
		path: `/highlights/${highlight.value.id}`,
		locale: locale.value,
	};
});

async function load() {
	loading.value = true;
	loadFailed.value = false;
	notFound.value = false;
	if (!Number.isInteger(highlightId.value) || highlightId.value < 1) {
		notFound.value = true;
		loading.value = false;
		return;
	}
	try {
		highlight.value = await getPublicHighlight(highlightId.value);
	} catch (cause) {
		if (apiErrorStatus(cause) === 404) {
			notFound.value = true;
			highlight.value = null;
		} else {
			loadFailed.value = true;
		}
	} finally {
		loading.value = false;
	}
}

await load();
if (import.meta.server && notFound.value) {
	setResponseStatus(404);
}

async function copyShareLink() {
	if (!highlight.value) return;
	const url = new URL(`/highlights/${highlight.value.id}`, window.location.origin).toString();
	await copy("share", url);
}
</script>

<template>
	<div class="mx-auto max-w-3xl px-4 py-12 sm:py-16">
		<div v-if="loading" class="space-y-4" role="status" aria-busy="true">
			<div class="h-6 w-32 rounded bg-gray-100 dark:bg-gray-800 animate-pulse" />
			<div class="h-36 rounded-2xl bg-gray-100 dark:bg-gray-800 animate-pulse" />
		</div>

		<div v-else-if="notFound" data-testid="public-highlight-not-found" class="py-16 text-center">
			<Icon icon="lucide:unlink" class="mx-auto mb-4 h-12 w-12 text-gray-300 dark:text-gray-600" />
			<h1 class="mb-2 text-2xl font-bold text-gray-900 dark:text-gray-100">
				{{ t("highlights.sharedNotFoundTitle") }}
			</h1>
			<p class="text-gray-500 dark:text-gray-400">{{ t("highlights.sharedNotFoundDesc") }}</p>
			<NuxtLink
				to="/"
				class="mt-6 inline-flex items-center gap-2 rounded-xl border border-gray-200 px-4 py-2 text-sm font-medium hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-900"
			>
				<Icon icon="lucide:arrow-left" class="h-4 w-4" />
				{{ t("common.action.backHome") }}
			</NuxtLink>
		</div>

		<div v-else-if="loadFailed" class="py-16 text-center">
			<p role="alert" class="text-gray-500 dark:text-gray-400">
				{{ t("highlights.sharedLoadFailed") }}
			</p>
			<button
				type="button"
				class="mt-4 inline-flex items-center gap-2 rounded-xl border border-gray-200 px-4 py-2 text-sm font-medium hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-900"
				@click="load"
			>
				<Icon icon="lucide:refresh-cw" class="h-4 w-4" />
				{{ t("highlights.sharedRetry") }}
			</button>
		</div>

		<article v-else-if="highlight" data-testid="public-highlight">
			<header
				class="mb-5 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-amber-600 dark:text-amber-400"
			>
				<Icon icon="lucide:quote" class="h-4 w-4" />
				{{ t("highlights.sharedTitle") }}
			</header>

			<blockquote
				data-testid="public-highlight-quote"
				class="rounded-2xl border border-amber-100 bg-amber-50/60 p-6 text-lg leading-relaxed text-gray-800 dark:border-amber-900/50 dark:bg-amber-950/20 dark:text-gray-100"
			>
				{{ highlight.text }}
			</blockquote>

			<div class="mt-6 flex flex-col gap-3">
				<NuxtLink
					:to="`/posts/${highlight.post.slug}`"
					data-testid="public-highlight-post"
					class="inline-flex flex-col gap-1 rounded-xl border border-gray-100 p-4 hover:border-emerald-200 dark:border-gray-800 dark:hover:border-emerald-800 transition-colors"
				>
					<span class="text-xs text-gray-400">{{ t("highlights.sharedSource") }}</span>
					<span class="font-semibold text-gray-900 dark:text-gray-100">
						{{ highlight.post.title }}
					</span>
				</NuxtLink>
				<div
					class="flex flex-wrap items-center justify-between gap-3 text-sm text-gray-500 dark:text-gray-400"
				>
					<NuxtLink
						:to="`/readers/${highlight.reader.id}`"
						class="font-medium text-gray-600 hover:text-emerald-600 dark:text-gray-300 dark:hover:text-emerald-400"
					>
						{{ highlight.reader.display_name || t("readerProfile.anonymousName") }}
					</NuxtLink>
					<time v-if="highlight.created_at" :datetime="highlight.created_at">
						{{ formatPostDate(highlight.created_at, locale) }}
					</time>
				</div>
			</div>

			<div class="mt-6 flex flex-wrap items-center gap-3">
				<NuxtLink
					:to="`/posts/${highlight.post.slug}`"
					class="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-700 transition-colors"
				>
					{{ t("highlights.sharedCta") }}
				</NuxtLink>
				<button
					type="button"
					data-testid="public-highlight-copy"
					class="inline-flex items-center gap-2 rounded-xl border border-gray-200 px-4 py-2 text-sm font-medium text-gray-600 hover:bg-gray-50 dark:border-gray-700 dark:text-gray-300 dark:hover:bg-gray-900 transition-colors"
					@click="copyShareLink"
				>
					<Icon icon="lucide:link" class="h-4 w-4" />
					{{ copiedKey === "share" ? t("highlights.linkCopied") : t("highlights.copyLink") }}
				</button>
			</div>
		</article>
	</div>
</template>
