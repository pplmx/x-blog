<!--
  Admin Dashboard Page
  Migrated from Next.js /app/admin/page.tsx to Nuxt 4 / Vue 3.
  Fetches posts, categories, and tags in parallel for an overview dashboard.
-->
<script setup lang="ts">
import { onMounted, ref } from "vue";
import {
	getAdminBackup,
	getAdminMediaArchive,
	previewAdminBackup,
	restoreAdminBackup,
	restoreAdminMediaArchive,
} from "~~/api/admin/backup";
import type {
	AdminBackupRestoreCounts,
	AdminBackupRestorePreview,
	AdminBackupSnapshot,
	AdminMediaArchiveRestoreCounts,
} from "~~/api/admin/backup";
import { getAdminExportCsv } from "~~/api/admin/export";
import type { AdminExportKind } from "~~/api/admin/export";
import { getCurrentAdmin } from "~~/api/admin/users";
import AdminAnalyticsFailedCard from "~~/components/AdminAnalyticsFailedCard.vue";
import AdminCommentActivityCard from "~~/components/AdminCommentActivityCard.vue";
import AdminDecayStatsCard from "~~/components/AdminDecayStatsCard.vue";
import AdminFeedbackStatsCard from "~~/components/AdminFeedbackStatsCard.vue";
import AdminFollowStatsCard from "~~/components/AdminFollowStatsCard.vue";
import AdminSearchStatsCard from "~~/components/AdminSearchStatsCard.vue";
import AdminViewsTrendCard from "~~/components/AdminViewsTrendCard.vue";
import { apiErrorMessage } from "~~/api/errors";
import { effectivePublishTs, formatPostDate } from "~~/composables/apiDate";
import { useAdminDashboardData } from "~~/composables/useAdminDashboardData";
import { useLatestRequest } from "~~/composables/useLatestRequest";
import { useAdminTitle } from "~~/composables/useSeo";
import { downloadBlob, downloadText } from "~~/utils/download";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();

useAdminTitle("admin.dashboard.seoTitle");

const {
	posts,
	categories,
	tags,
	loading,
	loadError,
	viewsTrend,
	followStats,
	searchStats,
	decayStats,
	feedbackStats,
	commentActivity,
	isAnalyticsFailed,
	retryAnalyticsCard,
	loadDashboard,
	pendingCommentsCount,
	recentPosts,
	topPostsTop,
	topViewsPct,
	recentPendingComments,
	postsInCategory,
	approveError,
	approvingIds,
	handleApprove,
	loadedAt,
	stats,
} = useAdminDashboardData();

onMounted(() => {
	void loadDashboard();
});

// Data export is a superuser-only capability — hidden for editors. The API itself enforces this (get_current_superuser); this is a
// UI affordance so an editor never sees a section that would 403. Defaults to
// visible and downgrades only on a confirmed editor role so a failed /me
// response never hides export from a superuser.
const canExport = ref(true);
onMounted(async () => {
	try {
		const data = await getCurrentAdmin().catch(() => null);
		if (data && data.role === "editor") canExport.value = false;
	} catch {
		/* keep visible default */
	}
});

const exporting = ref<"posts" | "comments" | "newsletter" | null>(null);
const exportError = ref("");

// Export options: per-kind status + shared date range, passed as query params
// to the CSV endpoints.
const exportStatus = ref<"all" | "published" | "draft" | "scheduled">("all");
const exportApproved = ref<"all" | "approved" | "pending">("all");
const exportNewsletterStatus = ref<"all" | "confirmed" | "pending">("all");
const exportDateFrom = ref("");
const exportDateTo = ref("");

async function downloadExport(kind: AdminExportKind): Promise<void> {
	exporting.value = kind;
	exportError.value = "";
	try {
		const csv = await getAdminExportCsv(kind, {
			status:
				kind === "posts" && exportStatus.value !== "all"
					? exportStatus.value
					: kind === "newsletter" && exportNewsletterStatus.value !== "all"
						? exportNewsletterStatus.value
						: undefined,
			isApproved:
				kind !== "comments" || exportApproved.value === "all"
					? undefined
					: exportApproved.value === "approved",
			dateFrom: exportDateFrom.value || undefined,
			dateTo: exportDateTo.value || undefined,
		});
		downloadText(csv, `${kind}.csv`, "text/csv;charset=utf-8");
	} catch (e) {
		// apiErrorMessage: an HTTP failure's e.message is only ofetch's technical
		// string (leaks the API URL in a wrong-language line) — backend envelope
		// when readable, else the localized fallback.
		exportError.value = apiErrorMessage(e, t("admin.dashboard.operationFailed"));
	} finally {
		exporting.value = null;
	}
}

