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
import type { AdminComment } from "~~/api/admin/comments";
import { approveAdminComment, getAdminComments } from "~~/api/admin/comments";
import { getAdminExportCsv } from "~~/api/admin/export";
import type { AdminExportKind } from "~~/api/admin/export";
import type { AdminPost } from "~~/api/admin/posts";
import { getAdminPosts } from "~~/api/admin/posts";
import {
	getAdminCommentActivity,
	getAdminDecayStats,
	getAdminFeedbackStats,
	getAdminFollowStats,
	getAdminSearchStats,
	getAdminViewsTrend,
} from "~~/api/admin/stats";
import type {
	AdminCommentActivity,
	AdminDecayStats,
	AdminFeedbackStats,
	AdminFollowStats,
	AdminSearchStats,
	AdminViewsTrend,
} from "~~/api/admin/stats";
import { getAdminCategories, getAdminTags } from "~~/api/admin/taxonomy";
import { getCurrentAdmin } from "~~/api/admin/users";
import type { Category, Tag } from "~~/api/contracts/shared";
import { apiErrorMessage } from "~~/api/errors";
import type { BlogStats } from "~~/api/public/stats";
import { getBlogStats } from "~~/api/public/stats";
import {
	effectivePublishTs,
	formatDateTime,
	formatPostDate,
	parseApiDate,
} from "~~/composables/apiDate";

definePageMeta({ layout: "admin" });

const { t, locale } = useLang();

useHead({ title: computed(() => t("admin.dashboard.seoTitle")) });

// Client-side data load. The admin layout hides this page's slot on the server
// (auth is localStorage-only), so the page mounts client-side after hydration;
// Nuxt's top-level `await useFetch` does not populate data in that client-only
// mount (the in-flight request is aborted during the hydration recount). Load
// imperatively after mount to fix the hard-reload empty dashboard,
// while keeping SSR gating so admin payload never reaches SSR HTML.
const posts = ref<AdminPost[]>([]);
const categories = ref<Category[] | null>(null);
const tags = ref<Tag[] | null>(null);
const allComments = ref<AdminComment[]>([]);
const blogStats = ref<BlogStats | null>(null);
const loading = ref(true);
// A failed load (expired admin token → 401, transient network, a post page
// error) must be surfaced as an explicit error branch with a retry, not
// silently render all-zero stat cards that look like an empty installation.
const loadError = ref(false);

// Reading-trend analytics: per-day view totals + top posts by
// in-period views. Null when the endpoint failed — the card then hides.
const viewsTrend = ref<AdminViewsTrend | null>(null);
// Follow analytics: per-series/category reader follow
// counts + totals (tracking-based, notify-independent). Null on failure.
const followStats = ref<AdminFollowStats | null>(null);
const followMax = computed(() =>
	Math.max(
		1,
		...(followStats.value?.top_series.map((s) => s.count) ?? []),
		...(followStats.value?.top_categories.map((c) => c.count) ?? []),
	),
);
function followPct(count: number): number {
	return Math.round((count / followMax.value) * 100);
}
// Search analytics: top terms plus zero-result content gaps.
const searchStats = ref<AdminSearchStats | null>(null);
const topSearches = computed(() => searchStats.value?.top_terms ?? []);
const zeroResultSearches = computed(() => searchStats.value?.zero_result_terms ?? []);
const searchMax = computed(() => Math.max(1, ...topSearches.value.map((s) => s.count)));
function searchPct(count: number): number {
	return Math.round((count / searchMax.value) * 100);
}
// Content decay: declining readership + stale published posts.
const decayStats = ref<AdminDecayStats | null>(null);
// Helpfulness feedback: aggregate totals and posts needing attention.
const feedbackStats = ref<AdminFeedbackStats | null>(null);
const feedbackHelpfulRate = computed(() => {
	const total = feedbackStats.value?.total_votes ?? 0;
	return total > 0 ? Math.round(((feedbackStats.value?.helpful_count ?? 0) / total) * 100) : 0;
});
// Comment activity analytics: engagement axis.
// pending_count is the authoritative moderation-queue depth: it
// moved from the public /api/stats (a moderation-state oracle any visitor
// could poll) onto this admin-scoped endpoint, so the dashboard's pending
// stat reads it here instead of blogStats.pending_comments.
const commentActivity = ref<AdminCommentActivity | null>(null);
const commentMax = computed(() =>
	Math.max(1, ...(commentActivity.value?.series.map((d) => d.count) ?? [])),
);
function commentPct(count: number): number {
	return Math.round((count / commentMax.value) * 100);
}

