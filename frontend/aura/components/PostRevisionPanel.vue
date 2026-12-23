<script setup lang="ts">
import { ref } from "vue";

import {
	getPostRevisionDiff,
	getPostRevisions,
	type PostRevisionDiff,
	type PostRevisionSummary,
	restorePostRevision,
} from "~~/api/admin/posts";
import DiffLine from "~~/components/DiffLine.vue";
import { formatDateTime } from "~~/composables/apiDate";
import { useLang } from "~~/composables/useLang";
import { useLatestRequest } from "~~/composables/useLatestRequest";

const props = defineProps<{
	postId: number | null;
	dirty: boolean;
	afterRestore: () => Promise<void> | void;
}>();

const { t, locale } = useLang();

const revisions = ref<PostRevisionSummary[]>([]);
const revisionsOpen = ref(false);
const revisionsLoading = ref(false);
const revisionsError = ref<string | null>(null);
const restoringId = ref<number | null>(null);
const revisionMessage = ref<string | null>(null);
// Green for restore success, red for a failed restore.
const revisionFailed = ref(false);
const diffOpen = ref(false);
const diffLoading = ref(false);
const diffError = ref<string | null>(null);
const diffRevisionId = ref<number | null>(null);
const revisionDiff = ref<PostRevisionDiff | null>(null);
// Guards stale compare/history responses when the admin closes or switches
// revisions (or the post) before an earlier request settles.
const diffRequest = useLatestRequest();
const revisionsRequest = useLatestRequest();

function formatApiTime(iso: string): string {
	// Revision timestamps are naive-UTC; render through the shared helper in the
	// selected site language rather than the browser default.
	return formatDateTime(iso, locale.value, { fallback: iso });
}

/** Load the saved revision history for the current (existing) post. */
async function loadRevisions() {
	const seq = revisionsRequest.start();
	const id = props.postId;
	if (id === null) {
		revisions.value = [];
		revisionsLoading.value = false;
		revisionsError.value = null;
		return;
	}
	revisionsLoading.value = true;
	revisionsError.value = null;
	try {
		const response = await getPostRevisions(id);
		if (!revisionsRequest.isCurrent(seq) || props.postId !== id) return;
		revisions.value = response;
	} catch {
		if (!revisionsRequest.isCurrent(seq) || props.postId !== id) return;
		revisionsError.value = t("admin.postEdit.revisionLoadError");
	} finally {
		if (revisionsRequest.isCurrent(seq)) revisionsLoading.value = false;
	}
}

/** Close the revision diff view and invalidate any in-flight compare. */
function closeRevisionDiff() {
	diffRequest.invalidate();
	diffOpen.value = false;
	diffLoading.value = false;
	diffError.value = null;
	diffRevisionId.value = null;
	revisionDiff.value = null;
}

/** Open/close the version-history panel (lazily loads on first open). */
async function toggleRevisions() {
	if (revisionsOpen.value) {
		revisionsOpen.value = false;
		revisionsRequest.invalidate();
		revisionsLoading.value = false;
		closeRevisionDiff();
		return;
	}
	revisionsOpen.value = true;
	revisionMessage.value = null;
	await loadRevisions();
}

/** Compare a saved revision against the live post's saved content. */
async function handleCompareRevision(revId: number) {
	const id = props.postId;
	if (id === null) return;
	const seq = diffRequest.start();
	diffOpen.value = true;
	diffRevisionId.value = revId;
	diffLoading.value = true;
	diffError.value = null;
	revisionDiff.value = null;
	try {
		const result = await getPostRevisionDiff(id, revId);
		if (!diffRequest.isCurrent(seq)) return;
		revisionDiff.value = result;
	} catch (err) {
		if (!diffRequest.isCurrent(seq)) return;
		const detail = (err as { data?: { detail?: string } } | null)?.data?.detail;
		diffError.value = typeof detail === "string" ? detail : t("admin.postEdit.revisionDiffError");
	} finally {
		if (diffRequest.isCurrent(seq)) diffLoading.value = false;
	}
}

