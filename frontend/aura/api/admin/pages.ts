import { type Ref, unref } from "vue";
import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command, type QueryParams, query, withQuery } from "../transport";

/** Admin page detail: the row plus the full markdown body for editing. */
export type AdminPageDetail = Schema<"AdminPageDetail">;

export type AdminPageInput = Schema<"PageCreate">;

export type AdminPageTranslationItem = Schema<"AdminPageTranslationItem">;

export type AdminPageIdResponse = Schema<"AdminPageIdResponse">;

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