// Per-analytics failure state: a failing axis used to hide its
// card with no message and no recovery except a full reload — the global
// loadError/retry only fires when the WHOLE dashboard load fails, so a single
// endpoint 500 silently orphaned that card. Each axis now records its own
// failure and the card renders an inline "failed — retry" affordance that
// re-runs just that fetch.
type AnalyticsKey = "views" | "follows" | "searches" | "feedback" | "decay" | "comments";
const analyticsFailed = ref<Set<AnalyticsKey>>(new Set());
function setAnalyticsFailed(key: AnalyticsKey, failed: boolean): void {
	const next = new Set(analyticsFailed.value);
	if (failed) next.add(key);
	else next.delete(key);
	analyticsFailed.value = next;
}
function isAnalyticsFailed(key: AnalyticsKey): boolean {
	return analyticsFailed.value.has(key);
}

async function loadViewsTrend(): Promise<void> {
	try {
		viewsTrend.value = await getAdminViewsTrend(30);
		setAnalyticsFailed("views", false);
	} catch {
		viewsTrend.value = null;
		setAnalyticsFailed("views", true);
	}
}
async function loadFollowStats(): Promise<void> {
	try {
		followStats.value = await getAdminFollowStats();
		setAnalyticsFailed("follows", false);
	} catch {
		followStats.value = null;
		setAnalyticsFailed("follows", true);
	}
}
async function loadSearchStats(): Promise<void> {
	try {
		searchStats.value = await getAdminSearchStats();
		setAnalyticsFailed("searches", false);
	} catch {
		searchStats.value = null;
		setAnalyticsFailed("searches", true);
	}
}
async function loadFeedbackStats(): Promise<void> {
	try {
		feedbackStats.value = await getAdminFeedbackStats();
		setAnalyticsFailed("feedback", false);
	} catch {
		feedbackStats.value = null;
		setAnalyticsFailed("feedback", true);
	}
}
async function loadDecayStats(): Promise<void> {
	try {
		decayStats.value = await getAdminDecayStats();
		setAnalyticsFailed("decay", false);
	} catch {
		decayStats.value = null;
		setAnalyticsFailed("decay", true);
	}
}
async function loadCommentActivity(): Promise<void> {
	try {
		commentActivity.value = await getAdminCommentActivity();
		setAnalyticsFailed("comments", false);
	} catch {
		commentActivity.value = null;
		setAnalyticsFailed("comments", true);
	}
}
const analyticsLoaders: Record<AnalyticsKey, () => Promise<void>> = {
	views: loadViewsTrend,
	follows: loadFollowStats,
	searches: loadSearchStats,
	feedback: loadFeedbackStats,
	decay: loadDecayStats,
	comments: loadCommentActivity,
};
function retryAnalyticsCard(key: AnalyticsKey): void {
	void analyticsLoaders[key]();
}
function commentDayShort(iso: string): string {
	const [, m, d] = iso.split("-");
	return `${Number(m)}/${Number(d)}`;
}
const trendMax = computed(() =>
	Math.max(1, ...(viewsTrend.value?.series.map((s) => s.views) ?? [])),
);
function trendPct(views: number): number {
	return Math.round((views / trendMax.value) * 100);
}
function trendDayShort(iso: string): string {
	// "2026-08-22" → "8/22" (locale-agnostic compact axis label).
	const [, m, d] = iso.split("-");
	return `${Number(m)}/${Number(d)}`;
}

