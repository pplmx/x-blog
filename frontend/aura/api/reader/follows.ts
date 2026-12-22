import { readerAuthHeaders } from "../auth";
import type { ContentLanguage } from "../contracts/shared";
import { command, query } from "../transport";
import type { Schema } from "../generated";

export type FollowsFeedItem = Schema<"FollowsFeedItem">;
export type FollowsFeedResponse = Schema<"FollowsFeedResponse">;
export type FollowedReaderUpdate = Schema<"FollowedReaderUpdate">;
export type FollowsFeedSeenResponse = Schema<"FollowsFeedSeenResponse">;

/** The series the signed-in reader follows for new-part push. */
export type FollowedSeriesItem = Schema<"FollowedSeriesItem">;

export type FollowedSeriesListResponse = Schema<"FollowedSeriesListResponse">;

export interface SeriesFollowState {
	series_id: number;
	series_slug: string;
	following: boolean;
	notify: boolean;
}

/** The categories the signed-in reader follows (durable reader-level intent). */
export type FollowedCategoryItem = Schema<"FollowedCategoryItem">;

export type FollowedCategoryListResponse = Schema<"FollowedCategoryListResponse">;

export interface CategoryFollowState {
	category_id: number;
	category_name: string;
	following: boolean;
	notify: boolean;
}

/** The tags the signed-in reader follows (durable reader-level intent). */
export type FollowedTagItem = Schema<"FollowedTagItem">;

export type FollowedTagListResponse = Schema<"FollowedTagListResponse">;

export interface TagFollowState {
	tag_id: number;
	tag_name: string;
	following: boolean;
	notify: boolean;
}

/**
 * Recent public updates from the reader's follows (posts + followed-reader
 * comments). Paginated; `language` optionally scopes both axes.
 */
export function useReaderFollowsFeed(limit = 12, language?: ContentLanguage) {
	return query<FollowsFeedResponse>("/api/reader/me/follows-feed", {
		query: { limit, ...(language ? { language } : {}) },
		headers: readerAuthHeaders(),
		server: false,
	});
}

/**
 * Imperative "latest from your follows" page (home onMounted loader / /follows
 * page) — the imperative seam; see getReaderSeriesFollows for why
 * lifecycle-hook loaders must never run a useFetch query.
 */
export function getReaderFollowsFeed(
	limit = 12,
	page = 1,
	language?: ContentLanguage,
): Promise<FollowsFeedResponse> {
	return command<FollowsFeedResponse>("/api/reader/me/follows-feed", {
		query: { limit, page, ...(language ? { language } : {}) },
		headers: readerAuthHeaders(),
	});
}

/** Advance the signed-in reader's follows-feed visit cursor after displaying a snapshot. */
export function markReaderFollowsFeedSeen(): Promise<FollowsFeedSeenResponse> {
	return command<FollowsFeedSeenResponse>("/api/reader/me/follows-feed/seen", {
		method: "POST",
		headers: readerAuthHeaders(),
	});
}

/** Reactive list of the series the signed-in reader follows. */
export function useReaderSeriesFollows() {
	return query<FollowedSeriesListResponse>("/api/reader/me/series-follows", {
		headers: readerAuthHeaders(),
		server: false,
	});
}

/**
 * Imperative list of the reader's followed series (await the response directly).
 *
 * Fire-and-forget client GET from the account page's onMounted — must run
 * through the imperative `command` seam, never `useFetch`: in a sync-setup
 * component `useFetch` requires a setup/suspense context to trigger execution
 * and its request silently never leaves the browser when called from a
 * lifecycle hook. Mirrors getMyPostSubscriptions.
 */
export function getReaderSeriesFollows(): Promise<FollowedSeriesListResponse> {
	return command<FollowedSeriesListResponse>("/api/reader/me/series-follows", {
		headers: readerAuthHeaders(),
	});
}

/** Reactive list of the categories the signed-in reader follows. */
export function useReaderCategoryFollows() {
	return query<FollowedCategoryListResponse>("/api/reader/me/category-follows", {
		headers: readerAuthHeaders(),
		server: false,
	});
}

/** Imperative list of the reader's followed categories ($fetch seam, see getReaderSeriesFollows). */
export function getReaderCategoryFollows(): Promise<FollowedCategoryListResponse> {
	return command<FollowedCategoryListResponse>("/api/reader/me/category-follows", {
		headers: readerAuthHeaders(),
	});
}

/** Follow a series for new-part push (idempotent). */
export function followReaderSeries(seriesId: number): Promise<SeriesFollowState> {
	return command<SeriesFollowState>(`/api/reader/me/series/${seriesId}/follow`, {
		method: "PUT",
		headers: readerAuthHeaders(),
	});
}

/** Toggle new-part push on/off for a series the reader already follows. */
export function setSeriesFollowNotify(
	seriesId: number,
	notify: boolean,
): Promise<SeriesFollowState> {
	return command<SeriesFollowState>(`/api/reader/me/series/${seriesId}/follow`, {
		method: "PATCH",
		headers: readerAuthHeaders(),
		body: { notify },
	});
}

