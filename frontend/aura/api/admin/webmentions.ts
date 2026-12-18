import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command, type QueryParams, withQuery } from "../transport";

export type AdminWebmentionItem = Schema<"AdminWebmentionItem">;

export type AdminWebmentionListResponse = Schema<"AdminWebmentionListResponse">;

export type WebmentionStatus = AdminWebmentionItem["status"];

export interface AdminWebmentionFilters {
	status?: WebmentionStatus | "all";
	page?: number;
	limit?: number;
}

/** Moderation queue (admin auth required; backend 404s while disabled). */
export function getAdminWebmentions(
	opts: AdminWebmentionFilters = {},
): Promise<AdminWebmentionListResponse> {
	const params: QueryParams = {
		status: opts.status && opts.status !== "all" ? opts.status : undefined,
		page: opts.page ?? 1,
		limit: opts.limit ?? 20,
	};
	return command<AdminWebmentionListResponse>(withQuery("/api/admin/webmentions", params), {
		headers: adminAuthHeaders(),
	});
}

/** Approve or reject a mention; rejecting may carry an optional reason. */
export function moderateAdminWebmention(
	id: number,
	action: "approve" | "reject",
	reason?: string,
): Promise<AdminWebmentionItem> {
	const trimmed = reason?.trim();
	return command<AdminWebmentionItem>(`/api/admin/webmentions/${id}/moderate`, {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { action, reason: trimmed ? trimmed : null },
	});
}
