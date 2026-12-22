import { readerAuthHeaders } from "../auth";
import type { Comment } from "../contracts/shared";
import { command } from "../transport";
import type { Schema } from "../generated";

/** Moderation status of a reader's own comment. */
type MyCommentStatus = "pending" | "approved" | "rejected";

/** One of the caller's own comments, its moderation status, and the post it
 * was left on (for navigation back to the thread). */
export type MyComment = Schema<"ReaderCommentItem">;

export type MyCommentListResponse = Schema<"ReaderCommentListResponse">;

export type ParticipatedDiscussion = Schema<"ParticipatedDiscussionItem">;

export type ParticipatedDiscussionListResponse = Schema<"ParticipatedDiscussionListResponse">;

/** Valid status filters for a reader's own comment history. */
export type MyCommentStatusFilter = "all" | MyCommentStatus;

/**
 * The signed-in reader's own comment history across statuses (401 when no
 * token). `q` (optional) filters to comments whose content matches the term —
 * the endpoint escapes LIKE metacharacters, so % and _ match literally.
 * Imperative command (client-only read invoked from onMounted / after delete)
 * — never a setup `useFetch`, whose non-setup execution can resolve before the
 * data ref arrives. (q filter)
 */
export function getMyComments(
	status: MyCommentStatusFilter = "all",
	page = 1,
	limit = 20,
	q?: string,
): Promise<MyCommentListResponse> {
	return command<MyCommentListResponse>("/api/reader/me/comments", {
		query: { status, page, limit, q: q?.trim() || undefined },
		headers: readerAuthHeaders(),
	});
}

/** Publicly-visible threads the reader has participated in (401 when no token). */
export function getMyDiscussions(
	page = 1,
	limit = 20,
): Promise<ParticipatedDiscussionListResponse> {
	return command<ParticipatedDiscussionListResponse>("/api/reader/me/discussions", {
		query: { page, limit },
		headers: readerAuthHeaders(),
	});
}

/** Delete one of the reader's own comments (204; 404 for another's / unknown). */
export function deleteMyComment(commentId: number): Promise<void> {
	return command<void>(`/api/reader/me/comments/${commentId}`, {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}

/** Update one of the reader's own comments (returns the updated CommentPublic;
 * 404 for another's / unknown). */
export function updateMyComment(commentId: number, content: string): Promise<Comment> {
	return command<Comment>(`/api/reader/me/comments/${commentId}`, {
		method: "PATCH",
		headers: readerAuthHeaders(),
		body: { content },
	});
}
