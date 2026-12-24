import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command } from "../transport";

export type AdminViewsTrend = Schema<"ViewsTrendResponse">;

export type AdminFollowStats = Schema<"FollowStatsResponse">;

export type AdminSearchTerm = Schema<"SearchTermItem">;

export type AdminSearchStats = Schema<"SearchStatsResponse">;

export type AdminFeedbackStats = Schema<"FeedbackStatsResponse">;

export type AdminDecayStats = Schema<"ContentDecayResponse">;

export type AdminCommentActivity = Schema<"CommentActivityResponse">;

export type AdminBlogStats = Schema<"BlogStatsResponse">;

/** Unfiltered dashboard aggregates (drafts/scheduled/pending included; auth required). */
export function getAdminBlogStats(): Promise<AdminBlogStats> {
	return command<AdminBlogStats>("/api/admin/stats/blog", {
		headers: adminAuthHeaders(),
	});
}

/** Per-day reading trend plus the period's top posts (auth required). */
export function getAdminViewsTrend(days: number = 30): Promise<AdminViewsTrend> {
	return command<AdminViewsTrend>(`/api/admin/stats/views?days=${days}`, {
		headers: adminAuthHeaders(),
	});
}

/** Reader-follow totals and top followed series/categories (auth required). */
export function getAdminFollowStats(): Promise<AdminFollowStats> {
	return command<AdminFollowStats>("/api/admin/stats/follows", {
		headers: adminAuthHeaders(),
	});
}

/** Top public search terms plus zero-result gaps (auth required). */
export function getAdminSearchStats(): Promise<AdminSearchStats> {
	return command<AdminSearchStats>("/api/admin/stats/searches", {
		headers: adminAuthHeaders(),
	});
}

/** Anonymous post helpfulness totals and lowest-rated posts (auth required). */
export function getAdminFeedbackStats(): Promise<AdminFeedbackStats> {
	return command<AdminFeedbackStats>("/api/admin/stats/feedback", {
		headers: adminAuthHeaders(),
	});
}

/** Content-decay report: declining posts and stale published posts (auth required). */
export function getAdminDecayStats(): Promise<AdminDecayStats> {
	return command<AdminDecayStats>("/api/admin/stats/views/decay", {
		headers: adminAuthHeaders(),
	});
}

/** Comment activity series, totals, and busiest posts (auth required). */
export function getAdminCommentActivity(): Promise<AdminCommentActivity> {
	return command<AdminCommentActivity>("/api/admin/stats/comments", {
		headers: adminAuthHeaders(),
	});
}
