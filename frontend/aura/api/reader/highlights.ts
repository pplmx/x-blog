import { readerAuthHeaders } from "../auth";
import { command, query } from "../transport";
import type { Schema } from "../generated";

/** A reader's saved passage. */
export type ReaderHighlight = Schema<"ReaderHighlightItem">;

export type ReaderHighlightListResponse = Schema<"ReaderHighlightListResponse">;

/** Reactive list of the signed-in reader's highlights (newest first). */
export function useReaderHighlights(page = 1, limit = 50, postId?: number) {
	return query<ReaderHighlightListResponse>("/api/reader/me/highlights", {
		query: { page, limit, ...(postId != null ? { post_id: postId } : {}) },
		headers: readerAuthHeaders(),
		server: false,
	});
}

/** Imperative highlights list for handlers that need the data directly. */
export function getReaderHighlights(
	page = 1,
	limit = 50,
	postId?: number,
): Promise<ReaderHighlightListResponse> {
	return command<ReaderHighlightListResponse>("/api/reader/me/highlights", {
		query: { page, limit, ...(postId != null ? { post_id: postId } : {}) },
		headers: readerAuthHeaders(),
	});
}

/** Save a passage from a post (idempotent: returns 201/200 as already-existed). */
export function createReaderHighlight(
	postId: number,
	text: string,
	note?: string,
): Promise<ReaderHighlight> {
	return command<ReaderHighlight>("/api/reader/me/highlights", {
		method: "POST",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { post_id: postId, text, note: note ?? undefined },
	});
}

/** Update a highlight's private note (owner-only). */
export function updateReaderHighlightNote(id: number, note: string): Promise<ReaderHighlight> {
	return command<ReaderHighlight>(`/api/reader/me/highlights/${id}`, {
		method: "PATCH",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { note },
	});
}

/** Toggle a highlight's anonymous share page (owner-only; default private). */
export function setReaderHighlightPublic(id: number, isPublic: boolean): Promise<ReaderHighlight> {
	return command<ReaderHighlight>(`/api/reader/me/highlights/${id}`, {
		method: "PATCH",
		headers: { ...readerAuthHeaders(), "Content-Type": "application/json" },
		body: { is_public: isPublic },
	});
}

/** Delete a highlight (idempotent 204; removes only the caller's own row). */
export function deleteReaderHighlight(id: number): Promise<null> {
	return command<null>(`/api/reader/me/highlights/${id}`, {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}