async function loadDashboard(): Promise<void> {
	loadError.value = false;
	try {
		// Paginate the admin posts endpoint (skip/limit, all statuses) to load
		// every post for dashboard rankings.
		const batchSize = 100;
		const postsPage: AdminPost[] = [];
		let skip = 0;
		for (;;) {
			const res = await getAdminPosts({ skip, limit: batchSize });
			postsPage.push(...res.items);
			// Stop when we've read the whole set: either the server's total is
			// reached (exact-multiple batches) or a page came back short (last
			// partial page / rows deleted mid-walk). Both avoid a pointless
			// extra request and keep the walk correct when rows change during
			// it.
			if (postsPage.length >= res.pagination.total || res.items.length < batchSize) break;
			skip += batchSize;
		}
		const [catData, tagData, commentsData, statsData] = await Promise.all([
			getAdminCategories(),
			getAdminTags(),
			// The pending quick-card derives from these items, so request the
			// moderation queue itself (is_approved=false) instead of the newest
			// 100 comments and slicing — on a blog with >100 approved comments,
			// a pending item parked behind them was invisible on the dashboard
			// while the count badge said pending ≥1 (deep-dive finding). limit 5
			// matches the newest-5 the card renders.
			getAdminComments({ isApproved: false }, 1, 5),
			getBlogStats(),
			// Analytics axes: best-effort loads that fill
			// their own refs and record per-axis failure — a single 500 hides
			// that card WITH an inline retry instead of silently vanishing or
			// blocking the whole dashboard.
			loadViewsTrend(),
			loadFollowStats(),
			loadSearchStats(),
			loadFeedbackStats(),
			loadDecayStats(),
			loadCommentActivity(),
		]);
		posts.value = postsPage;
		categories.value = catData;
		tags.value = tagData;
		allComments.value = commentsData.items;
		blogStats.value = statsData;
	} catch (cause) {
		// An expired/revoked admin session makes every admin call 401 — that is
		// not a transient failure: the shared transport has already dropped the
		// stale token and hard-redirected to /admin/login, so skip the load-error
		// branch that would flash a misleading outage dashboard behind the redirect.
		const status =
			(cause as { statusCode?: number } | undefined)?.statusCode ??
			(cause as { response?: { status?: number } } | undefined)?.response?.status;
		if (status === 401) return;
		// Keep every list empty and flag the failure — the error branch below
		// explains what happened and offers a retry instead of presenting zeros
		// as a real (empty) install (deep-dive finding).
		posts.value = [];
		categories.value = null;
		tags.value = null;
		allComments.value = [];
		blogStats.value = null;
		loadError.value = true;
	} finally {
		loading.value = false;
		// Stamp the data-freshness time when the load actually completes (deep-dive
		// finding): the previous const captured setup-time once, so a
		// post-action reload showed a stale "Updated at" despite fresh numbers.
		loadedAt.value = formatDateTime(new Date(), locale.value);
	}
}
onMounted(() => {
	loadDashboard();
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
		const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
		const urlObj = URL.createObjectURL(blob);
		const a = document.createElement("a");
		a.href = urlObj;
		a.download = `${kind}.csv`;
		document.body.appendChild(a);
		a.click();
		a.remove();
		URL.revokeObjectURL(urlObj);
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
let restorePreviewRequest = 0;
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
		const urlObj = URL.createObjectURL(blob);
		const a = document.createElement("a");
		a.href = urlObj;
		a.download = `x-blog-media-${new Date().toISOString().slice(0, 10)}.zip`;
		document.body.appendChild(a);
		a.click();
		a.remove();
		URL.revokeObjectURL(urlObj);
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
		const blob = new Blob([JSON.stringify(data, null, 2)], {
			type: "application/json;charset=utf-8",
		});
		const urlObj = URL.createObjectURL(blob);
		const a = document.createElement("a");
		a.href = urlObj;
		a.download = `x-blog-backup-${new Date().toISOString().slice(0, 10)}.json`;
		document.body.appendChild(a);
		a.click();
		a.remove();
		URL.revokeObjectURL(urlObj);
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
	const requestId = ++restorePreviewRequest;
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
		if (requestId !== restorePreviewRequest) return;
		const preview = await previewAdminBackup(snap as AdminBackupSnapshot);
		if (requestId !== restorePreviewRequest) return;
		restorePreview.value = preview;
		pendingRestoreSnapshot.value = snap as AdminBackupSnapshot;
	} catch (e) {
		if (requestId !== restorePreviewRequest) return;
		// apiErrorMessage surfaces the backend validation envelope inline; the
		// localized fallback covers network/parse failures.
		backupError.value = apiErrorMessage(e, t("admin.dashboard.backup.previewFailed"));
	} finally {
		if (requestId === restorePreviewRequest) {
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
	restorePreviewRequest += 1;
	if (backupState.value === "previewing") backupState.value = "idle";
	restorePreview.value = null;
	pendingRestoreSnapshot.value = null;
	backupError.value = "";
	if (restoreFileInput.value) restoreFileInput.value.value = "";
}

const publishedCount = computed(
	() => blogStats.value?.published_posts ?? posts.value.filter((p) => p.published).length,
);
// Draft = total minus published minus scheduled. The backend only excludes
// future-publish_at posts from published_posts, so subtracting it alone would
// fold scheduled posts into the draft bucket (they're a distinct third status).
const draftCount = computed(
	() =>
		(blogStats.value?.total_posts ?? posts.value.length) -
		publishedCount.value -
		(blogStats.value?.scheduled_posts ?? 0),
);
const totalViews = computed(
	() => blogStats.value?.total_views ?? posts.value.reduce((sum, p) => sum + (p.views || 0), 0),
);
const pendingComments = computed(() => allComments.value.filter((c) => !c.is_approved));
// Authoritative pending count comes from admin comment-activity stats;
// page-1 comment rows are only a loading fallback.
const pendingCommentsCount = computed(
	() => commentActivity.value?.pending_count ?? pendingComments.value.length,
);

// Recent 5 published posts sorted by effective publish time (publish_at ??
// created_at, newest first) — a scheduled post reaches this card when it
// actually goes live, not when it was drafted (matches the public feed,
//). A future-scheduled post (publish_at still ahead) is NOT live
// and is excluded, exactly as the public feed hides it (the previously
// published-only filter surfaced a not-yet-live post as "newest published").
// The sort uses the same line the card's date will show.
const recentPosts = computed(() =>
	posts.value
		.filter(
			(p) =>
				p.published &&
				(!p.publish_at || (parseApiDate(p.publish_at)?.getTime() ?? 0) <= Date.now()),
		)
		.sort(
			(a, b) =>
				(parseApiDate(effectivePublishTs(b))?.getTime() ?? 0) -
				(parseApiDate(effectivePublishTs(a))?.getTime() ?? 0),
		)
		.slice(0, 5),
);

// Top 5 posts by view count
const topPosts = computed(() => [...posts.value].sort((a, b) => (b.views || 0) - (a.views || 0)));
const topPostsTop = computed(() => topPosts.value.slice(0, 5));
// Max views among the shown top posts — the bar scale (guard divide-by-zero).
const maxTopViews = computed(() => Math.max(1, ...topPostsTop.value.map((p) => p.views || 0)));
function topViewsPct(views: number): number {
	return Math.round((views / maxTopViews.value) * 100);
}

// Top 5 pending comments (newest first)
const recentPendingComments = computed(() => pendingComments.value.slice(0, 5));

// Helper: count published posts per category (matches Next.js CategoryPieChart)
function postsInCategory(catId: number): number {
	return posts.value.filter((p) => p.category_id === catId && p.published).length;
}

const approveError = ref<string | null>(null);
// Per-comment in-flight set so an approve/reject click disables THAT row's
// buttons while the request runs (prevents double-submit) without freezing the
// whole dashboard (deep-dive finding).
const approvingIds = ref<Set<number>>(new Set());

async function handleApprove(commentId: number, approved: boolean) {
	if (approvingIds.value.has(commentId)) return;
	const comment = allComments.value.find((c) => c.id === commentId);
	const previous = comment?.is_approved;
	approvingIds.value = new Set(approvingIds.value).add(commentId);
	approveError.value = null;
	try {
		await approveAdminComment(commentId, approved);
		if (comment) comment.is_approved = approved;
		// Keep the stat card's pending count in sync with the toggle: the
		// authoritative count was loaded once from the comment-activity stats,
		// so approving/rejecting must adjust it in place (approve removes a
		// pending comment, reject re-adds one) or the big stat card and the
		// quick card contradict each other until a full reload (deep-dive).
		if (commentActivity.value) {
			commentActivity.value.pending_count = Math.max(
				0,
				commentActivity.value.pending_count + (approved ? -1 : 1),
			);
		}
		// The quick card only ever fetched the newest-5 pending slice at load;
		// once every row in that slice is decided but pending comments remain
		// server-side, refetch to surface the next rows — otherwise the card
		// shows "empty" while the server still holds moderation backlog.
		if (
			approved &&
			comment &&
			recentPendingComments.value.length === 0 &&
			commentActivity.value?.pending_count
		) {
			await loadPendingComments();
		}
	} catch (e) {
		// Roll the row back to its prior state so a failed toggle doesn't leave
		// the UI claiming a moderation change the server rejected.
		if (comment && typeof previous === "boolean") comment.is_approved = previous;
		// apiErrorMessage: an HTTP failure's e.message is only ofetch's technical
		// string (leaks the API URL in a wrong-language line) — backend envelope
		// when readable, else the localized fallback.
		approveError.value = apiErrorMessage(e, t("admin.dashboard.operationFailed"));
	} finally {
		const next = new Set(approvingIds.value);
		next.delete(commentId);
		approvingIds.value = next;
	}
}

/** Refresh the pending-comments quick-card slice (newest-5, same as the load). */
async function loadPendingComments() {
	try {
		const res = await getAdminComments({ isApproved: false }, 1, 5);
		allComments.value = res.items;
	} catch {
		// Best-effort: a failed refetch leaves the already-decided slice in place;
		// a full reload will eventually reconcile the card.
	}
}

const loadedAt = ref(formatDateTime(new Date(), locale.value));

const stats = computed(() => [
	{
		labelKey: "admin.dashboard.stats.posts",
		value: blogStats.value?.total_posts ?? posts.value.length,
		icon: "lucide:file-text",
		color: "text-blue-600",
		bg: "bg-blue-50",
	},
	{
		labelKey: "admin.dashboard.stats.published",
		value: publishedCount.value,
		icon: "lucide:check-circle",
		color: "text-green-600",
		bg: "bg-green-50",
	},
	{
		labelKey: "admin.dashboard.stats.draft",
		value: draftCount.value,
		icon: "lucide:clock",
		color: "text-yellow-600",
		bg: "bg-yellow-50",
	},
	{
		labelKey: "admin.dashboard.stats.categories",
		value: categories.value?.length || 0,
		icon: "lucide:folder",
		color: "text-purple-600",
		bg: "bg-purple-50",
	},
	{
		labelKey: "admin.dashboard.stats.tags",
		value: tags.value?.length || 0,
		icon: "lucide:tag",
		color: "text-pink-600",
		bg: "bg-pink-50",
	},
	{
		labelKey: "admin.dashboard.stats.pendingComments",
		value: pendingCommentsCount.value,
		icon: "lucide:message-square",
		color: "text-red-600",
		bg: "bg-red-50",
	},
	{
		labelKey: "admin.dashboard.stats.views",
		value: totalViews.value,
		icon: "lucide:eye",
		color: "text-orange-600",
		bg: "bg-orange-50",
	},
]);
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
		<div
			v-if="followStats"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
		>
			<h3
				class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1 flex items-center gap-2"
			>
				<Icon icon="lucide:heart" class="w-5 h-5 text-rose-500" />
				{{ t("admin.dashboard.follows.title") }}
			</h3>
			<p class="text-xs text-gray-600 dark:text-gray-300 mb-4">
				{{ t("admin.dashboard.follows.note") }}
			</p>

			<div class="grid gap-4 sm:grid-cols-2 mb-4">
				<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
					<div class="text-2xl font-bold text-gray-900 dark:text-gray-100">
						{{ followStats.total_series_follows }}
					</div>
					<div class="text-xs text-gray-600 dark:text-gray-300 mt-1">
						{{ t("admin.dashboard.follows.totalSeries") }}
					</div>
				</div>
				<div class="rounded-xl border border-gray-100 dark:border-gray-800 p-4">
					<div class="text-2xl font-bold text-gray-900 dark:text-gray-100">
						{{ followStats.total_category_follows }}
					</div>
					<div class="text-xs text-gray-600 dark:text-gray-300 mt-1">
						{{ t("admin.dashboard.follows.totalCategories") }}
					</div>
				</div>
			</div>

			<div class="grid gap-6 lg:grid-cols-2">
				<div>
					<h4 class="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3">
						{{ t("admin.dashboard.follows.topSeries") }}
					</h4>
					<div v-if="followStats.top_series.length" class="space-y-3">
						<div v-for="s in followStats.top_series" :key="s.id" class="flex items-center gap-3">
							<span class="text-sm text-gray-800 dark:text-gray-200 w-32 truncate" :title="s.title">
								{{ s.title }}
							</span>
							<div class="flex-1 bg-gray-200 dark:bg-gray-700 rounded-full h-2 overflow-hidden">
								<div
									class="bg-rose-500 h-2 rounded-full transition-all"
									:style="{ width: followPct(s.count) + '%' }"
								/>
							</div>
							<span class="text-sm text-gray-600 dark:text-gray-300 w-8 text-right">{{
								s.count
							}}</span>
						</div>
					</div>
					<p v-else class="text-sm text-gray-600 dark:text-gray-300">
						{{ t("admin.dashboard.follows.emptySeries") }}
					</p>
				</div>
				<div>
					<h4 class="text-sm font-semibold text-gray-700 dark:text-gray-300 mb-3">
						{{ t("admin.dashboard.follows.topCategories") }}
					</h4>
					<div v-if="followStats.top_categories.length" class="space-y-3">
						<div
							v-for="c in followStats.top_categories"
							:key="c.id"
							class="flex items-center gap-3"
						>
							<span class="text-sm text-gray-800 dark:text-gray-200 w-32 truncate">{{
								c.name
							}}</span>
							<div class="flex-1 bg-gray-200 dark:bg-gray-700 rounded-full h-2 overflow-hidden">
								<div
									class="bg-rose-500 h-2 rounded-full transition-all"
									:style="{ width: followPct(c.count) + '%' }"
								/>
							</div>
							<span class="text-sm text-gray-600 dark:text-gray-300 w-8 text-right">{{
								c.count
							}}</span>
						</div>
					</div>
					<p v-else class="text-sm text-gray-600 dark:text-gray-300">
						{{ t("admin.dashboard.follows.emptyCategories") }}
					</p>
				</div>
			</div>
		</div>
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
		<div
			v-if="searchStats"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
		>
			<h3
				class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1 flex items-center gap-2"
			>
				<Icon icon="lucide:search" class="w-5 h-5 text-sky-500" />
				{{ t("admin.dashboard.searches.title") }}
			</h3>
			<p class="text-xs text-gray-600 dark:text-gray-300 mb-4">
				{{ t("admin.dashboard.searches.note") }}
			</p>

			<div v-if="topSearches.length" class="space-y-3">
				<div v-for="s in topSearches" :key="s.query" class="flex items-center gap-3">
					<span class="text-sm text-gray-800 dark:text-gray-200 w-48 truncate" :title="s.query">
						{{ s.query }}
					</span>
					<div class="flex-1 bg-gray-200 dark:bg-gray-700 rounded-full h-2 overflow-hidden">
						<div
							class="bg-sky-500 h-2 rounded-full transition-all"
							:style="{ width: searchPct(s.count) + '%' }"
						/>
					</div>
					<span class="text-sm text-gray-600 dark:text-gray-300 w-8 text-right">{{ s.count }}</span>
				</div>
			</div>
			<p v-else class="text-sm text-gray-600 dark:text-gray-300">
				{{ t("admin.dashboard.searches.empty") }}
			</p>

			<div class="mt-5 pt-4 border-t border-gray-100 dark:border-gray-800">
				<h4 class="text-sm font-semibold text-gray-800 dark:text-gray-200 mb-1">
					{{ t("admin.dashboard.searches.zeroTitle") }}
				</h4>
				<p class="text-xs text-gray-600 dark:text-gray-300 mb-3">
					{{ t("admin.dashboard.searches.zeroNote") }}
				</p>
				<ul v-if="zeroResultSearches.length" class="space-y-2">
					<li
						v-for="s in zeroResultSearches"
						:key="s.query"
						class="flex items-center justify-between gap-3 text-sm"
					>
						<span class="text-gray-800 dark:text-gray-200 truncate" :title="s.query">
							{{ s.query }}
						</span>
						<span class="text-gray-600 dark:text-gray-300 shrink-0">
							{{ t("admin.dashboard.searches.zeroCount", { n: s.zero_count }) }}
						</span>
					</li>
				</ul>
				<p v-else class="text-sm text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.searches.zeroEmpty") }}
				</p>
			</div>
		</div>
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
		<div
			v-if="feedbackStats"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
		>
			<h3
				class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1 flex items-center gap-2"
			>
				<Icon icon="lucide:thumbs-up" class="w-5 h-5 text-indigo-500" />
				{{ t("admin.dashboard.feedback.title") }}
			</h3>
			<p class="text-xs text-gray-600 dark:text-gray-300 mb-4">
				{{ t("admin.dashboard.feedback.note") }}
			</p>
			<div
				v-if="feedbackStats.total_votes > 0"
				class="flex flex-wrap items-center gap-4 mb-4 text-sm text-gray-700 dark:text-gray-300"
			>
				<span class="font-semibold text-gray-900 dark:text-gray-100">
					{{ t("admin.dashboard.feedback.rate", { n: feedbackHelpfulRate }) }}
				</span>
				<span>
					{{
						t("admin.dashboard.feedback.counts", {
							helpful: feedbackStats.helpful_count,
							unhelpful: feedbackStats.unhelpful_count,
						})
					}}
				</span>
			</div>
			<div v-if="feedbackStats.low_rated.length" class="space-y-3">
				<h4 class="text-sm font-semibold text-gray-800 dark:text-gray-200">
					{{ t("admin.dashboard.feedback.lowRated") }}
				</h4>
				<div
					v-for="item in feedbackStats.low_rated"
					:key="item.id"
					class="flex items-center justify-between gap-3"
				>
					<NuxtLink
						:to="`/admin/posts/${item.id}`"
						class="text-sm text-blue-600 dark:text-blue-400 hover:underline truncate"
					>
						{{ item.title }}
					</NuxtLink>
					<span class="text-xs text-gray-600 dark:text-gray-300 shrink-0">
						{{
							t("admin.dashboard.feedback.voteCounts", {
								helpful: item.helpful_count,
								unhelpful: item.unhelpful_count,
							})
						}}
					</span>
				</div>
			</div>
			<p v-else class="text-sm text-gray-600 dark:text-gray-300">
				{{ t("admin.dashboard.feedback.empty") }}
			</p>
		</div>
		<div
			v-else-if="isAnalyticsFailed('feedback')"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8 flex items-center justify-between"
		>
			<div>
				<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("admin.dashboard.feedback.title") }}
				</h3>
				<p class="text-xs text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.analyticsFailed") }}
				</p>
			</div>
			<button
				type="button"
				class="px-3 py-1.5 text-xs font-medium rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
				@click="retryAnalyticsCard('feedback')"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<!-- Content decay: articles losing readership or overdue for an update -->
		<div
			v-if="decayStats"
			data-testid="decay-card"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
		>
			<h3
				class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1 flex items-center gap-2"
			>
				<Icon icon="lucide:trending-down" class="w-5 h-5 text-rose-500" />
				{{ t("admin.dashboard.decay.title") }}
			</h3>
			<p class="text-xs text-gray-600 dark:text-gray-300 mb-4">
				{{ t("admin.dashboard.decay.note") }}
			</p>
			<div class="grid grid-cols-1 md:grid-cols-2 gap-6">
				<div>
					<h4 class="text-sm font-semibold text-gray-800 dark:text-gray-200 mb-2">
						{{ t("admin.dashboard.decay.decliningTitle") }}
					</h4>
					<div v-if="decayStats.declining.length" class="space-y-2">
						<div
							v-for="item in decayStats.declining"
							:key="item.id"
							class="flex items-center justify-between gap-3"
						>
							<NuxtLink
								:to="`/admin/posts/${item.id}`"
								class="text-sm text-blue-600 dark:text-blue-400 hover:underline truncate"
							>
								{{ item.title }}
							</NuxtLink>
							<span class="text-xs text-rose-600 dark:text-rose-400 shrink-0">
								{{ t("admin.dashboard.decay.changePct", { n: item.change_pct }) }} ·
								{{
									t("admin.dashboard.decay.viewsTransition", {
										recent: item.recent_views,
										previous: item.previous_views,
									})
								}}
							</span>
						</div>
					</div>
					<p v-else class="text-sm text-gray-600 dark:text-gray-300">
						{{ t("admin.dashboard.decay.empty") }}
					</p>
				</div>
				<div>
					<h4 class="text-sm font-semibold text-gray-800 dark:text-gray-200 mb-2">
						{{ t("admin.dashboard.decay.staleTitle") }}
					</h4>
					<div v-if="decayStats.stale.length" class="space-y-2">
						<div
							v-for="item in decayStats.stale"
							:key="item.id"
							class="flex items-center justify-between gap-3"
						>
							<NuxtLink
								:to="`/admin/posts/${item.id}`"
								class="text-sm text-blue-600 dark:text-blue-400 hover:underline truncate"
							>
								{{ item.title }}
							</NuxtLink>
							<span class="text-xs text-gray-600 dark:text-gray-300 shrink-0">
								{{
									t("admin.dashboard.decay.staleMeta", {
										days: item.days_since_update,
										views: item.views,
									})
								}}
							</span>
						</div>
					</div>
					<p v-else class="text-sm text-gray-600 dark:text-gray-300">
						{{ t("admin.dashboard.decay.empty") }}
					</p>
				</div>
			</div>
		</div>
		<div
			v-else-if="isAnalyticsFailed('decay')"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8 flex items-center justify-between"
		>
			<div>
				<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("admin.dashboard.decay.title") }}
				</h3>
				<p class="text-xs text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.analyticsFailed") }}
				</p>
			</div>
			<button
				type="button"
				data-testid="decay-retry"
				class="px-3 py-1.5 text-xs font-medium rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
				@click="retryAnalyticsCard('decay')"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<!-- Comment activity: engagement axis -->
		<div
			v-if="commentActivity"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
		>
			<h3
				class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
			>
				<Icon icon="lucide:message-square" class="w-5 h-5 text-emerald-500" />
				{{ t("admin.dashboard.comments.title") }}
				<span class="ml-auto text-sm font-normal text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.comments.total", { n: commentActivity.total }) }}
				</span>
			</h3>
			<div class="flex items-end gap-1 h-24">
				<div
					v-for="point in commentActivity.series"
					:key="point.day"
					class="flex-1 flex items-end justify-center h-full group"
					:title="`${point.day} · ${point.count}`"
				>
					<div
						class="w-full rounded-t bg-gradient-to-t from-emerald-500 to-teal-400 group-hover:from-emerald-600 group-hover:to-teal-500 transition-colors"
						:style="{ height: commentPct(point.count) + '%' }"
					/>
				</div>
			</div>
			<div class="flex justify-between text-[10px] text-gray-600 dark:text-gray-300 mt-1">
				<span>{{ commentDayShort(commentActivity.series[0]?.day ?? "") }}</span>
				<span>{{
					commentDayShort(commentActivity.series[commentActivity.series.length - 1]?.day ?? "")
				}}</span>
			</div>
			<div
				v-if="commentActivity.top_posts.length"
				class="mt-4 pt-4 border-t border-gray-100 dark:border-gray-800"
			>
				<p class="text-sm font-medium text-gray-900 dark:text-gray-100 mb-2">
					{{ t("admin.dashboard.comments.topTitle") }}
				</p>
				<ul class="space-y-1">
					<li
						v-for="cp in commentActivity.top_posts"
						:key="cp.id"
						class="flex items-center justify-between gap-3 text-sm"
					>
						<NuxtLink
							:to="`/admin/posts/${cp.id}`"
							class="truncate text-gray-700 dark:text-gray-300 hover:text-blue-600"
						>
							{{ cp.title }}
						</NuxtLink>
						<span class="text-gray-600 dark:text-gray-300 text-xs flex items-center gap-1 shrink-0">
							<Icon icon="lucide:message-square" class="w-3.5 h-3.5" />
							{{ cp.count }}
						</span>
					</li>
				</ul>
			</div>
		</div>
		<div
			v-else-if="isAnalyticsFailed('comments')"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8 flex items-center justify-between"
		>
			<div>
				<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("admin.dashboard.comments.title") }}
				</h3>
				<p class="text-xs text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.analyticsFailed") }}
				</p>
			</div>
			<button
				type="button"
				class="px-3 py-1.5 text-xs font-medium rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
				@click="retryAnalyticsCard('comments')"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

		<!-- Reading trend: last-30-days view series + top posts -->
		<div
			v-if="viewsTrend"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8"
		>
			<h3
				class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-4 flex items-center gap-2"
			>
				<Icon icon="lucide:trending-up" class="w-5 h-5 text-blue-500" />
				{{ t("admin.dashboard.trend.title") }}
				<span class="ml-auto text-sm font-normal text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.trend.total", { n: viewsTrend.total }) }}
				</span>
			</h3>
			<div class="flex items-end gap-1 h-24">
				<div
					v-for="point in viewsTrend.series"
					:key="point.day"
					class="flex-1 flex items-end justify-center h-full group"
					:title="`${point.day} · ${point.views}`"
				>
					<div
						class="w-full rounded-t bg-gradient-to-t from-blue-500 to-indigo-400 group-hover:from-blue-600 group-hover:to-indigo-500 transition-colors"
						:style="{ height: trendPct(point.views) + '%' }"
					/>
				</div>
			</div>
			<div class="flex justify-between text-[10px] text-gray-600 dark:text-gray-300 mt-1">
				<span>{{ trendDayShort(viewsTrend.series[0]?.day ?? "") }}</span>
				<span>{{ trendDayShort(viewsTrend.series[viewsTrend.series.length - 1]?.day ?? "") }}</span>
			</div>
			<div
				v-if="viewsTrend.top_posts.length"
				class="mt-4 pt-4 border-t border-gray-100 dark:border-gray-800"
			>
				<p class="text-sm font-medium text-gray-900 dark:text-gray-100 mb-2">
					{{ t("admin.dashboard.trend.topTitle") }}
				</p>
				<ul class="space-y-1">
					<li
						v-for="tp in viewsTrend.top_posts"
						:key="tp.id"
						class="flex items-center justify-between gap-3 text-sm"
					>
						<NuxtLink
							:to="`/admin/posts/${tp.id}`"
							class="truncate text-gray-700 dark:text-gray-300 hover:text-blue-600"
						>
							{{ tp.title }}
						</NuxtLink>
						<span class="text-gray-600 dark:text-gray-300 text-xs flex items-center gap-1 shrink-0">
							<Icon icon="lucide:eye" class="w-3.5 h-3.5" />
							{{ tp.views }}
						</span>
					</li>
				</ul>
			</div>
		</div>
		<div
			v-else-if="isAnalyticsFailed('views')"
			class="bg-white dark:bg-gray-900 rounded-2xl border border-gray-100 dark:border-gray-800 p-5 mb-8 flex items-center justify-between"
		>
			<div>
				<h3 class="text-lg font-semibold text-gray-900 dark:text-gray-100 mb-1">
					{{ t("admin.dashboard.trend.title") }}
				</h3>
				<p class="text-xs text-gray-600 dark:text-gray-300">
					{{ t("admin.dashboard.analyticsFailed") }}
				</p>
			</div>
			<button
				type="button"
				class="px-3 py-1.5 text-xs font-medium rounded-lg bg-gray-100 dark:bg-gray-700 text-gray-700 dark:text-gray-200 hover:bg-gray-200 dark:hover:bg-gray-600 transition-colors"
				@click="retryAnalyticsCard('views')"
			>
				{{ t("common.action.retry") }}
			</button>
		</div>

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