// Full-blog backup & restore: superuser-only like the CSV
// export. Download fetches the whole blog as one JSON snapshot; restore
// uploads such a snapshot and upserts it into this instance (natural keys +
// import_key idempotency).
const backupState = ref<"idle" | "downloading" | "previewing" | "restoring">("idle");
const backupError = ref("");
const restoreSummary = ref("");
const restorePreview = ref<AdminBackupRestorePreview | null>(null);
const pendingRestoreSnapshot = ref<AdminBackupSnapshot | null>(null);
const restoreFileInput = ref<HTMLInputElement | null>(null);
const restorePreviewRequest = useLatestRequest();
const mediaArchiveState = ref<"idle" | "downloading" | "restoring">("idle");
const mediaArchiveError = ref("");
const mediaRestoreSummary = ref("");

function backupCounts(counts: AdminBackupRestoreCounts): string {
	// Compact "分类 +1 · 标签 +2 · 文章 +2 · 页面 +2 · 重定向 +1 · 设置 +1 · 评论 +2 (跳过 0)".
	const withUpdated = (base: string, created: number, updated: number) =>
		`${base} +${created}` +
		(updated > 0 ? ` ${t("admin.dashboard.backup.updated", { count: updated })}` : "");
	return [
		`${t("admin.dashboard.stats.categories")} +${counts.categories ?? 0}`,
		`${t("admin.dashboard.stats.tags")} +${counts.tags ?? 0}`,
		`${t("admin.dashboard.backup.series")} +${counts.series ?? 0}`,
		withUpdated(
			t("admin.dashboard.stats.posts"),
			counts.posts_created ?? 0,
			counts.posts_updated ?? 0,
		),
		withUpdated(
			t("admin.dashboard.backup.pages"),
			counts.pages_created ?? 0,
			counts.pages_updated ?? 0,
		),
		withUpdated(
			t("admin.dashboard.backup.redirects"),
			counts.redirects_created ?? 0,
			counts.redirects_updated ?? 0,
		),
		`${t("admin.dashboard.backup.settings")} ${counts.settings_restored ?? 0}`,
		...((counts.media_metadata_restored ?? 0) > 0
			? [`${t("admin.dashboard.backup.mediaMetadata")} ${counts.media_metadata_restored}`]
			: []),
		...((counts.block_rules_restored ?? 0) > 0
			? [`${t("admin.dashboard.backup.blockRules")} ${counts.block_rules_restored}`]
			: []),
		...((counts.templates_created ?? 0) > 0 || (counts.templates_updated ?? 0) > 0
			? [
					withUpdated(
						t("admin.dashboard.backup.templates"),
						counts.templates_created ?? 0,
						counts.templates_updated ?? 0,
					),
				]
			: []),
		t("admin.dashboard.backup.commentsCreated", { count: counts.comments_created ?? 0 }) +
			((counts.comments_skipped ?? 0) > 0
				? ` ${t("admin.dashboard.backup.skipped", { count: counts.comments_skipped ?? 0 })}`
				: ""),
		...((counts.webmentions_restored ?? 0) > 0
			? [`${t("admin.dashboard.backup.webmentions")} ${counts.webmentions_restored}`]
			: []),
		...((counts.webmention_outbox_restored ?? 0) > 0
			? [`${t("admin.dashboard.backup.webmentionOutbox")} ${counts.webmention_outbox_restored}`]
			: []),
		...((counts.manifests_restored ?? 0) > 0
			? [`${t("admin.dashboard.backup.manifests")} ${counts.manifests_restored}`]
			: []),
		...((counts.ledger_entries_restored ?? 0) > 0
			? [`${t("admin.dashboard.backup.ledgerEntries")} ${counts.ledger_entries_restored}`]
			: []),
	].join(" · ");
}

function mediaArchiveCounts(counts: AdminMediaArchiveRestoreCounts): string {
	return [
		t("admin.dashboard.backup.mediaFilesRestored", { count: counts.restored }),
		t("admin.dashboard.backup.mediaFilesSkipped", { count: counts.skipped }),
	].join(" · ");
}

