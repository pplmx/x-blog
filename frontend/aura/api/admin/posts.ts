import { type Ref, unref } from "vue";
import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import type { QueryParams } from "../transport";
import { command, query, withQuery } from "../transport";

export type AdminPost = Schema<"AdminPostListItem">;

export type AdminPostListResponse = Schema<"AdminPostListResponse">;

export type AdminPostDetail = Schema<"AdminPostDetail">;

export type AdminPostTranslationItem = Schema<"AdminPostTranslationItem">;

export type AdminAISummaryResponse = Schema<"AISummaryResponse">;

export type AdminAIReviewResponse = Schema<"AIReviewResponse">;

export type PublicationManifestEnvelope = Schema<"PublicationManifestEnvelope">;

export type PublicationManifestIssueResponse = Schema<"PublicationManifestIssueResponse">;

export type PublicationManifestAnchorResponse = Schema<"PublicationManifestAnchorResponse">;

type AdminPostTranslationsResponse = Schema<"AdminPostTranslationsResponse">;

export type PostRevisionSummary = Schema<"PostRevisionSummary">;

export type PostRevisionDiff = Schema<"PostRevisionDiff">;

export type PostRevisionDiffLine = Schema<"PostRevisionDiffLine">;

export type AdminPostImportPreview = Schema<"PostImportPreview">;

export type AdminPostBatchStatusResponse = Schema<"AdminPostBatchStatusResponse">;

export type AdminPostBatchTaxonomyRequest = Schema<"BulkPostTaxonomyRequest">;

export type AdminPostBatchTaxonomyResponse = Schema<"AdminPostBatchTaxonomyResponse">;

export type PostCreate = Schema<"PostCreate">;

export type PostUpdate = Schema<"PostUpdate">;

/** Editor form model: update-capable fields plus create-only tag names. */
export type PostForm = Partial<PostUpdate> & { tags?: string[] };

export interface AdminPostsQuery {
	q?: string;
	status?: string;
	skip?: number;
	limit?: number;
}

type Getter<T> = () => T;
type MaybeGetter<T> = T | Getter<T> | Ref<T>;

/**
 * Build a reactive listing path for /api/admin/posts.
 *
 * `params` may be a plain object, a ref, or a getter. Returning a getter
 * (rather than a static string) means useFetch re-runs when the params change
 * — so search/status/pagination edits trigger a real refetch instead of a
 * refresh() that re-pulls the original snapshot URL (deep-dive finding,
 * mached by the media page's useAdminMedia pattern).
 */
function postsListPath(params: MaybeGetter<AdminPostsQuery>): string | Getter<string> {
	if (typeof params === "function")
		return () => withQuery("/api/admin/posts", params() as QueryParams);
	return () => withQuery("/api/admin/posts", unref(params) as QueryParams);
}

/** Posts for the admin panel with search/filter/pagination (reactive). */
export function useAdminPosts(params: MaybeGetter<AdminPostsQuery> = {}) {
	return query<AdminPostListResponse>(postsListPath(params), {
		headers: adminAuthHeaders(),
		server: false,
	});
}

/** Paginated admin posts list for imperative loaders (e.g. dashboard walk). */
export function getAdminPosts(params: AdminPostsQuery = {}): Promise<AdminPostListResponse> {
	return command<AdminPostListResponse>("/api/admin/posts", {
		query: {
			q: params.q,
			status: params.status,
			skip: params.skip,
			limit: params.limit,
		},
		headers: adminAuthHeaders(),
	});
}

/** A single post for editing (reactive setup read). */
export function useAdminPost(id: number) {
	return query<AdminPostDetail>(`/api/admin/posts/${id}`, {
		headers: adminAuthHeaders(),
		server: false,
	});
}

/** A single post for one-off loads (e.g. an onMounted preview). */
export function getAdminPost(id: number): Promise<AdminPostDetail> {
	return command<AdminPostDetail>(`/api/admin/posts/${id}`, {
		headers: adminAuthHeaders(),
	});
}

/** Download one post as frontmatter + Markdown (text response). */
export function fetchAdminPostMarkdown(id: number): Promise<string> {
	return command<string>(`/api/admin/posts/${id}/export`, {
		headers: adminAuthHeaders(),
		responseType: "text",
	});
}

