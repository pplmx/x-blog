import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command, type QueryParams, withQuery } from "../transport";

export type WebmentionOutboxItem = Schema<"WebmentionOutboxItem">;

export type WebmentionOutboxListResponse = Schema<"WebmentionOutboxListResponse">;

export type WebmentionOutboxResendResponse = Schema<"WebmentionOutboxResendResponse">;

export type WebmentionCandidatesResponse = Schema<"WebmentionCandidatesResponse">;

export type WebmentionCandidateItem = Schema<"WebmentionCandidateItem">;

export type WebmentionOutboxStatus = "sent" | "failed";

export interface WebmentionOutboxFilters {
	status?: WebmentionOutboxStatus | "all";
	post_id?: number;
	page?: number;
	limit?: number;
}

/** Attempt history (admin auth required; backend 404s while disabled). */
export function getAdminWebmentionOutbox(
	opts: WebmentionOutboxFilters = {},
): Promise<WebmentionOutboxListResponse> {
	const params: QueryParams = {
		status: opts.status && opts.status !== "all" ? opts.status : undefined,
		post_id: opts.post_id,
		page: opts.page ?? 1,
		limit: opts.limit ?? 20,
	};
	return command<WebmentionOutboxListResponse>(withQuery("/api/admin/webmention-outbox", params), {
		headers: adminAuthHeaders(),
	});
}

/** Explicitly send or retry a Webmention to an external target URL. */
export function sendAdminWebmention(
	postId: number,
	targetUrl: string,
): Promise<WebmentionOutboxItem> {
	return command<WebmentionOutboxItem>("/api/admin/webmention-outbox", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { post_id: postId, target_url: targetUrl.trim() },
	});
}

/** Remove one local outbox attempt record without sending a remote request. */
export function deleteAdminWebmention(outboxId: number): Promise<void> {
	return command<void>(`/api/admin/webmention-outbox/${outboxId}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Externally linked targets found in a public post with their outbox status. */
export function getAdminWebmentionCandidates(
	postId: number,
): Promise<WebmentionCandidatesResponse> {
	return command<WebmentionCandidatesResponse>(
		`/api/admin/webmention-outbox/posts/${postId}/candidates`,
		{ headers: adminAuthHeaders() },
	);
}

/** Explicitly notify previously sent targets after unpublishing a post. */
export function sendAdminWebmentionDeleteNotices(
	postId: number,
): Promise<WebmentionOutboxResendResponse> {
	return command<WebmentionOutboxResendResponse>(
		`/api/admin/webmention-outbox/posts/${postId}/delete-notices`,
		{
			method: "POST",
			headers: adminAuthHeaders(),
		},
	);
}

/** Explicitly re-notify every previously sent target after a post update. */
export function resendAdminWebmentions(postId: number): Promise<WebmentionOutboxResendResponse> {
	return command<WebmentionOutboxResendResponse>(
		`/api/admin/webmention-outbox/posts/${postId}/resend`,
		{
			method: "POST",
			headers: adminAuthHeaders(),
		},
	);
}

/** Explicitly retry every currently failed target for a public post. */
export function retryFailedAdminWebmentions(
	postId: number,
): Promise<WebmentionOutboxResendResponse> {
	return command<WebmentionOutboxResendResponse>(
		`/api/admin/webmention-outbox/posts/${postId}/retry-failed`,
		{
			method: "POST",
			headers: adminAuthHeaders(),
		},
	);
}
