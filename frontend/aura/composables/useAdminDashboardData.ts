import { computed, ref } from "vue";

import type { AdminComment } from "~~/api/admin/comments";
import { approveAdminComment, getAdminComments } from "~~/api/admin/comments";
import type { AdminPost } from "~~/api/admin/posts";
import { getAdminPosts } from "~~/api/admin/posts";
import {
	getAdminBlogStats,
	getAdminCommentActivity,
	getAdminDecayStats,
	getAdminFeedbackStats,
	getAdminFollowStats,
	getAdminSearchStats,
	getAdminViewsTrend,
} from "~~/api/admin/stats";
import type {
	AdminBlogStats,
	AdminCommentActivity,
	AdminDecayStats,
	AdminFeedbackStats,
	AdminFollowStats,
	AdminSearchStats,
	AdminViewsTrend,
} from "~~/api/admin/stats";
import { getAdminCategories, getAdminTags } from "~~/api/admin/taxonomy";
import type { Category, Tag } from "~~/api/contracts/shared";
import { apiErrorMessage } from "~~/api/errors";
import { effectivePublishTs, formatDateTime, parseApiDate } from "~~/composables/apiDate";
import { useLang } from "~~/composables/useLang";

type AnalyticsKey = "views" | "follows" | "searches" | "feedback" | "decay" | "comments";

/** Admin dashboard data loading, per-axis analytics retries, derived stats and
 *  the pending-comments quick-card actions. */