function markdownImportForm(file: File): FormData {
	const form = new FormData();
	form.append("file", file);
	return form;
}

/** Validate a Markdown file and return the draft it would create. */
export function previewAdminPostImport(file: File): Promise<AdminPostImportPreview> {
	return command<AdminPostImportPreview>("/api/admin/posts/import/preview", {
		method: "POST",
		headers: adminAuthHeaders(),
		body: markdownImportForm(file),
	});
}

/** Create a draft from a validated Markdown file; the backend never publishes. */
export function importAdminPost(file: File): Promise<{ id: number }> {
	return command<{ id: number }>("/api/admin/posts/import", {
		method: "POST",
		headers: adminAuthHeaders(),
		body: markdownImportForm(file),
	});
}

/** A post's saved revision history (reactive setup read). */
export function usePostRevisions(id: number) {
	return query<PostRevisionSummary[]>(`/api/admin/posts/${id}/revisions`, {
		headers: adminAuthHeaders(),
		server: false,
	});
}

/** A post's saved revision history, imperatively (lazy-load handlers). */
export function getPostRevisions(id: number): Promise<PostRevisionSummary[]> {
	return command<PostRevisionSummary[]>(`/api/admin/posts/${id}/revisions`, {
		headers: adminAuthHeaders(),
	});
}

/** Per-post daily reading series for the editor sparkline. */
export type PostViewsTrend = Schema<"PostViewsTrendResponse">;

/** The last `days` days of views for one post (admin only). */
export function getAdminPostViewsTrend(postId: number, days: number = 30): Promise<PostViewsTrend> {
	return command<PostViewsTrend>(`/api/admin/stats/views/posts/${postId}?days=${days}`, {
		headers: adminAuthHeaders(),
	});
}

/** Diff a saved revision against the live post (or another revision). */
export function getPostRevisionDiff(
	id: number,
	revisionId: number,
	againstRevisionId?: number,
): Promise<PostRevisionDiff> {
	return command<PostRevisionDiff>(`/api/admin/posts/${id}/revisions/${revisionId}/diff`, {
		...(againstRevisionId !== undefined
			? { query: { against_revision_id: againstRevisionId } }
			: {}),
		headers: adminAuthHeaders(),
	});
}

