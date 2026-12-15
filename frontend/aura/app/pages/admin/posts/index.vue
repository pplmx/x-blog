<script setup lang="ts">
import type { AdminPost, AdminPostBatchTaxonomyRequest } from "~~/api/admin/posts";
import {
	batchUpdateAdminPostStatus,
	batchUpdateAdminPostTaxonomy,
	cloneAdminPost,
	deleteAdminPost,
	useAdminPosts,
} from "~~/api/admin/posts";
import { useAdminCategories, useAdminTags } from "~~/api/admin/taxonomy";
import { apiErrorMessage } from "~~/api/errors";
import { parseApiDate } from "~~/composables/apiDate";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();

useHead({ title: computed(() => t("admin.postsList.seoTitle")) });

// Two refs for the search box: the input's live text (v-model, per keystroke)
// and the debounced term that actually drives the query. Only the debounced
// value feeds queryParams, so the reactive listing path (below) refetches at
// most once per settled search — never on every keypress (media page pattern,
//). The state is a module singleton (useAdminPostListState): an editor
// Save/Cancel round-trip unmounts this page, and without the singleton the
// search/filter/page would reset to the unfiltered first page on return
// (part 1).
const { searchQuery, searchInput, statusFilter, currentPage } = useAdminPostListState();
const pageSize = 20;

const queryParams = computed(() => {
	const params: Record<string, string | number> = {
		limit: pageSize,
		skip: currentPage.value * pageSize,
	};
	if (searchQuery.value) params.q = searchQuery.value;
	if (statusFilter.value) params.status = statusFilter.value;
	return params;
});

// Pass the computed (a getter-backed path), NOT queryParams.value (a one-time
// snapshot): useFetch watches the path, so changing q/status/skip re-fetches
// with the new params. snapshotting at setup locked every later refresh() to
// the original URL and search/status/pagination did nothing.
const { data, pending, error, refresh } = await useAdminPosts(queryParams);
const posts = computed(() => data.value?.items ?? []);
const total = computed(() => data.value?.pagination?.total ?? 0);
const totalPages = computed(() => Math.ceil(total.value / pageSize));
const { data: categoriesData } = await useAdminCategories();
const { data: tagsData } = await useAdminTags();
const categories = computed(() => categoriesData.value ?? []);
const tags = computed(() => tagsData.value ?? []);

const isDeleting = ref(false);
const isCloningId = ref<number | null>(null);
const deleteError = ref<string | null>(null);
const debounceTimer = ref<ReturnType<typeof setTimeout> | null>(null);
const selectedIds = ref<Set<number>>(new Set());
const isBulkUpdating = ref(false);
const bulkError = ref<string | null>(null);
const bulkSuccess = ref<string | null>(null);
const bulkCategoryChoice = ref<string>("keep");
const bulkAddTagIds = ref<string[]>([]);
const bulkRemoveTagIds = ref<string[]>([]);

function toggleSelect(id: number) {
	const next = new Set(selectedIds.value);
	if (next.has(id)) next.delete(id);
	else next.add(id);
	selectedIds.value = next;
}

function toggleSelectAll() {
	if (selectedIds.value.size === posts.value.length && posts.value.length > 0) {
		selectedIds.value = new Set();
		return;
	}
	selectedIds.value = new Set(posts.value.map((post) => post.id));
}

function resetBulkTaxonomy() {
	bulkCategoryChoice.value = "keep";
	bulkAddTagIds.value = [];
	bulkRemoveTagIds.value = [];
}

function clearSelection() {
	selectedIds.value = new Set();
	resetBulkTaxonomy();
	bulkError.value = null;
	bulkSuccess.value = null;
}

async function bulkSetStatus(status: "draft" | "published") {
	if (isBulkUpdating.value || selectedIds.value.size === 0) return;
	const ids = Array.from(selectedIds.value);
	isBulkUpdating.value = true;
	bulkError.value = null;
	bulkSuccess.value = null;
	try {
		const result = await batchUpdateAdminPostStatus(ids, status);
		selectedIds.value = new Set();
		resetBulkTaxonomy();
		bulkSuccess.value =
			status === "published"
				? t("admin.postsList.bulkPublished", { n: result.updated })
				: t("admin.postsList.bulkDrafted", { n: result.updated });
		await refresh();
	} catch (e) {
		bulkError.value = apiErrorMessage(e, t("admin.postsList.bulkUpdateFailed"));
	} finally {
		isBulkUpdating.value = false;
	}
}

