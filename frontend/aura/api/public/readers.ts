import type { PostListResponse } from "../contracts/shared";
import { command } from "../transport";
import type { Schema } from "../generated";

/** Public reader profile — no email, no last-login. */
export type ReaderPublicProfile = Schema<"ReaderPublicProfile">;

/** A comment on a reader's profile, with the post it was left on (navigation). */
export type ProfileComment = Schema<"ProfileCommentItem">;

export type ReaderProfilePage = Schema<"ReaderProfilePage">;

/**
 * A reader's public homepage: profile + approved comments on publicly-visible
 * posts (GET /api/readers/{id}). Public, no auth. 404 for unknown readers.
 */
export function getReaderProfile(
	readerId: number,
	page = 1,
	limit = 20,
): Promise<ReaderProfilePage> {
	return command<ReaderProfilePage>(`/api/readers/${readerId}`, {
		query: { page, limit },
	});
}

/**
 * A reader's published liked posts (GET /api/readers/{id}/likes).
 * Public like the profile — anyone can browse a reader who opted in to the
 * "Liked posts" tab. 404 (undefined) for unknown readers OR readers who never
 * opted in: one indistinguishable answer, so the surface leaks neither whether
 * the reader exists nor what they like.
 */
export function getReaderPublicLikes(
	readerId: number,
	page = 1,
	limit = 20,
): Promise<PostListResponse | null> {
	return command<PostListResponse | null>(`/api/readers/${readerId}/likes`, {
		query: { page, limit },
	});
}

/**
 * A reader's published saved posts (GET /api/readers/{id}/bookmarks).
 * Public like the profile — anyone can browse a reader who opted in to the
 * "Saved posts" tab (their curated reading list, an intentional signal).
 * 404 (undefined) for unknown readers OR readers who never opted in: one
 * indistinguishable answer, so the surface leaks neither whether the reader
 * exists nor what they saved.
 */
export function getReaderPublicBookmarks(
	readerId: number,
	page = 1,
	limit = 20,
): Promise<PostListResponse | null> {
	return command<PostListResponse | null>(`/api/readers/${readerId}/bookmarks`, {
		query: { page, limit },
	});
}

/** One '@'-mention picker suggestion — public identity only (never email). */
export type ReaderMentionSuggestion = Schema<"ReaderMentionSuggestion">;

/**
 * Reader suggestions for the comment box's '@' picker (GET /api/readers/suggest).
 * Public like the profile route: active readers whose display name matches the
 * query, case-insensitive and prefix-ranked, bounded server-side.
 */
export function suggestMentionReaders(query: string): Promise<ReaderMentionSuggestion[]> {
	return command<ReaderMentionSuggestion[]>("/api/readers/suggest", {
		query: { query },
	});
}
