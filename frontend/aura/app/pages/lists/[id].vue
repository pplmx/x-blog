<script setup lang="ts">
/** Anonymous read-only share page for an explicitly public bookmark folder. */
import { computed, ref, watch } from "vue";

import { apiErrorStatus } from "~~/api/errors";
import { getPublicReadingList, type PublicReadingListPage } from "~~/api/public/readingLists";
import { useClipboardCopy } from "~~/composables/useClipboardCopy";
import { useLatestRequest } from "~~/composables/useLatestRequest";
import { scrollToPageTop } from "~~/composables/scrollToTop";
import { usePageClamp, usePaginationMeta, useRoutePage } from "~~/composables/useRoutePagination";
import { useSeo } from "~~/composables/useSeo";

const { t, locale } = useLang();
const route = useRoute();
const listId = computed(() => Number(route.params.id));
const page = useRoutePage();
const { copiedKey, copy } = useClipboardCopy();

const loading = ref(true);
const loadFailed = ref(false);
const notFound = ref(false);
const data = ref<PublicReadingListPage | null>(null);
const ownerName = computed(() => data.value?.owner.display_name || t("readingLists.ownerFallback"));

useSeo(() => {
	if (notFound.value) {
		return {
			title: t("readingLists.notFoundTitle"),
			description: t("readingLists.notFoundDesc"),
			path: `/lists/${listId.value}`,
			noindex: true,
			locale: locale.value,
		};
	}
	if (!data.value) {
		return {
			title: t("readingLists.seoTitle", { name: t("readingLists.ownerFallback") }),
			description: t("readingLists.seoDesc", {
				owner: t("readingLists.ownerFallback"),
				name: t("readingLists.eyebrow"),
			}),
			path: `/lists/${listId.value}`,
			noindex: true,
			locale: locale.value,
		};
	}
	return {
		title: t("readingLists.seoTitle", { name: data.value.list.name }),
		description: t("readingLists.seoDesc", { owner: ownerName.value, name: data.value.list.name }),
		path: page.value > 1 ? `/lists/${listId.value}?page=${page.value}` : `/lists/${listId.value}`,
		locale: locale.value,
		pagination: {
			page: data.value.pagination.page || 1,
			totalPages: data.value.pagination.total_pages ?? 1,
			pagePath: (pg: number) =>
				pg > 1 ? `/lists/${listId.value}?page=${pg}` : `/lists/${listId.value}`,
		},
	};
});

const listRequest = useLatestRequest();

async function load() {
	const seq = listRequest.start();
	loading.value = true;
	loadFailed.value = false;
	notFound.value = false;
	if (!Number.isInteger(listId.value) || listId.value < 1) {
		data.value = null;
		notFound.value = true;
		loading.value = false;
		return;
	}
	try {
		const res = await getPublicReadingList(listId.value, page.value, 20);
		if (!listRequest.isCurrent(seq)) return;
		data.value = res;
	} catch (cause) {
		if (!listRequest.isCurrent(seq)) return;
		if (apiErrorStatus(cause) === 404) {
			notFound.value = true;
			data.value = null;
		} else {
			loadFailed.value = true;
		}
	} finally {
		if (listRequest.isCurrent(seq)) loading.value = false;
	}
}

watch([listId, page], () => {
	void load();
});

await load();

if (import.meta.server && notFound.value) {
	setResponseStatus(404);
}

const pagination = computed(() => data.value?.pagination ?? null);
usePageClamp(
	() => pagination.value,
	page,
	(last) => (last >= 1 ? { page: String(last) } : {}),
	{ clampEmpty: true },
);
const { paginationTokens, pageAnnouncement } = usePaginationMeta(() => pagination.value, page);

function goToPage(pg: number | string) {
	if (typeof pg !== "number") return;
	void navigateTo({ query: pg === 1 ? {} : { page: String(pg) } });
	scrollToPageTop();
}

async function copyShareLink() {
	const url = new URL(`/lists/${listId.value}`, window.location.origin).toString();
	await copy("share", url);
}
</script>

