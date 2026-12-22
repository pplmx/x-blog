import { type Ref, computed, unref } from "vue";
import type { ContentLanguage, PostList, PostListResponse } from "../contracts/shared";
import type { Schema } from "../generated";
import {
	type ApiQueryOptions,
	type ApiQueryPath,
	command,
	type QueryParams,
	query,
	withQuery,
} from "../transport";

type Getter<T> = () => T;
type MaybeGetter<T> = T | Getter<T> | Ref<T>;

export type ArchiveEntry = Schema<"ArchiveEntry">;

export type Post = Schema<"Post">;

export type PostDetail = Schema<"PostDetail">;

export type PostTranslationPair = Schema<"PostTranslationPair">;

export type PostFeedbackCounts = Schema<"PostFeedbackCounts">;

export type AdjacentPosts = Schema<"AdjacentPosts">;

export type { ContentLanguage } from "../contracts/shared";

export interface PostFilters {
	category_id?: number;
	tag_id?: number;
	year?: number;
	month?: number;
	page?: number;
	limit?: number;
	language?: ContentLanguage;
}

interface ArchiveFilters {
	language?: ContentLanguage;
}

export interface PostSearchParams {
	q?: string;
	category?: string;
	tag?: string;
	series?: string;
	author_id?: number;
	sort?: string;
	date_from?: string;
	date_to?: string;
	page?: number;
	limit?: number;
	language?: ContentLanguage;
}

function queryPath(path: string, params: MaybeGetter<QueryParams>): string | Getter<string> {
	if (typeof params === "function") return () => withQuery(path, params());
	return () => withQuery(path, unref(params));
}

function optionalResourcePath(
	basePath: string,
	value: Getter<string | number | null | undefined>,
	suffix = "",
): ApiQueryPath {
	return (() => {
		const resolved = value();
		return resolved ? `${basePath}/${resolved}${suffix}` : null;
	}) as ApiQueryPath;
}

export function usePosts(
	filters: MaybeGetter<PostFilters> = {},
	options: ApiQueryOptions<PostListResponse> = {},
) {
	// PostFilters is structurally a QueryParams superset; the cast keeps the
	// caller-facing type precise while queryPath works on the generic record.
	return query<PostListResponse>(
		queryPath("/api/posts", filters as MaybeGetter<QueryParams>),
		options,
	);
}

export function usePreviewPost(
	token: string | Getter<string>,
	options: ApiQueryOptions<Post> = {},
) {
	const read = () => (typeof token === "function" ? token() : unref(token));
	const path = () => `/api/preview/posts/${encodeURIComponent(read() ?? "")}`;
	const hasToken = computed(() => String(read() ?? "").trim().length > 0);
	return query<Post>(path, { enabled: hasToken, ...options });
}

export function usePost(
	slugOrId: string | number | Getter<string | number>,
	options: ApiQueryOptions<PostDetail> = {},
) {
	const read = () => (typeof slugOrId === "function" ? slugOrId() : unref(slugOrId));
	const path =
		typeof slugOrId === "function"
			? () => `/api/posts/${encodeURIComponent(String(read()))}`
			: `/api/posts/${encodeURIComponent(String(slugOrId))}`;
	// A blank slug (e.g. /posts/%20) must never become `/api/posts/`, which
	// resolves to the LIST endpoint and hands the page a pagination envelope
	// where it expects a post. Skip the request so the page renders not-found.
	const hasSlug = computed(() => {
		const value = read();
		return typeof value === "number" ? value >= 1 : String(value ?? "").trim().length > 0;
	});
	return query<PostDetail>(path, { enabled: hasSlug, ...options });
}

export function usePostSearch(
	params: MaybeGetter<PostSearchParams>,
	options: ApiQueryOptions<PostListResponse> = {},
) {
	return query<PostListResponse>(
		queryPath("/api/search", params as MaybeGetter<QueryParams>),
		options,
	);
}

export function usePostArchive(
	filters: MaybeGetter<ArchiveFilters> = {},
	options: ApiQueryOptions<ArchiveEntry[]> = {},
) {
	return query<ArchiveEntry[]>(
		queryPath("/api/posts/archive", filters as MaybeGetter<QueryParams>),
		options,
	);
}

/** Publicly-visible paired translation for side-by-side bilingual reading. */
export function getPostTranslation(slug: string): Promise<PostTranslationPair> {
	return command<PostTranslationPair>(`/api/posts/${encodeURIComponent(slug)}/translation`);
}

export function submitPostFeedback(slug: string, helpful: boolean): Promise<PostFeedbackCounts> {
	return command<PostFeedbackCounts>(`/api/posts/${encodeURIComponent(slug)}/feedback`, {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: { helpful },
	});
}

export function recordPostView(postId: number): Promise<Post> {
	return command<Post>(`/api/posts/${postId}/view`, {
		method: "POST",
		// Fire-and-forget: keep the view-count write alive across navigation so
		// a quick back/forward doesn't lose the count (mirrors the history
		// record's keepalive).
		keepalive: true,
	});
}

export function likePost(postId: number): Promise<Post> {
	return command<Post>(`/api/posts/${postId}/like`, { method: "POST" });
}

export function usePopularPosts(limit = 5) {
	return query<PostList[]>("/api/posts/popular/list", { query: { limit } });
}

/** A public top-post by in-window views: PostList plus
 *  the sum of views within the trending window (default: last 7 days) from the
 *  backend's post_views_daily table, so the home page can say "N reads this
 *  week" instead of the all-time counter. */
export type TrendingPost = Schema<"TrendingPost">;

/** GET /api/posts/trending/list — time-windowed top posts (fresh-content
 *  discovery). Returns [] when the window is empty (fresh installs track the
 *  daily table forward only); the home section hides rather than errors. */
export function useTrendingPosts(days = 7, limit = 5) {
	return query<TrendingPost[]>("/api/posts/trending/list", { query: { days, limit } });
}

export function useRelatedPosts(postId: number | Getter<number | null | undefined>, limit = 5) {
	const path =
		typeof postId === "function"
			? optionalResourcePath("/api/posts", postId, "/related")
			: `/api/posts/${postId}/related`;
	return query<PostList[]>(path, { query: { limit } });
}

export function useAdjacentPosts(postId: number | Getter<number | null | undefined>) {
	const path =
		typeof postId === "function"
			? optionalResourcePath("/api/posts", postId, "/adjacent")
			: `/api/posts/${postId}/adjacent`;
	return query<AdjacentPosts>(path);
}
