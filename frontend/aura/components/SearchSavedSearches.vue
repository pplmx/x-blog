<script setup lang="ts">
import { onMounted, ref, watch } from "vue";

import {
	createReaderSavedSearch,
	deleteReaderSavedSearch,
	getReaderSavedSearches,
	type ReaderSavedSearch,
	setReaderSavedSearchNotify,
} from "~~/api/reader/savedSearches";
import { scrollToPageTop } from "~~/composables/scrollToTop";
import { useReaderAuth } from "~~/composables/useReaderAuth";
import { buildSearchFeedHref } from "~~/utils/searchFeed";
import { buildSavedSearchesOpml } from "~~/utils/searchOpml";

export interface SavedSearchCurrent {
	q: string;
	category?: string;
	tag?: string;
	series?: string;
	author_id?: number;
	language?: "zh" | "en";
	sort?: "relevance" | "newest" | "oldest" | "views";
	date_from?: string;
	date_to?: string;
}

const props = defineProps<{
	canSave: boolean;
	current: SavedSearchCurrent | null;
}>();

const { t } = useLang();
const { isAuthenticated } = useReaderAuth();

const items = ref<ReaderSavedSearch[]>([]);
const loading = ref(false);
const loadFailed = ref(false);
const saving = ref(false);
const actionFailed = ref(false);
const busyId = ref<number | null>(null);

async function load(): Promise<void> {
	if (!isAuthenticated.value) {
		items.value = [];
		loadFailed.value = false;
		return;
	}
	loading.value = true;
	loadFailed.value = false;
	try {
		const res = await getReaderSavedSearches();
		items.value = res.items ?? [];
	} catch {
		loadFailed.value = true;
	} finally {
		loading.value = false;
	}
}

onMounted(() => {
	if (isAuthenticated.value) void load();
});

watch(isAuthenticated, (authed) => {
	if (authed) void load();
	else {
		items.value = [];
		loadFailed.value = false;
		actionFailed.value = false;
	}
});

async function saveCurrent(): Promise<void> {
	if (!props.canSave || !props.current || saving.value) return;
	const name = window.prompt(t("search.saved.namePrompt"))?.trim();
	if (!name) return;
	saving.value = true;
	actionFailed.value = false;
	try {
		await createReaderSavedSearch({
			name,
			q: props.current.q,
			category: props.current.category ?? null,
			tag: props.current.tag ?? null,
			series: props.current.series ?? null,
			author_id: props.current.author_id ?? null,
			language: props.current.language ?? null,
			sort: props.current.sort ?? "relevance",
			date_from: props.current.date_from ?? null,
			date_to: props.current.date_to ?? null,
			notify: true,
		});
		await load();
	} catch {
		actionFailed.value = true;
	} finally {
		saving.value = false;
	}
}

function savedSearchFeedHref(item: ReaderSavedSearch, format: "rss" | "json"): string {
	return buildSearchFeedHref(
		{
			q: item.q,
			category: item.category,
			tag: item.tag,
			series: item.series,
			author_id: item.author_id,
			language: item.language,
			sort: item.sort,
			date_from: item.date_from,
			date_to: item.date_to,
		},
		format,
	);
}

function applySavedSearch(item: ReaderSavedSearch): void {
	const query: Record<string, string> = { q: item.q, page: "1" };
	if (item.category) query.category = item.category;
	if (item.tag) query.tag = item.tag;
	if (item.series) query.series = item.series;
	if (item.author_id != null) query.author_id = String(item.author_id);
	if (item.language) query.language = item.language;
	if (item.sort && item.sort !== "relevance") query.sort = item.sort;
	if (item.date_from) query.date_from = item.date_from;
	if (item.date_to) query.date_to = item.date_to;
	void navigateTo({ query });
	scrollToPageTop();
}

async function toggleNotify(item: ReaderSavedSearch): Promise<void> {
	if (busyId.value != null) return;
	busyId.value = item.id;
	actionFailed.value = false;
	try {
		const updated = await setReaderSavedSearchNotify(item.id, !item.notify);
		Object.assign(item, updated);
	} catch {
		actionFailed.value = true;
	} finally {
		busyId.value = null;
	}
}

function exportSavedSearchesOpml(): void {
	if (!items.value.length || typeof window === "undefined" || typeof document === "undefined") {
		return;
	}
	if (typeof URL === "undefined" || typeof URL.createObjectURL !== "function") return;
	const opml = buildSavedSearchesOpml(items.value, window.location.origin);
	const blob = new Blob([opml], { type: "text/x-opml;charset=utf-8" });
	const url = URL.createObjectURL(blob);
	const link = document.createElement("a");
	link.href = url;
	link.download = "x-blog-saved-searches.opml";
	link.style.display = "none";
	document.body.appendChild(link);
	try {
		link.click();
	} finally {
		link.remove();
		if (typeof URL.revokeObjectURL === "function") {
			window.setTimeout(() => URL.revokeObjectURL(url), 0);
		}
	}
}

async function removeSavedSearch(item: ReaderSavedSearch): Promise<void> {
	if (busyId.value != null) return;
	if (!confirm(t("search.saved.deleteConfirm", { name: item.name }))) return;
	busyId.value = item.id;
	actionFailed.value = false;
	try {
		await deleteReaderSavedSearch(item.id);
		items.value = items.value.filter((row) => row.id !== item.id);
	} catch {
		actionFailed.value = true;
	} finally {
		busyId.value = null;
	}
}
</script>

