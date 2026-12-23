import { type Ref, unref } from "vue";
import type { ContentLanguage } from "../contracts/shared";
import type { Schema } from "../generated";
import { type ApiQueryOptions, type QueryParams, command, query, withQuery } from "../transport";

type Getter<T> = () => T;
type MaybeGetter<T> = T | Getter<T> | Ref<T>;

/**
 * One comment search hit: the public comment shape plus
 * a mark-safe highlighted snippet and the post brief, so a result can land ON
 * the comment (#comment-{id}) instead of just the post headline.
 * Never carries the email or IP (the Comment contract omits both).
 */
export type CommentSearchItem = Schema<"CommentSearchItem">;

export type CommentSearchResponse = Schema<"CommentSearchResponse">;

export interface CommentSearchParams {
	q?: string;
	page?: number;
	limit?: number;
	language?: ContentLanguage;
}

/**
 * One combined-search hit (this feature): the common envelope /api/search/all
 * returns for every surface — a ``type`` tag and a deep-linkable ``path`` the
 * /search UI renders as a labelled card. `slug` is null for author hits (their
 * deep link is /authors/{id}), present for post/series/page.
 */
export type AllSearchItem = Schema<"SearchAllItem">;

export type AllSearchResponse = Schema<"SearchAllResponse">;

export interface AllSearchParams {
	q?: string;
	page?: number;
	limit?: number;
	language?: ContentLanguage;
}

/**
 * One "did you mean" suggestion: a canonical topic — a
 * tag, a category, or a recent public post title — that an edit-distance pass
 * judged close enough to a zero-hit query to offer as a recovery path.
 * `hits` is the count of PUBLIC posts the suggestion actually matches, so a
 * suggested tag/category is never a dead end.
 */
export type SearchSuggestion = Schema<"SearchSuggestion">;

export type SearchSuggestResponse = Schema<"SearchSuggestResponse">;

export interface SearchSuggestParams {
	q: string;
	limit?: number;
	language?: ContentLanguage;
}

/** Imperative "did you mean" lookup for a zero-hit query. */
export function getSearchSuggestions(params: SearchSuggestParams): Promise<SearchSuggestResponse> {
	return command<SearchSuggestResponse>("/api/search/suggest", {
		query: {
			q: params.q,
			limit: params.limit,
			language: params.language,
		},
	});
}

function queryPath(path: string, params: MaybeGetter<QueryParams>): string | Getter<string> {
	if (typeof params === "function") return () => withQuery(path, params());
	return () => withQuery(path, unref(params));
}

/**
 * Reactive comment search (GET /api/search/comments).
 *
 * Finds approved comments on publicly-visible posts by content, newest first,
 * each with a highlighted snippet + the post brief. Same URL-reactive contract
 * as usePostSearch: pass a computed params object and the query refetches
 * when q/page change, and gate with `enabled` when there is nothing to search.
 * Used by /search's ?type=comments mode.
 */
export function useCommentSearch(
	params: MaybeGetter<CommentSearchParams>,
	options: ApiQueryOptions<CommentSearchResponse> = {},
) {
	return query<CommentSearchResponse>(
		queryPath("/api/search/comments", params as MaybeGetter<QueryParams>),
		options,
	);
}

/**
 * Reactive combined search (GET /api/search/all).
 *
 * Searches posts + series + published static pages + author archives at once,
 * each hit carrying a ``type`` tag and a deep-linkable ``path``. Same URL-
 * reactive contract as usePostSearch/useCommentSearch: pass a computed params
 * object and the query refetches when q/page change, and gate with `enabled`
 * when there is nothing to search. Used by /search's ?type=all mode.
 */
export function useAllSearch(
	params: MaybeGetter<AllSearchParams>,
	options: ApiQueryOptions<AllSearchResponse> = {},
) {
	return query<AllSearchResponse>(
		queryPath("/api/search/all", params as MaybeGetter<QueryParams>),
		options,
	);
}