async function downloadMediaArchive(): Promise<void> {
	mediaArchiveState.value = "downloading";
	mediaArchiveError.value = "";
	mediaRestoreSummary.value = "";
	try {
		const blob = await getAdminMediaArchive();
		downloadBlob(blob, `x-blog-media-${new Date().toISOString().slice(0, 10)}.zip`);
	} catch (e) {
		mediaArchiveError.value = apiErrorMessage(e, t("admin.dashboard.backup.mediaDownloadFailed"));
	} finally {
		mediaArchiveState.value = "idle";
	}
}

async function onMediaArchiveFileChange(event: Event): Promise<void> {
	const input = event.target as HTMLInputElement;
	const file = input.files?.[0];
	if (!file) return;
	mediaArchiveState.value = "restoring";
	mediaArchiveError.value = "";
	mediaRestoreSummary.value = "";
	try {
		const counts = await restoreAdminMediaArchive(file);
		mediaRestoreSummary.value = mediaArchiveCounts(counts);
		void loadDashboard();
	} catch (e) {
		mediaArchiveError.value = apiErrorMessage(e, t("admin.dashboard.backup.mediaRestoreFailed"));
	} finally {
		mediaArchiveState.value = "idle";
		input.value = "";
	}
}

async function downloadFullBackup(): Promise<void> {
	backupState.value = "downloading";
	backupError.value = "";
	restoreSummary.value = "";
	try {
		// Fetched as JSON and re-stringified, so the downloaded file is a
		// canonical snapshot regardless of the wire formatting.
		const data = await getAdminBackup();
		downloadText(
			JSON.stringify(data, null, 2),
			`x-blog-backup-${new Date().toISOString().slice(0, 10)}.json`,
			"application/json;charset=utf-8",
		);
	} catch (e) {
		// apiErrorMessage: an HTTP failure's e.message is only ofetch's technical
		// string (leaks the API URL in a wrong-language line) — backend envelope
		// when readable, else the localized fallback.
		backupError.value = apiErrorMessage(e, t("admin.dashboard.backup.downloadFailed"));
	} finally {
		backupState.value = "idle";
	}
}

async function onRestoreFileChange(event: Event): Promise<void> {
	const input = event.target as HTMLInputElement;
	const file = input.files?.[0];
	if (!file) return;
	const requestId = restorePreviewRequest.start();
	backupState.value = "previewing";
	backupError.value = "";
	restoreSummary.value = "";
	restorePreview.value = null;
	pendingRestoreSnapshot.value = null;
	try {
		let snap: unknown;
		try {
			snap = JSON.parse(await file.text());
		} catch {
			throw new Error(t("admin.dashboard.backup.parseError"));
		}
		if (!restorePreviewRequest.isCurrent(requestId)) return;
		const preview = await previewAdminBackup(snap as AdminBackupSnapshot);
		if (!restorePreviewRequest.isCurrent(requestId)) return;
		restorePreview.value = preview;
		pendingRestoreSnapshot.value = snap as AdminBackupSnapshot;
	} catch (e) {
		if (!restorePreviewRequest.isCurrent(requestId)) return;
		// apiErrorMessage surfaces the backend validation envelope inline; the
		// localized fallback covers network/parse failures.
		backupError.value = apiErrorMessage(e, t("admin.dashboard.backup.previewFailed"));
	} finally {
		if (restorePreviewRequest.isCurrent(requestId)) {
			backupState.value = "idle";
			input.value = "";
		}
	}
}

async function confirmRestore(): Promise<void> {
	const snapshot = pendingRestoreSnapshot.value;
	if (!snapshot || !restorePreview.value || backupState.value !== "idle") return;
	backupState.value = "restoring";
	backupError.value = "";
	restoreSummary.value = "";
	try {
		const counts = await restoreAdminBackup(snapshot);
		restoreSummary.value = backupCounts(counts);
		restorePreview.value = null;
		pendingRestoreSnapshot.value = null;
		void loadDashboard(); // refresh the stats cards with restored content
	} catch (e) {
		backupError.value = apiErrorMessage(e, t("admin.dashboard.backup.restoreFailed"));
	} finally {
		backupState.value = "idle";
	}
}

function cancelRestorePreview(): void {
	restorePreviewRequest.invalidate();
	if (backupState.value === "previewing") backupState.value = "idle";
	restorePreview.value = null;
	pendingRestoreSnapshot.value = null;
	backupError.value = "";
	if (restoreFileInput.value) restoreFileInput.value.value = "";
}
</script>

