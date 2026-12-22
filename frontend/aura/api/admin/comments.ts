import { adminAuthHeaders } from "../auth";
import type { Comment } from "../contracts/shared";
import type { Schema } from "../generated";
import type { QueryParams } from "../transport";
import { command, withQuery } from "../transport";

export type AdminComment = Schema<"AdminCommentItem">;

export type AdminCommentListResponse = Schema<"AdminCommentListResponse">;

export interface AdminCommentFilters {
	postId?: number;
	isApproved?: boolean;
	q?: string;
	dateFrom?: string;
	dateTo?: string;
	flagged?: boolean;
}

/**
 * Comments for the admin panel (auth required; paginated envelope).
 * Imperative on purpose: the page reloads from event handlers (filters,
 * paging, approve), and `await useFetch` outside setup resolves before the
 * data ref arrives (flaky empty list under load).
 */
export function getAdminComments(
	opts: AdminCommentFilters = {},
	page = 1,
	limit = 20,
): Promise<AdminCommentListResponse> {
	const params: QueryParams = {
		post_id: opts.postId,
		is_approved: opts.isApproved,
		q: opts.q,
		date_from: opts.dateFrom,
		date_to: opts.dateTo,
		flagged: opts.flagged,
		page,
		limit,
	};
	return command<AdminCommentListResponse>(withQuery("/api/admin/comments", params), {
		headers: adminAuthHeaders(),
	});
}

export type AdminCommentFlagsDismissResponse = Schema<"AdminCommentFlagsDismissResponse">;

export type AdminCommentBatchDeleteResponse = Schema<"AdminCommentBatchDeleteResponse">;

export type AdminCommentBatchApproveResponse = Schema<"AdminCommentBatchApproveResponse">;

/** Dismiss all reader flags on a comment (auth required). */
export function dismissAdminCommentFlags(
	commentId: number,
): Promise<AdminCommentFlagsDismissResponse> {
	return command<AdminCommentFlagsDismissResponse>(`/api/admin/comments/${commentId}/flags`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Bulk-delete selected comments (auth required). Returns the deleted count. */
export function batchDeleteAdminComments(ids: number[]): Promise<AdminCommentBatchDeleteResponse> {
	return command<AdminCommentBatchDeleteResponse>("/api/admin/comments/batch-delete", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { ids },
	});
}

/** Batch approve or reject comments (auth required). */
export function batchApproveAdminComments(
	ids: number[],
	approved: boolean,
): Promise<AdminCommentBatchApproveResponse> {
	return command<AdminCommentBatchApproveResponse>("/api/admin/comments/batch-approve", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { ids, approved },
	});
}

/** Delete a comment (auth required). */
export function deleteAdminComment(commentId: number): Promise<void> {
	return command<void>(`/api/admin/comments/${commentId}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Feature or unfeature an approved comment on the public thread (auth required). */
export function featureAdminComment(commentId: number, featured: boolean): Promise<Comment> {
	return command<Comment>(`/api/admin/comments/${commentId}/feature`, {
		method: "PATCH",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { featured },
	});
}

/** Approve or reject a comment (auth required). */
export function approveAdminComment(commentId: number, approved: boolean): Promise<Comment> {
	return command<Comment>(`/api/comments/${commentId}/approve`, {
		method: "PATCH",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { approved },
	});
}

/**
 * Reply to a comment as the blog author. The reply is an
 * immediately-approved, author-flagged comment that notifies the replied-to
 * reader + thread followers; returns the created comment.
 */
export function replyAdminComment(commentId: number, content: string): Promise<Comment> {
	return command<Comment>(`/api/admin/comments/${commentId}/reply`, {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { content },
	});
}
