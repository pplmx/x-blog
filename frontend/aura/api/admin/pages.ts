import { type Ref, unref } from "vue";
import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command, type QueryParams, query, withQuery } from "../transport";

/** Admin page detail: the row plus the full markdown body for editing. */
export type AdminPageDetail = Schema<"AdminPageDetail">;

export type AdminPageInput = Schema<"PageCreate">;

export type AdminPageTranslationItem = Schema<"AdminPageTranslationItem">;

export type AdminPageIdResponse = Schema<"AdminPageIdResponse">;

export type AdminPageImportPreview = Schema<"PageImportPreview">;

export type AdminPageRevisionSummary = Schema<"PageRevisionSummary">;

export type AdminPageRevisionDiff = Schema<"PageRevisionDiff">;

export type AdminPagePreviewLinkResponse = Schema<"PagePreviewLinkResponse">;

export type AdminPagePreviewLinkSummary = Schema<"PagePreviewLinkSummary">;

type AdminPagePreviewLinkList = Schema<"PagePreviewLinkListResponse">;

type AdminPagePreviewLinkRevokeAll = Schema<"PagePreviewLinkRevokeAllResponse">;

type AdminPageTranslationsResponse = Schema<"AdminPageTranslationsResponse">;

export interface AdminPagesQuery {
	language?: string;
}

type Getter<T> = () => T;
type MaybeGetter<T> = T | Getter<T> | Ref<T>;

function pagesListPath(params: MaybeGetter<AdminPagesQuery>): string | Getter<string> {
	if (typeof params === "function") {
		return () => withQuery("/api/admin/pages", params() as QueryParams);
	}
	return () => withQuery("/api/admin/pages", unref(params) as QueryParams);
}

/** Download one page as frontmatter + Markdown (text response). */
export function fetchAdminPageMarkdown(id: number): Promise<string> {
	return command<string>(`/api/admin/pages/${id}/export`, {
		headers: adminAuthHeaders(),
		responseType: "text",
	});
}

function pageMarkdownImportForm(file: File): FormData {
	const form = new FormData();
	form.append("file", file);
	return form;
}

/** Validate a page Markdown file and return the draft it would create. */
export function previewAdminPageImport(file: File): Promise<AdminPageImportPreview> {
	return command<AdminPageImportPreview>("/api/admin/pages/import/preview", {
		method: "POST",
		headers: adminAuthHeaders(),
		body: pageMarkdownImportForm(file),
	});
}

/** Create a draft page from a validated Markdown file; the backend never publishes. */
export function importAdminPage(file: File): Promise<AdminPageIdResponse> {
	return command<AdminPageIdResponse>("/api/admin/pages/import", {
		method: "POST",
		headers: adminAuthHeaders(),
		body: pageMarkdownImportForm(file),
	});
}

/** A page's saved revision history, newest first (admin only). */
export function fetchAdminPageRevisions(id: number): Promise<AdminPageRevisionSummary[]> {
	return command<AdminPageRevisionSummary[]>(`/api/admin/pages/${id}/revisions`, {
		headers: adminAuthHeaders(),
	});
}

/** Diff a saved page revision against the live page (or another revision). */
export function diffAdminPageRevision(
	id: number,
	revisionId: number,
	againstRevisionId?: number,
): Promise<AdminPageRevisionDiff> {
	return command<AdminPageRevisionDiff>(`/api/admin/pages/${id}/revisions/${revisionId}/diff`, {
		...(againstRevisionId !== undefined
			? { query: { against_revision_id: againstRevisionId } }
			: {}),
		headers: adminAuthHeaders(),
	});
}

/** Restore a stored page revision; the backend snapshots the current state first. */
export function restoreAdminPageRevision(id: number, revisionId: number): Promise<AdminPageDetail> {
	return command<AdminPageDetail>(`/api/admin/pages/${id}/revisions/${revisionId}/restore`, {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

/** Mint a read-only preview link for a draft page. */
export function createAdminPagePreviewLink(id: number): Promise<AdminPagePreviewLinkResponse> {
	return command<AdminPagePreviewLinkResponse>(`/api/admin/pages/${id}/preview-link`, {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

/** Active (unrevoked, unexpired) preview links for one page. */
export function listAdminPagePreviewLinks(id: number): Promise<AdminPagePreviewLinkList> {
	return command<AdminPagePreviewLinkList>(`/api/admin/pages/${id}/preview-links`, {
		headers: adminAuthHeaders(),
	});
}

/** Revoke one page preview link scoped to its page. */
export function revokeAdminPagePreviewLink(id: number, linkId: number): Promise<void> {
	return command<void>(`/api/admin/pages/${id}/preview-links/${linkId}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Revoke every outstanding preview link for one page. */
export function revokeAllAdminPagePreviewLinks(id: number): Promise<AdminPagePreviewLinkRevokeAll> {
	return command<AdminPagePreviewLinkRevokeAll>(`/api/admin/pages/${id}/preview-links`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/** Every page (drafts included, with bodies), newest-touched first — the
 *  manager list. The admin list includes content so the inline editor can
 *  start from what is saved (pages are few and admin-only). */
export function useAdminPages(params: MaybeGetter<AdminPagesQuery> = {}) {
	return query<AdminPageDetail[]>(pagesListPath(params), {
		headers: adminAuthHeaders(),
		server: false,
	});
}

export function createAdminPage(input: AdminPageInput): Promise<AdminPageDetail> {
	return command<AdminPageDetail>("/api/admin/pages", {
		method: "POST",
		headers: adminAuthHeaders(),
		body: JSON.stringify(input),
	});
}

export function updateAdminPage(
	id: number,
	patch: Partial<AdminPageInput>,
): Promise<AdminPageDetail> {
	return command<AdminPageDetail>(`/api/admin/pages/${id}`, {
		method: "PATCH",
		headers: adminAuthHeaders(),
		body: JSON.stringify(patch),
	});
}

export function deleteAdminPage(id: number): Promise<void> {
	return command<void>(`/api/admin/pages/${id}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

export function createPageTranslationDraft(
	id: number,
	language?: "zh" | "en",
): Promise<AdminPageIdResponse> {
	return command<AdminPageIdResponse>(`/api/admin/pages/${id}/translations/new`, {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: language ? { language } : {},
	});
}

export function linkPageTranslation(
	id: number,
	target: string | number,
): Promise<AdminPageTranslationsResponse> {
	const body = typeof target === "number" ? { target_page_id: target } : { target_slug: target };
	return command<AdminPageTranslationsResponse>(`/api/admin/pages/${id}/translations`, {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body,
	});
}

export function unlinkPageTranslation(id: number): Promise<void> {
	return command<void>(`/api/admin/pages/${id}/translations`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}