async function bulkUpdateTaxonomy() {
	if (isBulkUpdating.value || selectedIds.value.size === 0) return;
	const payload: AdminPostBatchTaxonomyRequest = { ids: Array.from(selectedIds.value) };
	if (bulkCategoryChoice.value === "clear") payload.category_id = null;
	else if (bulkCategoryChoice.value !== "keep") {
		payload.category_id = Number(bulkCategoryChoice.value);
	}
	if (bulkAddTagIds.value.length > 0) payload.add_tag_ids = bulkAddTagIds.value.map(Number);
	if (bulkRemoveTagIds.value.length > 0)
		payload.remove_tag_ids = bulkRemoveTagIds.value.map(Number);
	if (payload.category_id === undefined && !payload.add_tag_ids && !payload.remove_tag_ids) {
		bulkError.value = t("admin.postsList.bulkTaxonomyEmpty");
		return;
	}
	isBulkUpdating.value = true;
	bulkError.value = null;
	bulkSuccess.value = null;
	try {
		const result = await batchUpdateAdminPostTaxonomy(payload);
		selectedIds.value = new Set();
		resetBulkTaxonomy();
		bulkSuccess.value = t("admin.postsList.bulkTaxonomyUpdated", { n: result.updated });
		await refresh();
	} catch (e) {
		bulkError.value = apiErrorMessage(e, t("admin.postsList.bulkUpdateFailed"));
	} finally {
		isBulkUpdating.value = false;
	}
}

// A failed delete's banner must not linger as a stale claim over a later,
// unrelated filtered list — any search/status/page change clears it (deep-dive
// finding; same hygiene rule as the comments page's resetFeedback).
watch(queryParams, () => {
	deleteError.value = null;
	selectedIds.value = new Set();
	resetBulkTaxonomy();
	bulkError.value = null;
	bulkSuccess.value = null;
});

// Debounced search: typing updates searchInput immediately (the box stays
// responsive) but only the settled term flips searchQuery, which re-runs the
// watched path — one refetch per search, not per keystroke. Reset to page 1
// for the fresh result set.
function onSearchInput() {
	if (debounceTimer.value) clearTimeout(debounceTimer.value);
	debounceTimer.value = setTimeout(() => {
		debounceTimer.value = null;
		searchQuery.value = searchInput.value.trim();
		currentPage.value = 0;
	}, 300);
}

// Same timer-leak class the media page fixed: a 300ms debounce
// armed right before SPA navigation away would otherwise fire on the
// unmounted instance and issue a stray refetch.
onBeforeUnmount(() => {
	if (debounceTimer.value) clearTimeout(debounceTimer.value);
});

function onStatusChange() {
	currentPage.value = 0;
}

/** Bounded 0-based navigation: rapid Next clicks on stale `totalPages` could
 *  push currentPage past the last page and strand on a false empty/"create
 *  first post" state — each click is guarded against the current bounds
 *  (deep-dive finding; 0-based analogue of the media page's goToPage). */
function goToPage(page: number) {
	const last = Math.max(0, totalPages.value - 1);
	if (page < 0 || page > last) return;
	currentPage.value = page;
}

async function handleClone(id: number) {
	if (isCloningId.value !== null) return; // single-flight across rows
	isCloningId.value = id;
	deleteError.value = null;
	try {
		const { id: newId } = await cloneAdminPost(id);
		// Land straight in the new draft's editor — the whole point is to
		// rework the copy, and the fresh slug means no conflict.
		await navigateTo(`/admin/posts/${newId}`);
	} catch (e) {
		// A silent failure looks like "nothing happened" — surface it.
		deleteError.value = e instanceof Error ? e.message : t("admin.postsList.cloneFailed");
	} finally {
		isCloningId.value = null;
	}
}