export function useAdminDashboardData() {
	const { t, locale } = useLang();

	// Client-side data load. The admin layout hides this page's slot on the
	// server (auth is localStorage-only), so the page mounts client-side after
	// hydration; imperatively load after mount while keeping SSR gating.
	const posts = ref<AdminPost[]>([]);
	const categories = ref<Category[] | null>(null);
	const tags = ref<Tag[] | null>(null);
	const allComments = ref<AdminComment[]>([]);
	const blogStats = ref<AdminBlogStats | null>(null);
	const loading = ref(true);
	// A failed load (expired admin token → 401, transient network, a post page
	// error) must be surfaced as an explicit error branch with a retry.
	const loadError = ref(false);

	const viewsTrend = ref<AdminViewsTrend | null>(null);
	const followStats = ref<AdminFollowStats | null>(null);
	const searchStats = ref<AdminSearchStats | null>(null);
	const decayStats = ref<AdminDecayStats | null>(null);
	const feedbackStats = ref<AdminFeedbackStats | null>(null);
	const commentActivity = ref<AdminCommentActivity | null>(null);

	const feedbackHelpfulRate = computed(() => {
		const total = feedbackStats.value?.total_votes ?? 0;
		return total > 0 ? Math.round(((feedbackStats.value?.helpful_count ?? 0) / total) * 100) : 0;
	});

	const commentMax = computed(() =>
		Math.max(1, ...(commentActivity.value?.series.map((d) => d.count) ?? [])),
	);
	function commentPct(count: number): number {
		return Math.round((count / commentMax.value) * 100);
	}

	// Per-analytics failure state so a single failing endpoint surfaces its own
	// inline retry instead of silently hiding the card.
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
			const data = await getAdminViewsTrend(30);
			if (!data || !Array.isArray(data.series)) throw new Error("invalid views trend");
			viewsTrend.value = data;
			setAnalyticsFailed("views", false);
		} catch {
			viewsTrend.value = null;
			setAnalyticsFailed("views", true);
		}
	}
	async function loadFollowStats(): Promise<void> {
		try {
			const data = await getAdminFollowStats();
			if (!data || !Array.isArray(data.top_series) || !Array.isArray(data.top_categories)) {
				throw new Error("invalid follow stats");
			}
			followStats.value = data;
			setAnalyticsFailed("follows", false);
		} catch {
			followStats.value = null;
			setAnalyticsFailed("follows", true);
		}
	}
	async function loadSearchStats(): Promise<void> {
		try {
			const data = await getAdminSearchStats();
			if (!data || !Array.isArray(data.top_terms) || !Array.isArray(data.zero_result_terms)) {
				throw new Error("invalid search stats");
			}
			searchStats.value = data;
			setAnalyticsFailed("searches", false);
		} catch {
			searchStats.value = null;
			setAnalyticsFailed("searches", true);
		}
	}
	async function loadFeedbackStats(): Promise<void> {
		try {
			const data = await getAdminFeedbackStats();
			if (!data || !Array.isArray(data.low_rated)) throw new Error("invalid feedback stats");
			feedbackStats.value = data;
			setAnalyticsFailed("feedback", false);
		} catch {
			feedbackStats.value = null;
			setAnalyticsFailed("feedback", true);
		}
	}
	async function loadDecayStats(): Promise<void> {
		try {
			const data = await getAdminDecayStats();
			if (!data || !Array.isArray(data.declining) || !Array.isArray(data.stale)) {
				throw new Error("invalid decay stats");
			}
			decayStats.value = data;
			setAnalyticsFailed("decay", false);
		} catch {
			decayStats.value = null;
			setAnalyticsFailed("decay", true);
		}
	}
	async function loadCommentActivity(): Promise<void> {
		try {
			const data = await getAdminCommentActivity();
			if (!data || !Array.isArray(data.series) || !Array.isArray(data.top_posts)) {
				throw new Error("invalid comment activity");
			}
			commentActivity.value = data;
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

	const loadedAt = ref(formatDateTime(new Date(), locale.value));

	async function loadDashboard(): Promise<void> {
		loadError.value = false;
		try {
			const supportingData = Promise.all([
				getAdminCategories(),
				getAdminTags(),
				// The pending quick-card derives from these items, so request the
				// moderation queue itself (is_approved=false) with the card's limit.
				getAdminComments({ isApproved: false }, 1, 5),
				getAdminBlogStats(),
				// Analytics axes: best-effort loads that fill their own refs and
				// record per-axis failure.
				loadViewsTrend(),
				loadFollowStats(),
				loadSearchStats(),
				loadFeedbackStats(),
				loadDecayStats(),
				loadCommentActivity(),
			]);
			// Paginate the admin posts endpoint (skip/limit, all statuses) to load
			// every post for dashboard rankings while the independent supporting
			// requests are already in flight.
			const batchSize = 100;
			const postsPage: AdminPost[] = [];
			let skip = 0;
			for (;;) {
				const res = await getAdminPosts({ skip, limit: batchSize });
				postsPage.push(...res.items);
				if (postsPage.length >= res.pagination.total || res.items.length < batchSize) break;
				skip += batchSize;
			}
			const [catData, tagData, commentsData, statsData] = await supportingData;
			posts.value = postsPage;
			categories.value = catData;
			tags.value = tagData;
			allComments.value = commentsData.items;
			blogStats.value = statsData;
		} catch (cause) {
			// An expired/revoked admin session makes every admin call 401 — the
			// shared transport has already dropped the stale token and redirected
			// to /admin/login, so skip the misleading outage branch.
			const status =
				(cause as { statusCode?: number } | undefined)?.statusCode ??
				(cause as { response?: { status?: number } } | undefined)?.response?.status;
			if (status === 401) return;
			posts.value = [];
			categories.value = null;
			tags.value = null;
			allComments.value = [];
			blogStats.value = null;
			loadError.value = true;
		} finally {
			loading.value = false;
			// Stamp the freshness time when the load actually completes.
			loadedAt.value = formatDateTime(new Date(), locale.value);
		}
	}

	const publishedCount = computed(
		() => blogStats.value?.published_posts ?? posts.value.filter((p) => p.published).length,
	);
	// Draft = total minus published minus scheduled. The backend only excludes
	// future-publish_at posts from published_posts.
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
	// created_at); a future-scheduled post is not live yet.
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

	const topPosts = computed(() => [...posts.value].sort((a, b) => (b.views || 0) - (a.views || 0)));
	const topPostsTop = computed(() => topPosts.value.slice(0, 5));
	const maxTopViews = computed(() => Math.max(1, ...topPostsTop.value.map((p) => p.views || 0)));
	function topViewsPct(views: number): number {
		return Math.round((views / maxTopViews.value) * 100);
	}

	const recentPendingComments = computed(() => pendingComments.value.slice(0, 5));

	function postsInCategory(catId: number): number {
		return posts.value.filter((p) => p.category_id === catId && p.published).length;
	}

	const approveError = ref<string | null>(null);
	// Per-comment in-flight set so an approve/reject click disables THAT row's
	// buttons while the request runs without freezing the whole dashboard.
	const approvingIds = ref<Set<number>>(new Set());

	async function handleApprove(commentId: number, approved: boolean) {
		if (approvingIds.value.has(commentId)) return;
		const comment = allComments.value.find((c) => c.id === commentId);
		const previous = comment?.is_approved;
		approvingIds.value = new Set(approvingIds.value).add(commentId);
		approveError.value = null;
		try {
			await approveAdminComment(commentId, approved);
			// Both approve and reject leave the pending queue (reject stamps
			// reviewed_at server-side), so remove the row and decrement once.
			if (comment) {
				allComments.value = allComments.value.filter((c) => c.id !== commentId);
				if (commentActivity.value && typeof commentActivity.value.pending_count === "number") {
					commentActivity.value.pending_count = Math.max(
						0,
						commentActivity.value.pending_count - 1,
					);
				}
			}
			// The quick card only ever fetched the newest-5 pending slice at load;
			// once every row in that slice is decided but pending comments remain
			// server-side, refetch to surface the next rows.
			const morePending =
				typeof commentActivity.value?.pending_count === "number"
					? commentActivity.value.pending_count > 0
					: false;
			if (comment && recentPendingComments.value.length === 0 && morePending) {
				await loadPendingComments();
			}
		} catch (e) {
			if (comment && typeof previous === "boolean") comment.is_approved = previous;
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
			// Best-effort: a failed refetch leaves the already-decided slice in place.
		}
	}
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

	return {
		posts,
		categories,
		tags,
		allComments,
		blogStats,
		loading,
		loadError,
		viewsTrend,
		followStats,
		searchStats,
		decayStats,
		feedbackStats,
		commentActivity,
		feedbackHelpfulRate,
		commentPct,
		commentDayShort,
		trendPct,
		trendDayShort,
		analyticsFailed,
		isAnalyticsFailed,
		retryAnalyticsCard,
		loadDashboard,
		publishedCount,
		draftCount,
		totalViews,
		pendingComments,
		pendingCommentsCount,
		recentPosts,
		topPosts,
		topPostsTop,
		topViewsPct,
		recentPendingComments,
		postsInCategory,
		approveError,
		approvingIds,
		handleApprove,
		loadPendingComments,
		loadedAt,
		stats,
	};
}