/** Restore a saved revision as the live post, then reload the form. */
async function handleRestoreRevision(revId: number) {
	const id = props.postId;
	if (id === null || restoringId.value !== null) return;
	// Restoring immediately replaces the form with the revision's state, wiping
	// any in-progress edits — same destructive class as cancel/route-leave, so
	// ask when dirty.
	if (
		props.dirty &&
		typeof window !== "undefined" &&
		typeof window.confirm === "function" &&
		!window.confirm(t("admin.postEdit.confirmDiscard"))
	) {
		return;
	}
	restoringId.value = revId;
	revisionMessage.value = null;
	try {
		await restorePostRevision(id, revId);
		revisionMessage.value = t("admin.postEdit.revisionRestored");
		revisionFailed.value = false;
		closeRevisionDiff();
		// Re-fetch the live post so the form reflects the restored state.
		await props.afterRestore();
		// Refresh the history list (restore also snapshots the pre-restore state).
		await loadRevisions();
	} catch (err) {
		const detail = (err as { data?: { detail?: string } } | null)?.data?.detail;
		revisionMessage.value =
			typeof detail === "string" ? detail : t("admin.postEdit.revisionRestoreError");
		revisionFailed.value = true;
	} finally {
		restoringId.value = null;
	}
}
</script>

<template>
	<div
		data-testid="revision-history"
		class="border border-gray-100 dark:border-gray-800 rounded-2xl overflow-hidden"
	>
		<button
			type="button"
			data-testid="revision-toggle"
			@click="toggleRevisions"
			class="w-full flex items-center justify-between px-5 py-3 text-sm font-semibold text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
		>
			<span class="flex items-center gap-2">
				<Icon icon="lucide:history" class="w-4 h-4 text-amber-500" />
				{{ t("admin.postEdit.revisionHistory") }}
			</span>
			<Icon
				:icon="revisionsOpen ? 'lucide:chevron-up' : 'lucide:chevron-down'"
				class="w-4 h-4 text-gray-400"
			/>
		</button>
		<div
			v-if="revisionsOpen"
			class="border-t border-gray-100 dark:border-gray-800 p-4 space-y-3 bg-gray-50/50 dark:bg-gray-800/40"
		>
			<div
				v-if="revisionMessage"
				data-testid="revision-message"
				:role="revisionFailed ? 'alert' : 'status'"
				:class="
					revisionFailed
						? 'text-sm text-red-600 dark:text-red-400'
						: 'text-sm text-green-600 dark:text-green-400'
				"
			>
				{{ revisionMessage }}
			</div>
			<div v-if="revisionsError" role="alert" class="text-sm text-red-600 dark:text-red-400">
				{{ revisionsError }}
			</div>
			<div v-if="revisionsLoading" class="flex items-center gap-2 text-sm text-gray-500">
				<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
				{{ t("admin.postEdit.revisionLoading") }}
			</div>
			<ul v-else-if="revisions.length > 0" class="space-y-2">
				<li
					v-for="rev in revisions"
					:key="rev.id"
					data-testid="revision-row"
					class="flex items-center justify-between gap-3 px-3 py-2 rounded-xl bg-white dark:bg-gray-900 border border-gray-100 dark:border-gray-800"
				>
					<div class="min-w-0">
						<p class="text-sm font-medium text-gray-800 dark:text-gray-200 truncate">
							{{ rev.title }}
						</p>
						<p class="text-xs text-gray-500 dark:text-gray-400">
							{{ formatApiTime(rev.created_at) }}
						</p>
					</div>
					<div class="flex shrink-0 items-center gap-1">
						<button
							type="button"
							data-testid="revision-compare"
							:disabled="diffLoading && diffRevisionId === rev.id"
							class="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-lg font-medium text-blue-600 hover:bg-blue-50 dark:hover:bg-blue-900/20 transition-colors disabled:opacity-50"
							@click="handleCompareRevision(rev.id)"
						>
							<Icon icon="lucide:git-compare" class="w-3.5 h-3.5" />
							{{ t("admin.postEdit.revisionCompare") }}
						</button>
						<button
							type="button"
							:disabled="restoringId !== null"
							class="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-lg font-medium transition-colors disabled:opacity-50"
							:class="
								restoringId === rev.id
									? 'text-gray-400'
									: 'text-amber-600 hover:bg-amber-50 dark:hover:bg-amber-900/20'
							"
							@click="handleRestoreRevision(rev.id)"
						>
							<Icon
								:icon="restoringId === rev.id ? 'lucide:loader-2' : 'lucide:rotate-ccw'"
								class="w-3.5 h-3.5"
								:class="{ 'animate-spin': restoringId === rev.id }"
							/>
							{{ t("admin.postEdit.revisionRestore") }}
						</button>
					</div>
				</li>
			</ul>
			<p v-else class="text-sm text-gray-500 dark:text-gray-400">
				{{ t("admin.postEdit.revisionEmpty") }}
			</p>

			<div
				v-if="diffOpen"
				data-testid="revision-diff"
				class="mt-3 overflow-hidden rounded-xl border border-blue-100 bg-white dark:border-blue-900/40 dark:bg-gray-900"
			>
				<div
					class="flex items-center justify-between gap-3 border-b border-gray-100 px-4 py-3 dark:border-gray-800"
				>
					<div class="min-w-0">
						<p class="text-sm font-semibold text-gray-700 dark:text-gray-200">
							{{ t("admin.postEdit.revisionDiffTitle") }}
						</p>
						<div
							v-if="revisionDiff"
							data-testid="revision-diff-summary"
							class="mt-0.5 flex items-center gap-3 text-xs font-medium"
						>
							<span class="text-green-600 dark:text-green-400">
								{{ t("admin.postEdit.revisionDiffAdded", { n: revisionDiff.added }) }}
							</span>
							<span class="text-red-600 dark:text-red-400">
								{{ t("admin.postEdit.revisionDiffRemoved", { n: revisionDiff.removed }) }}
							</span>
						</div>
					</div>
					<button
						type="button"
						data-testid="revision-diff-close"
						class="shrink-0 inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium text-gray-500 hover:bg-gray-100 hover:text-gray-700 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-gray-200 transition-colors"
						@click="closeRevisionDiff"
					>
						<Icon icon="lucide:x" class="w-3.5 h-3.5" />
						{{ t("common.action.close") }}
					</button>
				</div>
				<div
					v-if="diffLoading"
					data-testid="revision-diff-loading"
					class="flex items-center gap-2 px-4 py-3 text-sm text-gray-500"
				>
					<Icon icon="lucide:loader-2" class="w-4 h-4 animate-spin" />
					{{ t("admin.postEdit.revisionDiffLoading") }}
				</div>
				<div
					v-else-if="diffError"
					data-testid="revision-diff-error"
					role="alert"
					class="px-4 py-3 text-sm text-red-600 dark:text-red-400"
				>
					{{ diffError }}
				</div>
				<template v-else-if="revisionDiff">
					<p
						v-if="revisionDiff.truncated"
						data-testid="revision-diff-truncated"
						class="border-b border-amber-100 bg-amber-50 px-4 py-2 text-xs text-amber-700 dark:border-amber-900/40 dark:bg-amber-900/20 dark:text-amber-300"
					>
						{{ t("admin.postEdit.revisionDiffTruncated") }}
					</p>
					<p
						v-if="revisionDiff.lines.length === 0"
						data-testid="revision-diff-empty"
						class="px-4 py-3 text-sm text-gray-500 dark:text-gray-400"
					>
						{{ t("admin.postEdit.revisionDiffEmpty") }}
					</p>
					<div v-else class="overflow-x-auto font-mono text-xs leading-5">
						<DiffLine
							v-for="(line, index) in revisionDiff.lines"
							:key="index"
							:line="line"
							data-testid="revision-diff-line"
						/>
					</div>
				</template>
			</div>
		</div>
	</div>
</template>