<template>
	<div
		v-if="isAuthenticated && (items.length || canSave || loadFailed || actionFailed)"
		data-testid="saved-searches"
		class="mb-4 flex flex-wrap items-center gap-2 text-xs"
	>
		<span class="inline-flex items-center gap-1 text-gray-500 dark:text-gray-400">
			<Icon icon="lucide:bookmark-check" class="w-3.5 h-3.5" />
			{{ t("search.saved.label") }}
		</span>

		<div
			v-for="item in items"
			:key="item.id"
			class="inline-flex items-center overflow-hidden rounded-full border border-gray-200 dark:border-gray-700"
		>
			<button
				type="button"
				data-testid="saved-search-open"
				class="px-2.5 py-1 font-medium text-gray-700 hover:bg-gray-50 dark:text-gray-200 dark:hover:bg-gray-800 transition-colors"
				@click="applySavedSearch(item)"
			>
				{{ item.name }}
			</button>
			<a
				:href="savedSearchFeedHref(item, 'rss')"
				target="_blank"
				rel="noopener noreferrer"
				data-testid="saved-search-rss"
				:title="t('search.saved.feedRss', { name: item.name })"
				:aria-label="t('search.saved.feedRss', { name: item.name })"
				class="border-l border-gray-200 dark:border-gray-700 px-2 py-1 text-gray-400 hover:bg-orange-50 hover:text-orange-600 dark:hover:bg-orange-950/40 dark:hover:text-orange-400 transition-colors"
			>
				<Icon icon="lucide:rss" class="w-3.5 h-3.5" />
			</a>
			<a
				:href="savedSearchFeedHref(item, 'json')"
				target="_blank"
				rel="noopener noreferrer"
				data-testid="saved-search-json"
				:title="t('search.saved.feedJson', { name: item.name })"
				:aria-label="t('search.saved.feedJson', { name: item.name })"
				class="border-l border-gray-200 dark:border-gray-700 px-2 py-1 text-gray-400 hover:bg-blue-50 hover:text-blue-600 dark:hover:bg-blue-950/40 dark:hover:text-blue-400 transition-colors"
			>
				<Icon icon="lucide:braces" class="w-3.5 h-3.5" />
			</a>
			<button
				type="button"
				data-testid="saved-search-notify"
				:aria-pressed="item.notify"
				:aria-label="t('search.saved.notifyAria', { name: item.name })"
				:title="item.notify ? t('search.saved.notifyOn') : t('search.saved.notifyOff')"
				:disabled="busyId != null"
				class="border-l border-gray-200 dark:border-gray-700 px-2 py-1 transition-colors disabled:opacity-50"
				:class="
					item.notify
						? 'text-blue-600 dark:text-blue-400 hover:bg-blue-50 dark:hover:bg-blue-950/40'
						: 'text-gray-400 hover:bg-gray-50 dark:hover:bg-gray-800'
				"
				@click="toggleNotify(item)"
			>
				<Icon :icon="item.notify ? 'lucide:bell-ring' : 'lucide:bell-off'" class="w-3.5 h-3.5" />
			</button>
			<button
				type="button"
				data-testid="saved-search-delete"
				:aria-label="t('search.saved.deleteAria', { name: item.name })"
				:disabled="busyId != null"
				class="border-l border-gray-200 dark:border-gray-700 px-2 py-1 text-gray-400 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/40 dark:hover:text-red-400 transition-colors disabled:opacity-50"
				@click="removeSavedSearch(item)"
			>
				<Icon icon="lucide:x" class="w-3.5 h-3.5" />
			</button>
		</div>

		<button
			v-if="canSave"
			type="button"
			data-testid="saved-search-save"
			:disabled="saving"
			class="inline-flex items-center gap-1 rounded-full border border-dashed border-gray-300 dark:border-gray-600 px-2.5 py-1 font-medium text-gray-600 dark:text-gray-300 hover:border-blue-500 hover:text-blue-600 dark:hover:border-blue-400 dark:hover:text-blue-400 transition-colors disabled:opacity-50"
			@click="saveCurrent"
		>
			<Icon icon="lucide:bookmark-plus" class="w-3.5 h-3.5" />
			{{ t(saving ? "search.saved.saving" : "search.saved.save") }}
		</button>
		<button
			v-if="items.length"
			type="button"
			data-testid="saved-search-export-opml"
			class="inline-flex items-center gap-1 rounded-full border border-gray-200 dark:border-gray-700 px-2.5 py-1 font-medium text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
			@click="exportSavedSearchesOpml"
		>
			<Icon icon="lucide:download" class="w-3.5 h-3.5" />
			{{ t("search.saved.exportOpml") }}
		</button>

		<span v-if="loading && !items.length" role="status" class="text-gray-400">
			{{ t("search.saved.loading") }}
		</span>

		<template v-if="loadFailed">
			<span role="alert" class="text-red-600 dark:text-red-400">
				{{ t("search.saved.failed") }}
			</span>
			<button
				type="button"
				data-testid="saved-search-retry"
				class="rounded-full border border-gray-200 dark:border-gray-700 px-2.5 py-1 font-medium text-gray-600 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800"
				@click="load"
			>
				{{ t("search.saved.retry") }}
			</button>
		</template>
		<span v-else-if="actionFailed" role="alert" class="text-red-600 dark:text-red-400">
			{{ t("search.saved.failed") }}
		</span>
	</div>
</template>