<template>
	<div class="mx-auto max-w-5xl px-4 py-12 sm:py-16">
		<div v-if="loading" class="space-y-4" role="status" aria-busy="true">
			<div class="h-8 w-1/3 rounded bg-gray-100 dark:bg-gray-800 animate-pulse" />
			<div class="h-24 rounded-2xl bg-gray-100 dark:bg-gray-800 animate-pulse" />
			<div class="grid gap-4 sm:grid-cols-2">
				<div
					v-for="i in 2"
					:key="i"
					class="h-56 rounded-2xl bg-gray-100 dark:bg-gray-800 animate-pulse"
				/>
			</div>
			<span class="sr-only">{{ t("readingLists.loading") }}</span>
		</div>

		<div v-else-if="notFound" data-testid="public-reading-list-not-found" class="py-16 text-center">
			<Icon icon="lucide:unlink" class="mx-auto mb-4 h-12 w-12 text-gray-300 dark:text-gray-600" />
			<h1 class="mb-2 text-2xl font-bold text-gray-900 dark:text-gray-100">
				{{ t("readingLists.notFoundTitle") }}
			</h1>
			<p class="text-gray-500 dark:text-gray-400">{{ t("readingLists.notFoundDesc") }}</p>
			<NuxtLink
				to="/"
				class="mt-6 inline-flex items-center gap-2 rounded-xl border border-gray-200 px-4 py-2 text-sm font-medium hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-900"
			>
				<Icon icon="lucide:arrow-left" class="h-4 w-4" />
				{{ t("readingLists.backHome") }}
			</NuxtLink>
		</div>

		<div v-else-if="loadFailed" class="py-16 text-center">
			<p role="alert" class="text-gray-500 dark:text-gray-400">
				{{ t("readingLists.loadFailed") }}
			</p>
			<button
				type="button"
				data-testid="public-reading-list-retry"
				class="mt-4 inline-flex items-center gap-2 rounded-xl border border-gray-200 px-4 py-2 text-sm font-medium hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-900"
				@click="load"
			>
				<Icon icon="lucide:refresh-cw" class="h-4 w-4" />
				{{ t("common.action.retry") }}
			</button>
		</div>

		<div v-else-if="data" data-testid="public-reading-list">
			<header
				class="mb-8 rounded-2xl border border-violet-100 dark:border-violet-900/50 bg-violet-50/40 dark:bg-violet-950/20 p-6"
			>
				<div
					class="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-violet-600 dark:text-violet-400"
				>
					<Icon icon="lucide:list" class="h-4 w-4" />
					{{ t("readingLists.eyebrow") }}
				</div>
				<h1 class="text-3xl font-bold text-gray-900 dark:text-gray-100">{{ data.list.name }}</h1>
				<div class="mt-4 flex flex-wrap items-center justify-between gap-4">
					<NuxtLink
						:to="`/readers/${data.owner.id}`"
						class="inline-flex items-center gap-2 text-sm text-gray-600 hover:text-violet-600 dark:text-gray-300 dark:hover:text-violet-400"
					>
						<ReaderAvatar
							:url="data.owner.avatar_url"
							:name="data.owner.display_name"
							size="w-7 h-7"
						/>
						<span>{{ t("readingLists.byOwner", { name: ownerName }) }}</span>
					</NuxtLink>
					<div class="flex flex-wrap items-center gap-2">
						<a
							:href="`/rss/lists/${data.list.id}/feed.xml`"
							data-testid="public-reading-list-rss"
							:title="t('readingLists.feedTitle')"
							:aria-label="t('readingLists.feedRssAria', { name: data.list.name })"
							class="inline-flex items-center gap-1 rounded-lg border border-gray-200 dark:border-gray-700 px-2.5 py-1 text-xs font-medium text-orange-700 dark:text-orange-300 hover:bg-white dark:hover:bg-gray-900 transition-colors"
						>
							<Icon icon="lucide:rss" class="w-3.5 h-3.5" />
							RSS
						</a>
						<a
							:href="`/rss/lists/${data.list.id}/feed.json`"
							data-testid="public-reading-list-json"
							:title="t('readingLists.feedTitle')"
							:aria-label="t('readingLists.feedJsonAria', { name: data.list.name })"
							class="inline-flex items-center gap-1 rounded-lg border border-gray-200 dark:border-gray-700 px-2.5 py-1 text-xs font-medium text-gray-600 hover:bg-white dark:text-gray-300 dark:hover:bg-gray-900 transition-colors"
						>
							<Icon icon="lucide:code-2" class="w-3.5 h-3.5" />
							JSON
						</a>
						<button
							type="button"
							data-testid="public-reading-list-copy"
							class="inline-flex items-center gap-1.5 rounded-lg border border-gray-200 dark:border-gray-700 px-2.5 py-1 text-xs font-medium text-gray-600 hover:bg-white dark:text-gray-300 dark:hover:bg-gray-900 transition-colors"
							@click="copyShareLink"
						>
							<Icon icon="lucide:link" class="w-3.5 h-3.5" />
							{{
								copiedKey === "share" ? t("readingLists.linkCopied") : t("readingLists.copyLink")
							}}
						</button>
					</div>
				</div>
			</header>

			<span role="status" aria-live="polite" class="sr-only">{{ pageAnnouncement }}</span>
			<p v-if="data.pagination" class="mb-4 text-sm text-gray-500 dark:text-gray-400">
				{{ t("readingLists.countLabel", { count: data.pagination.total }) }}
			</p>

			<div v-if="data.items.length" class="grid gap-4 sm:grid-cols-2">
				<PostCard v-for="post in data.items" :key="post.id" :post="post" />
			</div>
			<p
				v-else
				data-testid="public-reading-list-empty"
				class="rounded-2xl border border-gray-100 dark:border-gray-800 py-12 text-center text-gray-500 dark:text-gray-400"
			>
				{{ t("readingLists.empty") }}
			</p>

			<div
				v-if="data.pagination.total_pages > 1"
				class="mt-8 flex items-center justify-center gap-2"
				role="navigation"
				:aria-label="data.list.name"
			>
				<button
					v-for="(pg, i) in paginationTokens"
					:key="pg === '…' ? `ellipsis-${i}` : pg"
					type="button"
					:disabled="pg === '…' || pg === page"
					:aria-current="pg !== '…' && pg === page ? 'page' : undefined"
					:class="[
						'px-3 py-1 rounded transition-colors',
						pg === '…'
							? 'cursor-default text-gray-400'
							: pg === page
								? 'bg-violet-600 text-white cursor-default'
								: 'border border-gray-200 dark:border-gray-700 hover:bg-gray-50 dark:hover:bg-gray-800',
					]"
					@click="goToPage(pg)"
				>
					{{ pg }}
				</button>
			</div>
		</div>
	</div>
</template>