async function handleDelete(id: number) {
	if (isDeleting.value) return; // single-flight
	if (!confirm(t("admin.postsList.confirmDelete"))) return;
	isDeleting.value = true;
	const remaining = new Set(selectedIds.value);
	remaining.delete(id);
	selectedIds.value = remaining;
	deleteError.value = null;
	try {
		await deleteAdminPost(id);
		await refresh();
		// Deleting the last item of the last page must not strand the operator
		// on an out-of-range page showing a false "empty" (deep-dive re-audit):
		// the new page count is known only after the refresh, so clamp — the
		// clamped currentPage re-runs the watched listing path automatically.
		const maxPage = Math.max(0, totalPages.value - 1);
		if (currentPage.value > maxPage) {
			currentPage.value = maxPage;
		}
	} catch (e) {
		// A silent failure looks like "nothing happened" — surface it.
		deleteError.value = e instanceof Error ? e.message : t("admin.postsList.deleteFailed");
	} finally {
		isDeleting.value = false;
	}
}

// Status classification mirrors the backend (admin_list_posts/stats): a post is
// "scheduled" only when it is PUBLISHED and its publish_at is in the future —
// not yet live. A draft with a future publish_at is still a draft (published
// is False). The old `!published && publish_at` rule was inverted: it mislabeled
// a real scheduled post as published and a draft-with-future-date as scheduled.
function isScheduled(post: AdminPost): boolean {
	return (
		post.published &&
		!!post.publish_at &&
		(parseApiDate(post.publish_at)?.getTime() ?? 0) > Date.now()
	);
}

function languageLabel(language: string | undefined): string {
	if (language === "en") return t("admin.postsList.languageEn");
	if (language === "zh") return t("admin.postsList.languageZh");
	return "-";
}

function statusLabel(post: AdminPost): string {
	if (isScheduled(post)) return t("admin.postsList.scheduled");
	if (post.published) return t("admin.postsList.published");
	return t("admin.postsList.draft");
}

function statusColor(post: AdminPost): string {
	if (isScheduled(post))
		return "bg-purple-50 dark:bg-purple-900/30 text-purple-700 dark:text-purple-400";
	if (post.published) return "bg-green-50 dark:bg-green-900/30 text-green-700 dark:text-green-400";
	return "bg-amber-50 dark:bg-amber-900/30 text-amber-700 dark:text-amber-400";
}

function statusDot(post: AdminPost): string {
	if (isScheduled(post)) return "bg-purple-500";
	if (post.published) return "bg-green-500";
	return "bg-amber-500";
}

// What the "Date" column means per status (deep-dive finding): the old
// column always showed created_at, so a Scheduled post showed its *draft*
// creation date next to the "Scheduled" chip — the operator could not see when
// it goes live — and stale drafts were indistinguishable from fresh ones. Now:
//   · scheduled → publish_at (when it actually goes live)
//   · published → publish_at ?? created_at (the effective publish time the
//     feed/readers see — matches dashboard/detail effective-publish semantics)
//   · draft     → updated_at (most recent edit, so fresh drafts stand out)
// Falls back to created_at for any missing field.
function displayDate(post: AdminPost): string {
	const target = isScheduled(post)
		? post.publish_at
		: post.published
			? (post.publish_at ?? post.created_at)
			: (post.updated_at ?? post.created_at);
	// Compact "short month" form — same as the sibling admin tables
	// (newsletter/readers/comments), not the ambiguous bare 9/22/2026 default.
	return (
		parseApiDate(target)?.toLocaleDateString(locale.value === "zh" ? "zh-CN" : "en-US", {
			year: "numeric",
			month: "short",
			day: "numeric",
		}) ?? ""
	);
}
</script>