/** Unfollow a series (idempotent 204). */
export function unfollowReaderSeries(seriesId: number): Promise<null> {
	return command<null>(`/api/reader/me/series/${seriesId}/follow`, {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}

/** Follow a category for new-post push (idempotent). */
export function followReaderCategory(categoryId: number): Promise<CategoryFollowState> {
	return command<CategoryFollowState>(`/api/reader/me/categories/${categoryId}/follow`, {
		method: "PUT",
		headers: readerAuthHeaders(),
	});
}

/** Toggle new-post push on/off for a category the reader already follows. */
export function setCategoryFollowNotify(
	categoryId: number,
	notify: boolean,
): Promise<CategoryFollowState> {
	return command<CategoryFollowState>(`/api/reader/me/categories/${categoryId}/follow`, {
		method: "PATCH",
		headers: readerAuthHeaders(),
		body: { notify },
	});
}

/** Unfollow a category (idempotent 204). */
export function unfollowReaderCategory(categoryId: number): Promise<null> {
	return command<null>(`/api/reader/me/categories/${categoryId}/follow`, {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}

/** Reactive list of the tags the signed-in reader follows. */
export function useReaderTagFollows() {
	return query<FollowedTagListResponse>("/api/reader/me/tag-follows", {
		headers: readerAuthHeaders(),
		server: false,
	});
}

/** Imperative list of the reader's followed tags ($fetch seam, see getReaderSeriesFollows). */
export function getReaderTagFollows(): Promise<FollowedTagListResponse> {
	return command<FollowedTagListResponse>("/api/reader/me/tag-follows", {
		headers: readerAuthHeaders(),
	});
}

/** Follow a tag for new-post push (idempotent). */
export function followReaderTag(tagId: number): Promise<TagFollowState> {
	return command<TagFollowState>(`/api/reader/me/tags/${tagId}/follow`, {
		method: "PUT",
		headers: readerAuthHeaders(),
	});
}

/** Toggle new-post push on/off for a tag the reader already follows. */
export function setTagFollowNotify(tagId: number, notify: boolean): Promise<TagFollowState> {
	return command<TagFollowState>(`/api/reader/me/tags/${tagId}/follow`, {
		method: "PATCH",
		headers: readerAuthHeaders(),
		body: { notify },
	});
}

/** Unfollow a tag (idempotent 204). */
export function unfollowReaderTag(tagId: number): Promise<null> {
	return command<null>(`/api/reader/me/tags/${tagId}/follow`, {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}

/** The writers the signed-in reader follows — pen name only. */
export type FollowedAuthorItem = Schema<"FollowedAuthorItem">;

export type FollowedAuthorListResponse = Schema<"FollowedAuthorListResponse">;

export interface AuthorFollowState {
	author_id: number;
	display_name: string;
	following: boolean;
	notify: boolean;
}

/** Imperative list of the reader's followed authors ($fetch seam, see getReaderSeriesFollows). */
export function getReaderAuthorFollows(): Promise<FollowedAuthorListResponse> {
	return command<FollowedAuthorListResponse>("/api/reader/me/author-follows", {
		headers: readerAuthHeaders(),
	});
}

/** Follow a writer for new-post notifications (idempotent). 404 for a
 * username-only admin — only pen-named authors are followable (no-oracle). */
export function followReaderAuthor(authorId: number): Promise<AuthorFollowState> {
	return command<AuthorFollowState>(`/api/reader/me/authors/${authorId}/follow`, {
		method: "PUT",
		headers: readerAuthHeaders(),
	});
}

/** Toggle new-post notifications on/off for an author the reader follows. */
export function setAuthorFollowNotify(
	authorId: number,
	notify: boolean,
): Promise<AuthorFollowState> {
	return command<AuthorFollowState>(`/api/reader/me/authors/${authorId}/follow`, {
		method: "PATCH",
		headers: readerAuthHeaders(),
		body: { notify },
	});
}

/** Unfollow a writer (idempotent 204). */
export function unfollowReaderAuthor(authorId: number): Promise<null> {
	return command<null>(`/api/reader/me/authors/${authorId}/follow`, {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}

// Reader-to-reader follow: subscribe to another COMMENT
// READER's approved comments. The person-to-person cousin of the author-follow
// wheel — given the profile surfaces a commenter's history, following them
// means "tell me when this person comments next" (comment fan-out on approve).
// Public identity only, never the email; display_name may be null (a reader
// who never set one) — the UI falls back to the anonymous label the profile
// shows.
/** A reader the signed-in reader follows (public identity only). */
export type FollowedReaderItem = Schema<"FollowedReaderItem">;

export type FollowedReaderListResponse = Schema<"FollowedReaderListResponse">;

export interface ReaderFollowState {
	reader_id: number;
	display_name: string | null;
	following: boolean;
	notify: boolean;
}

/** Imperative list of the reader's followed readers ($fetch seam, see getReaderSeriesFollows). */
export function getReaderFollows(): Promise<FollowedReaderListResponse> {
	return command<FollowedReaderListResponse>("/api/reader/me/follows/readers", {
		headers: readerAuthHeaders(),
	});
}

/** Follow another reader for comment fan-out (idempotent, 201/200). 400 for
 *  self-follow, uniform 404 for unknown/deactivated readers (no oracle). */
export function followReader(readerId: number): Promise<ReaderFollowState> {
	return command<ReaderFollowState>(`/api/reader/me/follows/readers/${readerId}`, {
		method: "PUT",
		headers: readerAuthHeaders(),
	});
}

/** Unfollow a reader (idempotent 204). */
export function unfollowReader(readerId: number): Promise<null> {
	return command<null>(`/api/reader/me/follows/readers/${readerId}`, {
		method: "DELETE",
		headers: readerAuthHeaders(),
	});
}
