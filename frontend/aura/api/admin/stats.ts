import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command } from "../transport";

export type AdminViewsTrend = Schema<"ViewsTrendResponse">;

export type AdminFollowStats = Schema<"FollowStatsResponse">;

export type AdminSearchTerm = Schema<"SearchTermItem">;

export type AdminCommentActivity = Schema<"CommentActivityResponse">;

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

/** Top public search terms with counts (auth required). */
export function getAdminSearchTerms(): Promise<AdminSearchTerm[]> {
	return command<AdminSearchTerm[]>("/api/admin/stats/searches", {
		headers: adminAuthHeaders(),
	});
}

/** Comment activity series, totals, and busiest posts (auth required). */
export function getAdminCommentActivity(): Promise<AdminCommentActivity> {
	return command<AdminCommentActivity>("/api/admin/stats/comments", {
		headers: adminAuthHeaders(),
	});
}
