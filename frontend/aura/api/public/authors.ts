import { type Ref, unref } from "vue";
import type { ContentLanguage } from "../contracts/shared";
import type { Schema } from "../generated";
import {
	type ApiQueryOptions,
	type ApiQueryPath,
	type QueryParams,
	command,
	query,
	withQuery,
} from "../transport";

type Getter<T> = () => T;
type MaybeGetter<T> = T | Getter<T> | Ref<T>;

/** A public author's archive: the author envelope rides on
 *  the (possibly empty) post list so the page can title itself by pen name
 *  even before the writer has published anything. The envelope carries the
 * archive-shaped author — AuthorArchive — with the "about this
 *  writer" bio; per-post lists keep the slim AuthorBrief. */
export type AuthorPostsResponse = Schema<"AuthorPostsResponse">;

export type AuthorIndex = Schema<"AuthorIndex">;

/** Every public writer, pen name + published-post count — powers
 *  the /authors index page. Anonymous + caching-friendly. */
export function useAuthors() {
	return query<AuthorIndex[]>("/api/authors");
}

export function getAuthors(): Promise<AuthorIndex[]> {
	return command<AuthorIndex[]>("/api/authors");
}

export interface AuthorPostFilters {
	page?: number;
	limit?: number;
	language?: ContentLanguage;
}

/** A writer's published posts, newest-first (paginated).
 *
 * The backend answers 404 for unknown ids and for admins with no pen name (no
 * public presence — the username never surfaces), so a 404 here IS the page's
 * "author not found" signal. Pass a getter so useFetch refetches on SPA
 * navigation between authors.
 */
export function useAuthorPosts(
	authorId: string | number | Getter<string | number | null | undefined>,
	filters: MaybeGetter<AuthorPostFilters> = {},
	options: ApiQueryOptions<AuthorPostsResponse> = {},
) {
	// A path getter (not eager evaluation) so route/filter changes refetch:
	// paging, language toggles, and SPA navigation between authors must all
	// issue a fresh request instead of freezing the first URL.
	const path = () => {
		const id = typeof authorId === "function" ? authorId() : unref(authorId);
		if (id == null) return null;
		// AuthorPostFilters is structurally a QueryParams superset; the cast
		// keeps the caller-facing type precise while withQuery works on the
		// generic record (same cast as usePosts' filters).
		const params = (typeof filters === "function" ? filters() : unref(filters)) as QueryParams;
		return withQuery(`/api/authors/${id}/posts`, params);
	};
	return query<AuthorPostsResponse>(path as ApiQueryPath, options);
}
