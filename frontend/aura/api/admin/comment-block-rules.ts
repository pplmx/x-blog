import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command } from "../transport";

/** A normalized admin comment blocklist rule. */
export type CommentBlockRule = Schema<"CommentBlockRule">;

/** Rule type accepted by the API ("keyword" | "domain"). */
export type CommentBlockRuleKind = CommentBlockRule["kind"];

/** List response for the admin blocklist. */
export type CommentBlockRuleListResponse = Schema<"CommentBlockRuleListResponse">;

/** List every active comment blocklist rule. */
export function listCommentBlockRules(): Promise<CommentBlockRuleListResponse> {
	return command<CommentBlockRuleListResponse>("/api/admin/comment-block-rules", {
		headers: adminAuthHeaders(),
	});
}

/** Add a keyword or domain rule (backend normalizes and validates it). */
export function createCommentBlockRule(
	kind: CommentBlockRuleKind,
	value: string,
): Promise<CommentBlockRule> {
	return command<CommentBlockRule>("/api/admin/comment-block-rules", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { kind, value },
	});
}

/** Remove a blocklist rule by id. */
export function deleteCommentBlockRule(id: number): Promise<void> {
	return command<void>(`/api/admin/comment-block-rules/${id}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}