<template>
	<div>
		<div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-6">
			<div>
				<h1
					class="text-2xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
				>
					{{ t("admin.postsList.title") }}
				</h1>
				<p class="text-sm text-gray-500 dark:text-gray-400 mt-1">
					{{ t("admin.postsList.summary", { n: total }) }}
				</p>
			</div>
			<div class="flex flex-wrap items-center gap-2">
				<NuxtLink
					to="/admin/import"
					class="inline-flex items-center gap-2 px-4 py-2.5 border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-300 rounded-xl font-medium hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				>
					<Icon icon="lucide:upload" class="w-4 h-4" />
					{{ t("admin.postsList.importMarkdown") }}
				</NuxtLink>
				<NuxtLink
					to="/admin/posts/new"
					class="inline-flex items-center gap-2 px-5 py-2.5 bg-gradient-to-r from-blue-500 to-indigo-500 text-white rounded-xl font-medium hover:from-blue-600 hover:to-indigo-600 shadow-md shadow-blue-500/20 transition-all"
				>
					<Icon icon="lucide:plus" class="w-4 h-4" />
					{{ t("admin.postsList.newPost") }}
				</NuxtLink>
			</div>
		</div>

		<div
			role="alert"
			v-if="deleteError"
			class="mb-4 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
		>
			{{ deleteError }}
		</div>

		<div
			v-if="selectedIds.size > 0"
			class="mb-4 rounded-xl border border-blue-100 dark:border-blue-900 bg-blue-50/70 dark:bg-blue-900/20 px-4 py-3 space-y-3"
		>
			<div class="flex flex-wrap items-center gap-2">
				<span class="text-sm text-blue-800 dark:text-blue-300">
					{{ t("admin.postsList.selectedCount", { n: selectedIds.size }) }}
				</span>
				<button
					type="button"
					:disabled="isBulkUpdating"
					class="px-3 py-1.5 text-sm bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50 transition-colors"
					@click="bulkSetStatus('published')"
				>
					{{ t("admin.postsList.publishSelected") }}
				</button>
				<button
					type="button"
					:disabled="isBulkUpdating"
					class="px-3 py-1.5 text-sm bg-amber-50 dark:bg-amber-900/30 text-amber-700 dark:text-amber-300 rounded-lg hover:bg-amber-100 dark:hover:bg-amber-900/50 disabled:opacity-50 transition-colors"
					@click="bulkSetStatus('draft')"
				>
					{{ t("admin.postsList.draftSelected") }}
				</button>
				<button
					type="button"
					:disabled="isBulkUpdating"
					class="px-3 py-1.5 text-sm text-gray-600 dark:text-gray-400 rounded-lg hover:bg-white dark:hover:bg-gray-800 disabled:opacity-50 transition-colors"
					@click="clearSelection"
				>
					{{ t("common.action.cancel") }}
				</button>
				<span v-if="isBulkUpdating" class="text-xs text-blue-700 dark:text-blue-300">
					{{ t("admin.postsList.bulkUpdating") }}
				</span>
			</div>
			<div
				class="flex flex-wrap items-end gap-3 border-t border-blue-100 dark:border-blue-900 pt-3"
			>
				<label class="flex flex-col gap-1 text-xs text-blue-900/80 dark:text-blue-200">
					{{ t("admin.postsList.bulkCategoryLabel") }}
					<select
						v-model="bulkCategoryChoice"
						name="bulk-category"
						:disabled="isBulkUpdating"
						class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-2 py-1.5 text-sm text-gray-700 dark:text-gray-200"
					>
						<option value="keep">{{ t("admin.postsList.bulkCategoryKeep") }}</option>
						<option value="clear">{{ t("admin.postsList.bulkCategoryClear") }}</option>
						<option v-for="category in categories" :key="category.id" :value="String(category.id)">
							{{ category.name }}
						</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs text-blue-900/80 dark:text-blue-200">
					{{ t("admin.postsList.bulkAddTags") }}
					<select
						v-model="bulkAddTagIds"
						name="bulk-add-tags"
						multiple
						:disabled="isBulkUpdating"
						class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-2 py-1 text-sm text-gray-700 dark:text-gray-200 min-w-28 h-16"
					>
						<option v-for="tag in tags" :key="tag.id" :value="String(tag.id)">
							{{ tag.name }}
						</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs text-blue-900/80 dark:text-blue-200">
					{{ t("admin.postsList.bulkRemoveTags") }}
					<select
						v-model="bulkRemoveTagIds"
						name="bulk-remove-tags"
						multiple
						:disabled="isBulkUpdating"
						class="rounded-lg border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-2 py-1 text-sm text-gray-700 dark:text-gray-200 min-w-28 h-16"
					>
						<option v-for="tag in tags" :key="tag.id" :value="String(tag.id)">
							{{ tag.name }}
						</option>
					</select>
				</label>
				<button
					type="button"
					:disabled="isBulkUpdating"
					class="px-3 py-1.5 text-sm bg-indigo-600 text-white rounded-lg hover:bg-indigo-700 disabled:opacity-50 transition-colors"
					@click="bulkUpdateTaxonomy"
				>
					{{ t("admin.postsList.bulkApplyTaxonomy") }}
				</button>
			</div>
		</div>

		<div
			v-if="bulkError"
			role="alert"
			class="mb-4 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
		>
			{{ bulkError }}
		</div>
		<div
			v-if="bulkSuccess"
			role="status"
			class="mb-4 px-4 py-3 rounded-xl border border-emerald-200 dark:border-emerald-800 bg-emerald-50 dark:bg-emerald-900/20 text-sm text-emerald-700 dark:text-emerald-300"
		>
			{{ bulkSuccess }}
		</div>

		<div class="flex flex-col sm:flex-row gap-3 mb-4">
			<div class="relative flex-1">
				<Icon
					icon="lucide:search"
					class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400"
				/>
				<input
					v-model="searchInput"
					type="text"
					:placeholder="t('admin.postsList.searchPlaceholder')"
					:aria-label="t('admin.postsList.searchPlaceholder')"
					class="search-input w-full pl-9 pr-4 py-2 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
					@input="onSearchInput"
				/>
			</div>
			<select
				v-model="statusFilter"
				name="status-filter"
				:aria-label="t('admin.postsList.allStatus')"
				class="w-full sm:w-40 rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 px-3 py-2 text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent transition-all"
				@change="onStatusChange"
			>
				<option value="">{{ t("admin.postsList.allStatus") }}</option>
				<option value="published">{{ t("admin.postsList.published") }}</option>
				<option value="draft">{{ t("admin.postsList.draft") }}</option>
				<option value="scheduled">{{ t("admin.postsList.scheduled") }}</option>
			</select>
		</div>

		<!-- In-flight refetch bar: keeps stale rows mounted while the list
         refreshes (search/status/page) instead of wiping to a spinner.
         role=status so the refetch swap is announced, not silent (deep-dive). -->
		<div
			v-if="pending && posts.length > 0"
			role="status"
			class="h-0.5 overflow-hidden rounded mb-4"
		>
			<div class="h-full w-full bg-blue-500/60 animate-pulse" />
			<span class="sr-only">{{ t("admin.postsList.loading") }}</span>
		</div>

		<!-- Spinner only when there is no content at all (initial load). -->
		<div v-if="pending && posts.length === 0" class="text-center py-12">
			<div role="status" class="inline-flex items-center gap-2 text-gray-500">
				<!-- Decorative: the role=status region's visible text already announces loading. -->
				<svg aria-hidden="true" class="animate-spin w-5 h-5" viewBox="0 0 24 24">
					<circle
						class="opacity-25"
						cx="12"
						cy="12"
						r="10"
						stroke="currentColor"
						stroke-width="4"
						fill="none"
					/>
					<path
						class="opacity-75"
						fill="currentColor"
						d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"
					/>
				</svg>
				{{ t("admin.postsList.loading") }}
			</div>
		</div>

		<!-- Error, but never while a refetch is in flight over stale rows: the stale
         table (with the slim bar above) is the honest view during a pending
         retry, not a stale error block (deep-dive finding). -->
		<div v-else-if="!pending && error" class="text-center py-12 text-red-500">
			<!-- Localized, never error.message: an HTTP failure's message is only
           ofetch's technical string, leaking the API URL in a wrong-language
           line. -->
			<p class="mb-4">{{ t("admin.postsList.loadFailed") }}</p>
			<button
				type="button"
				class="px-4 py-2 rounded-lg text-sm font-medium border border-gray-200 dark:border-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="() => refresh()"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<div
			v-else-if="posts.length === 0"
			class="flex flex-col items-center justify-center py-16 bg-gradient-to-br from-gray-50 dark:from-gray-800/50 to-white dark:to-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800"
		>
			<div
				class="w-16 h-16 rounded-full bg-gray-100 dark:bg-gray-800 flex items-center justify-center mb-4"
			>
				<Icon icon="lucide:file-text" class="w-8 h-8 text-gray-400" />
			</div>
			<h3 class="text-lg font-medium text-gray-700 dark:text-gray-300 mb-1">
				{{
					searchQuery || statusFilter
						? t("admin.postsList.empty.noMatchTitle")
						: t("admin.postsList.empty.title")
				}}
			</h3>
			<p class="text-sm text-gray-500 dark:text-gray-400 mb-4">
				{{
					searchQuery || statusFilter
						? t("admin.postsList.empty.noMatchHint")
						: t("admin.postsList.empty.hint")
				}}
			</p>
			<NuxtLink
				v-if="!searchQuery && !statusFilter"
				to="/admin/posts/new"
				class="inline-flex items-center gap-2 px-4 py-2 bg-blue-500 text-white rounded-lg hover:bg-blue-600 transition-colors"
			>
				<Icon icon="lucide:plus" class="w-4 h-4" />
				{{ t("admin.postsList.newPost") }}
			</NuxtLink>
		</div>

		<div
			v-else
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 overflow-hidden shadow-sm"
		>
			<div class="overflow-x-auto">
				<table class="w-full">
					<thead>
						<tr
							class="bg-gradient-to-r from-gray-50 dark:from-gray-800 to-white dark:to-gray-950 border-b border-gray-100 dark:border-gray-800"
						>
							<th scope="col" class="px-4 py-4">
								<input
									type="checkbox"
									class="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
									:aria-label="t('admin.postsList.selectAll')"
									:checked="
										posts.length > 0 && selectedIds.size > 0 && selectedIds.size === posts.length
									"
									:indeterminate="selectedIds.size > 0 && selectedIds.size < posts.length"
									@change="toggleSelectAll"
								/>
							</th>
							<th
								scope="col"
								class="px-5 py-4 text-left text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider"
							>
								{{ t("admin.postsList.columns.title") }}
							</th>
							<th
								scope="col"
								class="px-5 py-4 text-left text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider"
							>
								{{ t("admin.postsList.columns.language") }}
							</th>
							<th
								scope="col"
								class="px-5 py-4 text-left text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider hidden md:table-cell"
							>
								{{ t("admin.postsList.columns.category") }}
							</th>
							<th
								scope="col"
								class="px-5 py-4 text-left text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider"
							>
								{{ t("admin.postsList.columns.status") }}
							</th>
							<th
								scope="col"
								class="px-5 py-4 text-left text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider hidden sm:table-cell"
							>
								{{ t("admin.postsList.columns.views") }}
							</th>
							<th
								scope="col"
								class="px-5 py-4 text-left text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider hidden sm:table-cell"
							>
								{{ t("admin.postsList.columns.date") }}
							</th>
							<th
								scope="col"
								class="px-5 py-4 text-right text-xs font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wider"
							>
								{{ t("admin.postsList.columns.actions") }}
							</th>
						</tr>
					</thead>
					<tbody class="divide-y divide-gray-50 dark:divide-gray-800">
						<tr
							v-for="post in posts"
							:key="post.id"
							class="hover:bg-gradient-to-r hover:from-blue-50/50 hover:to-indigo-50/50 dark:hover:from-blue-900/10 dark:hover:to-indigo-900/10 transition-colors"
						>
							<td class="px-4 py-4">
								<input
									type="checkbox"
									class="rounded border-gray-300 text-blue-600 focus:ring-blue-500"
									:aria-label="t('admin.postsList.selectRow', { title: post.title })"
									:checked="selectedIds.has(post.id)"
									@change="toggleSelect(post.id)"
								/>
							</td>
							<td class="px-5 py-4">
								<NuxtLink
									:to="`/admin/posts/${post.id}`"
									class="font-medium text-gray-900 dark:text-gray-100 hover:text-blue-600 dark:hover:text-blue-400"
								>
									{{ post.title }}
								</NuxtLink>
							</td>
							<td class="px-5 py-4">
								<span
									class="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-400"
								>
									{{ languageLabel(post.language) }}
								</span>
							</td>
							<td class="px-5 py-4 hidden md:table-cell">
								<span class="text-xs text-gray-500 dark:text-gray-400">{{
									post.category || "-"
								}}</span>
							</td>
							<td class="px-5 py-4">
								<span
									:class="[
										'inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium',
										statusColor(post),
									]"
								>
									<span :class="['w-1.5 h-1.5 rounded-full mr-1.5', statusDot(post)]" />
									{{ statusLabel(post) }}
								</span>
							</td>
							<td class="px-5 py-4 text-sm text-gray-500 dark:text-gray-400 hidden sm:table-cell">
								{{ post.views || 0 }}
							</td>
							<td class="px-5 py-4 text-sm text-gray-500 dark:text-gray-400 hidden sm:table-cell">
								{{ displayDate(post) }}
							</td>
							<td class="px-5 py-4 text-right">
								<div class="flex items-center justify-end gap-1">
									<!-- These are true links (preview/edit), not buttons-in-anchors:
                       an interactive element nested inside another is invalid HTML
                       and unreachable-by-buttons in some screen readers. The icon
                       carries an explicit aria-label (title alone is not reliably
                       announced). -->
									<NuxtLink
										:to="`/preview/posts/${post.id}`"
										:title="t('admin.postsList.preview')"
										:aria-label="t('admin.postsList.preview')"
										class="inline-flex items-center justify-center h-8 w-8 text-indigo-600 hover:text-indigo-700 hover:bg-indigo-50 dark:hover:bg-indigo-900/30 rounded-lg transition-colors"
									>
										<Icon icon="lucide:eye" class="h-4 w-4" />
									</NuxtLink>
									<NuxtLink
										:to="`/admin/posts/${post.id}`"
										:title="t('admin.postsList.edit')"
										:aria-label="t('admin.postsList.edit')"
										class="inline-flex items-center justify-center h-8 w-8 text-blue-600 hover:text-blue-700 hover:bg-blue-50 dark:hover:bg-blue-900/30 rounded-lg transition-colors"
									>
										<Icon icon="lucide:pencil" class="h-4 w-4" />
									</NuxtLink>
									<!-- Duplicate: seed a sibling draft from this post
                       (same content/taxonomy, fresh slug, metadata cleared) and
                       jump straight into its editor. -->
									<button
										type="button"
										:disabled="isCloningId !== null"
										:title="t('admin.postsList.duplicate')"
										:aria-label="t('admin.postsList.duplicate')"
										class="h-8 w-8 p-0 text-emerald-600 hover:text-emerald-700 hover:bg-emerald-50 dark:hover:bg-emerald-900/30 rounded-lg transition-colors"
										@click="handleClone(post.id)"
									>
										<Icon
											:icon="isCloningId === post.id ? 'lucide:loader' : 'lucide:copy'"
											class="h-4 w-4"
											:class="isCloningId === post.id ? 'animate-spin' : ''"
										/>
									</button>
									<button
										type="button"
										:disabled="isDeleting"
										:title="t('admin.postsList.delete')"
										:aria-label="t('admin.postsList.delete')"
										class="h-8 w-8 p-0 text-red-500 hover:text-red-600 hover:bg-red-50 dark:hover:bg-red-900/30 rounded-lg transition-colors"
										@click="handleDelete(post.id)"
									>
										<Icon icon="lucide:trash-2" class="h-4 w-4" />
									</button>
								</div>
							</td>
						</tr>
					</tbody>
				</table>
			</div>
		</div>

		<div v-if="totalPages > 1" class="flex items-center justify-center gap-2 mt-6">
			<button
				type="button"
				:disabled="currentPage === 0"
				class="px-3 py-1.5 text-sm rounded-lg border border-gray-200 dark:border-gray-700 disabled:opacity-40 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="goToPage(currentPage - 1)"
			>
				{{ t("admin.postsList.pagination.prev") }}
			</button>
			<span role="status" class="text-sm text-gray-500 dark:text-gray-400">
				{{ currentPage + 1 }} / {{ totalPages }}
			</span>
			<button
				type="button"
				:disabled="currentPage >= totalPages - 1"
				class="px-3 py-1.5 text-sm rounded-lg border border-gray-200 dark:border-gray-700 disabled:opacity-40 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
				@click="goToPage(currentPage + 1)"
			>
				{{ t("admin.postsList.pagination.next") }}
			</button>
		</div>
	</div>
</template>