<template>
	<div>
		<div class="mb-8">
			<h1
				class="text-2xl font-bold bg-gradient-to-r from-gray-900 dark:from-gray-100 to-gray-600 dark:to-gray-400 bg-clip-text text-transparent"
			>
				{{ t("admin.dashboard.title") }}
			</h1>
			<p class="text-sm text-gray-600 dark:text-gray-300 mt-1">
				{{ t("admin.dashboard.subtitle") }}
			</p>
		</div>

		<!-- Data loads client-side after auth; brief loading hint -->
		<div v-if="loading" class="mb-4 text-sm text-gray-600 dark:text-gray-300">
			{{ t("admin.dashboard.loading") }}
		</div>

		<!-- Load failure (401 from an expired admin token, network, an upstream
         error): surface the problem with a retry instead of rendering zeros
         that look like an empty installation (deep-dive finding). -->
		<div
			v-if="loadError"
			class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 p-5"
			role="alert"
		>
			<div class="flex items-start gap-3">
				<Icon
					icon="lucide:alert-triangle"
					class="w-5 h-5 mt-0.5 text-red-700 dark:text-red-300 shrink-0"
				/>
				<div>
					<p class="text-sm font-medium text-red-700 dark:text-red-300">
						{{ t("admin.dashboard.loadError") }}
					</p>
					<p class="text-xs text-red-600/80 dark:text-red-400/80 mt-0.5">
						{{ t("admin.dashboard.loadErrorHint") }}
					</p>
				</div>
			</div>
			<button
				type="button"
				class="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium text-white bg-red-500 hover:bg-red-600 transition-colors"
				@click="loadDashboard()"
			>
				<Icon icon="lucide:refresh-cw" class="w-3.5 h-3.5" />
				{{ t("common.action.retry") }}
			</button>
		</div>

		<!-- Stats cards (hidden entirely on a failed load — the zeroed cards
         would otherwise masquerade as a real empty install) -->
		<template v-if="!loadError">
			<div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 mb-8">
				<div
					v-for="stat in stats"
					:key="stat.labelKey"
					class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 hover:shadow-lg hover:border-gray-200 dark:hover:border-gray-700 transition-all duration-200"
				>
					<div class="flex items-center justify-between mb-3">
						<span class="text-sm font-medium text-gray-600 dark:text-gray-300">
							{{ t(stat.labelKey) }}
						</span>
						<div :class="['p-2.5 rounded-xl', stat.bg]">
							<Icon :icon="stat.icon" :class="['h-5 w-5', stat.color]" />
						</div>
					</div>
					<div class="text-3xl font-bold text-gray-900 dark:text-gray-100">
						{{ stat.value }}
					</div>
				</div>
			</div>
		</template>

		<!-- Top posts by views + Category distribution -->
		<div class="grid gap-6 lg:grid-cols-2 mb-8">
			<div
				class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5"
			>
				<h3
					class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
				>
					<Icon icon="lucide:file-text" class="w-5 h-5 text-blue-500" />
					{{ t("admin.dashboard.topPosts.title") }}
				</h3>
				<div class="space-y-3">
					<div
						v-for="post in topPostsTop"
						:key="post.id"
						class="p-3 rounded-xl hover:bg-gray-50 dark:hover:bg-gray-800 transition-colors"
					>
						<div class="flex items-center justify-between mb-1.5 gap-3">
							<span class="font-medium text-gray-900 dark:text-gray-100 truncate">
								{{ post.title }}
							</span>
							<span
								class="text-sm text-gray-600 dark:text-gray-300 flex items-center gap-1 shrink-0"
							>
								<Icon icon="lucide:eye" class="w-4 h-4" />
								{{ post.views || 0 }}
							</span>
						</div>
						<div class="w-full bg-gray-200 dark:bg-gray-700 rounded-full h-2 overflow-hidden">
							<div
								class="h-2 rounded-full bg-gradient-to-r from-blue-500 to-indigo-500 transition-all"
								:style="{ width: topViewsPct(post.views || 0) + '%' }"
							/>
						</div>
					</div>
				</div>
			</div>

			<!-- Category distribution -->
			<div
				class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5"
			>
				<h3
					class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
				>
					<Icon icon="lucide:folder" class="w-5 h-5 text-purple-500" />
					{{ t("admin.dashboard.categories.title") }}
				</h3>
				<div class="space-y-3">
					<div v-for="cat in categories" :key="cat.id" class="flex items-center gap-3">
						<span class="text-sm text-gray-700 dark:text-gray-300 w-20 truncate">
							{{ cat.name }}
						</span>
						<div class="flex-1 bg-gray-200 dark:bg-gray-700 rounded-full h-2">
							<div
								class="bg-purple-500 h-2 rounded-full transition-all"
								:style="{ width: (postsInCategory(cat.id) / (posts.length || 1)) * 100 + '%' }"
							/>
						</div>
						<span class="text-sm text-gray-600 dark:text-gray-300 w-8 text-right">
							{{ postsInCategory(cat.id) }}
						</span>
					</div>
				</div>
			</div>
		</div>

		<!-- Follow analytics: what readers track -->
		<AdminFollowStatsCard v-if="followStats" :stats="followStats" />
		<div
			v-else-if="isAnalyticsFailed('follows')"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8 flex items-center justify-between"
		>
			<div>
				<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("admin.dashboard.follows.title") }}
				</h3>
				<p class="text-xs text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.analyticsFailed") }}
				</p>
			</div>
			<button
				type="button"
				class="px-3 py-1.5 text-xs font-medium rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
				@click="retryAnalyticsCard('follows')"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<!-- Search-term analytics: what readers look for (breaking object shape) -->
		<AdminSearchStatsCard v-if="searchStats" :stats="searchStats" />
		<div
			v-else-if="isAnalyticsFailed('searches')"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8 flex items-center justify-between"
		>
			<div>
				<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("admin.dashboard.searches.title") }}
				</h3>
				<p class="text-xs text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.analyticsFailed") }}
				</p>
			</div>
			<button
				type="button"
				class="px-3 py-1.5 text-xs font-medium rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
				@click="retryAnalyticsCard('searches')"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<!-- Reader feedback: anonymous helpfulness totals and low-rated posts -->
		<AdminFeedbackStatsCard v-if="feedbackStats" :stats="feedbackStats" />
		<AdminAnalyticsFailedCard
			v-else-if="isAnalyticsFailed('feedback')"
			title-key="admin.dashboard.feedback.title"
			@retry="retryAnalyticsCard('feedback')"
		/>

		<!-- Content decay: articles losing readership or overdue for an update -->
		<AdminDecayStatsCard v-if="decayStats" :stats="decayStats" />
		<AdminAnalyticsFailedCard
			v-else-if="isAnalyticsFailed('decay')"
			title-key="admin.dashboard.decay.title"
			retry-test-id="decay-retry"
			@retry="retryAnalyticsCard('decay')"
		/>

		<!-- Comment activity: engagement axis -->
		<AdminCommentActivityCard v-if="commentActivity" :activity="commentActivity" />
		<AdminAnalyticsFailedCard
			v-else-if="isAnalyticsFailed('comments')"
			title-key="admin.dashboard.comments.title"
			@retry="retryAnalyticsCard('comments')"
		/>

		<!-- Reading trend: last-30-days view series + top posts -->
		<AdminViewsTrendCard v-if="viewsTrend" :trend="viewsTrend" />
		<AdminAnalyticsFailedCard
			v-else-if="isAnalyticsFailed('views')"
			title-key="admin.dashboard.trend.title"
			@retry="retryAnalyticsCard('views')"
		/>

		<!-- Recent posts + Pending comments -->
		<div class="grid gap-6 lg:grid-cols-2 mb-8">
			<!-- Recent posts -->
			<div
				data-testid="recent-posts"
				class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5"
			>
				<h3
					class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
				>
					<Icon icon="lucide:clock" class="w-5 h-5 text-green-500" />
					{{ t("admin.dashboard.recentPosts.title") }}
				</h3>
				<div v-if="recentPosts.length === 0" class="text-gray-600 dark:text-gray-300 text-sm">
					{{ t("admin.dashboard.recentPosts.empty") }}
				</div>
				<div v-else class="space-y-2">
					<NuxtLink
						v-for="post in recentPosts"
						:key="post.id"
						:to="`/admin/posts/${post.id}`"
						class="flex items-center justify-between p-4 rounded-xl hover:bg-gradient-to-r hover:from-blue-50 hover:to-indigo-50 dark:hover:from-blue-900/10 dark:hover:to-indigo-900/10 transition-colors group"
					>
						<div>
							<p
								class="font-medium text-gray-900 dark:text-gray-100 group-hover:text-blue-600 dark:group-hover:text-blue-400 transition-colors"
							>
								{{ post.title }}
							</p>
							<p class="text-sm text-gray-600 dark:text-gray-300">
								{{ formatPostDate(effectivePublishTs(post), locale) }}
							</p>
						</div>
						<div class="flex items-center gap-3 text-sm text-gray-600 dark:text-gray-300">
							<span class="flex items-center gap-1">
								<Icon icon="lucide:eye" class="w-4 h-4" />
								{{ post.views || 0 }}
							</span>
							<span v-if="post.comment_count" class="flex items-center gap-1">
								<Icon icon="lucide:message-square" class="w-4 h-4" />
								{{ post.comment_count }}
							</span>
						</div>
					</NuxtLink>
				</div>
			</div>

			<!-- Pending comments -->
			<div
				class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5"
			>
				<h3
					class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
				>
					<Icon icon="lucide:message-square" class="w-5 h-5 text-red-500" />
					{{ t("admin.dashboard.pendingComments.title") }}
					<span
						v-if="pendingCommentsCount > 0"
						class="ml-auto text-sm font-normal text-gray-600 dark:text-gray-300"
					>
						{{ t("admin.dashboard.pendingComments.count", { n: pendingCommentsCount }) }}
					</span>
				</h3>
				<div
					v-if="approveError"
					class="mb-4 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
				>
					{{ approveError }}
				</div>
				<div
					v-if="recentPendingComments.length === 0"
					class="text-gray-600 dark:text-gray-300 text-sm"
				>
					{{ t("admin.dashboard.pendingComments.empty") }}
				</div>
				<div v-else class="space-y-3">
					<div
						v-for="comment in recentPendingComments"
						:key="comment.id"
						class="p-3 rounded-xl bg-red-50/50 dark:bg-red-900/10 border border-red-100 dark:border-red-900/20"
					>
						<div class="flex items-start justify-between mb-2">
							<div class="text-sm">
								<span class="font-medium text-gray-900 dark:text-gray-100">{{
									comment.nickname
								}}</span>
								<span class="text-gray-600 dark:text-gray-300 mx-1">·</span>
								<NuxtLink
									:to="`/admin/comments`"
									class="text-blue-700 hover:text-blue-800 dark:text-blue-300 dark:hover:text-blue-200"
								>
									{{ comment.post_title }}
								</NuxtLink>
							</div>
						</div>
						<p class="text-sm text-gray-600 dark:text-gray-400 mb-2 line-clamp-2">
							{{ comment.content }}
						</p>
						<div class="flex items-center gap-2">
							<button
								type="button"
								:disabled="approvingIds.has(comment.id)"
								class="px-3 py-1 text-xs font-medium text-green-700 bg-green-100 dark:bg-green-900/30 dark:text-green-400 rounded-lg hover:bg-green-200 dark:hover:bg-green-900/50 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
								@click="handleApprove(comment.id, true)"
							>
								{{
									approvingIds.has(comment.id)
										? t("admin.dashboard.approving")
										: t("admin.dashboard.approve")
								}}
							</button>
							<button
								type="button"
								:disabled="approvingIds.has(comment.id)"
								class="px-3 py-1 text-xs font-medium text-red-700 bg-red-100 dark:bg-red-900/30 dark:text-red-400 rounded-lg hover:bg-red-200 dark:hover:bg-red-900/50 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
								@click="handleApprove(comment.id, false)"
							>
								{{ t("admin.dashboard.reject") }}
							</button>
						</div>
					</div>
				</div>
			</div>
		</div>

		<!-- Data export (superuser-only, hidden for editors) -->
		<div
			v-if="canExport"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
		>
			<h3
				class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
			>
				<Icon icon="lucide:download" class="w-5 h-5 text-indigo-500" />
				{{ t("admin.dashboard.export.title") }}
			</h3>
			<p class="text-sm text-gray-600 dark:text-gray-300 mb-4">
				{{ t("admin.dashboard.export.subtitle") }}
			</p>
			<div
				v-if="exportError"
				class="mb-4 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
			>
				{{ exportError }}
			</div>

			<!-- Export filters -->
			<div class="flex flex-wrap items-end gap-3 mb-4">
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.export.postStatus") }}
					<select
						v-model="exportStatus"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
					>
						<option value="all">{{ t("admin.dashboard.export.allStatuses") }}</option>
						<option value="published">{{ t("admin.dashboard.export.published") }}</option>
						<option value="draft">{{ t("admin.dashboard.export.draft") }}</option>
						<option value="scheduled">{{ t("admin.dashboard.export.scheduled") }}</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.export.commentStatus") }}
					<select
						v-model="exportApproved"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
					>
						<option value="all">{{ t("admin.dashboard.export.allStatuses") }}</option>
						<option value="approved">{{ t("admin.dashboard.export.approved") }}</option>
						<option value="pending">{{ t("admin.dashboard.export.pending") }}</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.export.newsletterStatus") }}
					<select
						v-model="exportNewsletterStatus"
						data-testid="export-newsletter-status"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
					>
						<option value="all">{{ t("admin.dashboard.export.allStatuses") }}</option>
						<option value="confirmed">
							{{ t("admin.dashboard.export.newsletterConfirmed") }}
						</option>
						<option value="pending">
							{{ t("admin.dashboard.export.newsletterPending") }}
						</option>
					</select>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.export.fromDate") }}
					<input
						v-model="exportDateFrom"
						type="date"
						:max="exportDateTo || undefined"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
					/>
				</label>
				<label class="flex flex-col gap-1 text-xs font-medium text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.export.toDate") }}
					<input
						v-model="exportDateTo"
						type="date"
						:min="exportDateFrom || undefined"
						class="px-3 py-2 text-sm border border-gray-200 dark:border-gray-700 dark:bg-gray-900 dark:text-gray-100 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
					/>
				</label>
			</div>

			<div class="flex flex-wrap gap-3">
				<button
					type="button"
					:disabled="exporting !== null"
					class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-indigo-500 to-blue-500 hover:from-indigo-600 hover:to-blue-600 disabled:opacity-60 transition-all"
					@click="downloadExport('posts')"
				>
					<Icon icon="lucide:file-text" class="w-4 h-4" />
					{{
						exporting === "posts"
							? t("admin.dashboard.export.exporting")
							: t("admin.dashboard.export.posts")
					}}
				</button>
				<button
					type="button"
					:disabled="exporting !== null"
					class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-teal-500 to-emerald-500 hover:from-teal-600 hover:to-emerald-600 disabled:opacity-60 transition-all"
					@click="downloadExport('comments')"
				>
					<Icon icon="lucide:message-square" class="w-4 h-4" />
					{{
						exporting === "comments"
							? t("admin.dashboard.export.exporting")
							: t("admin.dashboard.export.comments")
					}}
				</button>
				<button
					type="button"
					:disabled="exporting !== null"
					class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-amber-500 to-orange-500 hover:from-amber-600 hover:to-orange-600 disabled:opacity-60 transition-all"
					@click="downloadExport('newsletter')"
				>
					<Icon icon="lucide:mail" class="w-4 h-4" />
					{{
						exporting === "newsletter"
							? t("admin.dashboard.export.exporting")
							: t("admin.dashboard.export.newsletter")
					}}
				</button>
			</div>
		</div>

		<!-- Full-blog backup & restore -->
		<div
			v-if="canExport"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
		>
			<h3
				class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
			>
				<Icon icon="lucide:archive" class="w-5 h-5 text-amber-500" />
				{{ t("admin.dashboard.backup.title") }}
			</h3>
			<p class="text-sm text-gray-600 dark:text-gray-300 mb-4">
				{{ t("admin.dashboard.backup.subtitle") }}
			</p>
			<div
				v-if="backupError"
				class="mb-4 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
			>
				{{ backupError }}
			</div>
			<div
				v-if="restoreSummary"
				class="mb-4 px-4 py-3 rounded-xl border border-green-200 dark:border-green-800 bg-green-50 dark:bg-green-900/20 text-sm text-green-700 dark:text-green-400"
			>
				{{ t("admin.dashboard.backup.restored", { summary: restoreSummary }) }}
			</div>
			<div
				v-if="backupState === 'previewing'"
				class="mb-4 px-4 py-3 rounded-xl border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-900/40 text-sm text-gray-600 dark:text-gray-300"
			>
				{{ t("admin.dashboard.backup.previewing") }}
			</div>
			<div
				v-if="restorePreview"
				class="mb-4 px-4 py-3 rounded-xl border border-sky-200 dark:border-sky-800 bg-sky-50 dark:bg-sky-900/20 text-sm text-sky-800 dark:text-sky-300"
			>
				<p class="font-medium mb-1">
					{{ t("admin.dashboard.backup.previewTitle") }}
				</p>
				<p>
					{{
						t("admin.dashboard.backup.previewSummary", {
							summary: backupCounts(restorePreview),
						})
					}}
				</p>
				<ul v-if="restorePreview.warnings.length" class="mt-2 list-disc pl-5 space-y-1">
					<li v-for="(warning, index) in restorePreview.warnings" :key="index">
						{{ warning }}
					</li>
				</ul>
			</div>
			<div class="flex flex-wrap gap-3">
				<button
					type="button"
					:disabled="backupState !== 'idle'"
					class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-amber-500 to-orange-500 hover:from-amber-600 hover:to-orange-600 disabled:opacity-60 transition-all"
					@click="downloadFullBackup"
				>
					<Icon icon="lucide:download" class="w-4 h-4" />
					{{
						backupState === "downloading"
							? t("admin.dashboard.backup.downloading")
							: t("admin.dashboard.backup.download")
					}}
				</button>
				<label
					class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-slate-500 to-slate-700 hover:from-slate-600 hover:to-slate-800 disabled:opacity-60 transition-all cursor-pointer"
					:class="{ 'opacity-60 pointer-events-none': backupState !== 'idle' }"
				>
					<Icon icon="lucide:upload" class="w-4 h-4" />
					{{
						backupState === "restoring"
							? t("admin.dashboard.backup.restoring")
							: t("admin.dashboard.backup.restore")
					}}
					<input
						ref="restoreFileInput"
						type="file"
						accept="application/json,.json"
						class="hidden"
						:disabled="backupState !== 'idle'"
						@change="onRestoreFileChange"
					/>
				</label>
				<button
					type="button"
					:disabled="!restorePreview || backupState !== 'idle'"
					class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-emerald-500 to-green-600 hover:from-emerald-600 hover:to-green-700 disabled:opacity-60 transition-all"
					@click="confirmRestore"
				>
					<Icon icon="lucide:check" class="w-4 h-4" />
					{{
						backupState === "restoring"
							? t("admin.dashboard.backup.restoring")
							: t("admin.dashboard.backup.confirmRestore")
					}}
				</button>
				<button
					type="button"
					:disabled="
						backupState === 'restoring' || (!restorePreview && backupState !== 'previewing')
					"
					class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-gray-700 dark:text-gray-200 bg-gray-100 dark:bg-gray-800 hover:bg-gray-200 dark:hover:bg-gray-700 disabled:opacity-60 transition-all"
					@click="cancelRestorePreview"
				>
					{{
						backupState === "restoring"
							? t("admin.dashboard.backup.cancelRestore")
							: t("admin.dashboard.backup.cancel")
					}}
				</button>
			</div>

			<div class="mt-5 pt-5 border-t border-gray-100 dark:border-gray-800">
				<p class="text-sm text-gray-600 dark:text-gray-300 mb-3">
					{{ t("admin.dashboard.backup.mediaSubtitle") }}
				</p>
				<div
					v-if="mediaArchiveError"
					class="mb-4 px-4 py-3 rounded-xl border border-red-200 dark:border-red-800 bg-red-50 dark:bg-red-900/20 text-sm text-red-600 dark:text-red-400"
				>
					{{ mediaArchiveError }}
				</div>
				<div
					v-if="mediaRestoreSummary"
					class="mb-4 px-4 py-3 rounded-xl border border-green-200 dark:border-green-800 bg-green-50 dark:bg-green-900/20 text-sm text-green-700 dark:text-green-400"
				>
					{{ t("admin.dashboard.backup.mediaRestored", { summary: mediaRestoreSummary }) }}
				</div>
				<div class="flex flex-wrap gap-3">
					<button
						type="button"
						:disabled="mediaArchiveState !== 'idle'"
						class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-sky-500 to-blue-500 hover:from-sky-600 hover:to-blue-600 disabled:opacity-60 transition-all"
						@click="downloadMediaArchive"
					>
						<Icon icon="lucide:images" class="w-4 h-4" />
						{{
							mediaArchiveState === "downloading"
								? t("admin.dashboard.backup.mediaDownloading")
								: t("admin.dashboard.backup.mediaDownload")
						}}
					</button>
					<label
						class="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-cyan-500 to-sky-600 hover:from-cyan-600 hover:to-sky-700 disabled:opacity-60 transition-all cursor-pointer"
						:class="{ 'opacity-60 pointer-events-none': mediaArchiveState !== 'idle' }"
					>
						<Icon icon="lucide:upload" class="w-4 h-4" />
						{{
							mediaArchiveState === "restoring"
								? t("admin.dashboard.backup.mediaRestoring")
								: t("admin.dashboard.backup.mediaRestore")
						}}
						<input
							type="file"
							accept=".zip,application/zip"
							class="hidden"
							:disabled="mediaArchiveState !== 'idle'"
							@change="onMediaArchiveFileChange"
						/>
					</label>
				</div>
			</div>
		</div>

		<!-- Data freshness -->
		<div class="text-xs text-gray-600 dark:text-gray-300 text-right">
			{{ t("admin.dashboard.updatedAt", { time: loadedAt }) }}
		</div>
	</div>
</template>