/** Restore a stored revision as the live post (auth required). */
/** Sign and store a publication manifest for the current published post state. */
export function issuePublicationManifest(id: number): Promise<PublicationManifestIssueResponse> {
	return command<PublicationManifestIssueResponse>(`/api/admin/posts/${id}/manifests`, {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

/** Submit a stored manifest hash to configured OpenTimestamps calendars. */
export function anchorPublicationManifest(
	id: number,
	version: number,
): Promise<PublicationManifestAnchorResponse> {
	return command<PublicationManifestAnchorResponse>(
		`/api/admin/posts/${id}/manifests/${version}/anchor`,
		{
			method: "POST",
			headers: adminAuthHeaders(),
		},
	);
}

/** Ask OpenTimestamps calendars for a Bitcoin attestation upgrade. */
export function refreshPublicationManifestAnchor(
	id: number,
	version: number,
): Promise<PublicationManifestAnchorResponse> {
	return command<PublicationManifestAnchorResponse>(
		`/api/admin/posts/${id}/manifests/${version}/anchor/refresh`,
		{
			method: "POST",
			headers: adminAuthHeaders(),
		},
	);
}

export function restorePostRevision(id: number, revisionId: number): Promise<Schema<"Post">> {
	return command<Schema<"Post">>(`/api/admin/posts/${id}/revisions/${revisionId}/restore`, {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

/** Create a new post (auth required). */
export type AdminPostIdResponse = Schema<"AdminPostIdResponse">;

export function createAdminPost(data: PostCreate): Promise<AdminPostIdResponse> {
	return command<AdminPostIdResponse>("/api/admin/posts", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: data,
	});
}

/** Update an existing post (auth required). */
export function updateAdminPost(id: number, data: PostUpdate): Promise<AdminPostIdResponse> {
	return command<AdminPostIdResponse>(`/api/admin/posts/${id}`, {
		method: "PUT",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: data,
	});
}

/** Delete a post (auth required). */
export function deleteAdminPost(id: number): Promise<void> {
	return command<void>(`/api/admin/posts/${id}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Atomically publish or draft up to 100 selected posts. */
export function batchUpdateAdminPostStatus(
	ids: number[],
	status: "draft" | "published",
): Promise<AdminPostBatchStatusResponse> {
	return command<AdminPostBatchStatusResponse>("/api/admin/posts/bulk/status", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: { ids, status },
	});
}

/** Atomically set category and add/remove tags on up to 100 posts. */
export function batchUpdateAdminPostTaxonomy(
	payload: AdminPostBatchTaxonomyRequest,
): Promise<AdminPostBatchTaxonomyResponse> {
	return command<AdminPostBatchTaxonomyResponse>("/api/admin/posts/bulk/taxonomy", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: payload,
	});
}

/** A draft/scheduled post preview link (admin-issued, expiring). */
type PostPreviewLink = Schema<"PostPreviewLinkResponse">;
export type PostPreviewLinkSummary = Schema<"PostPreviewLinkSummary">;
type PostPreviewLinkList = Schema<"PostPreviewLinkListResponse">;
type PostPreviewLinkRevokeAll = Schema<"PostPreviewLinkRevokeAllResponse">;

export function createPostPreviewLink(id: number): Promise<PostPreviewLink> {
	return command<PostPreviewLink>(`/api/admin/posts/${id}/preview-link`, {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

/** Active (unrevoked, unexpired) preview links for one post. */
export function listPostPreviewLinks(id: number): Promise<PostPreviewLinkList> {
	return command<PostPreviewLinkList>(`/api/admin/posts/${id}/preview-links`, {
		method: "GET",
		headers: adminAuthHeaders(),
	});
}

/** Revoke one preview link scoped to its post. */
export function revokePostPreviewLink(id: number, linkId: number): Promise<void> {
	return command<void>(`/api/admin/posts/${id}/preview-links/${linkId}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Revoke every outstanding preview link for one post. */
export function revokeAllPostPreviewLinks(id: number): Promise<PostPreviewLinkRevokeAll> {
	return command<PostPreviewLinkRevokeAll>(`/api/admin/posts/${id}/preview-links`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

export function createTranslationDraft(
	id: number,
	language?: "zh" | "en",
): Promise<AdminPostIdResponse> {
	return command<AdminPostIdResponse>(`/api/admin/posts/${id}/translations/new`, {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: language ? { language } : {},
	});
}

/** Ask the configured remote model API for an unpublished opposite-language draft. */
export function createAITranslationDraft(
	id: number,
	language?: "zh" | "en",
): Promise<AdminPostIdResponse> {
	return command<AdminPostIdResponse>(`/api/admin/posts/${id}/translations/ai-draft`, {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: language ? { language } : {},
	});
}

/** Ask the configured remote model API for a human-reviewed excerpt suggestion. */
export function generateAISummary(id: number): Promise<AdminAISummaryResponse> {
	return command<AdminAISummaryResponse>(`/api/admin/posts/${id}/ai-summary`, {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

/** Ask the configured remote model API for human-reviewed editorial suggestions. */
export function generateAIReview(id: number): Promise<AdminAIReviewResponse> {
	return command<AdminAIReviewResponse>(`/api/admin/posts/${id}/ai-review`, {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

export function linkPostTranslation(
	id: number,
	target: string | number,
): Promise<AdminPostTranslationsResponse> {
	const body = typeof target === "number" ? { target_post_id: target } : { target_slug: target };
	return command<AdminPostTranslationsResponse>(`/api/admin/posts/${id}/translations`, {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body,
	});
}

export function unlinkPostTranslation(id: number): Promise<void> {
	return command<void>(`/api/admin/posts/${id}/translations`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Duplicate a post into a fresh draft: same content + taxonomy,
 *  a new unique slug, publication metadata cleared. Returns the new draft's
 *  id so the list can jump straight into the editor. */
export function cloneAdminPost(id: number): Promise<AdminPostIdResponse> {
	return command<AdminPostIdResponse>(`/api/admin/posts/${id}/clone`, {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}
