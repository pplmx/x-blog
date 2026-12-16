import { type Ref, unref } from "vue";
import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command, type QueryParams, query, withQuery } from "../transport";

export type AdminSlugRedirect = Schema<"SlugRedirectRead">;

export type AdminSlugRedirectList = Schema<"SlugRedirectListResponse">;

export type AdminSlugRedirectCreate = Schema<"SlugRedirectCreate">;

export type AdminSlugRedirectUpdate = Schema<"SlugRedirectUpdate">;

export type RedirectKind = AdminSlugRedirect["kind"];

export interface AdminRedirectsQuery {
	page?: number;
	limit?: number;
	kind?: RedirectKind;
	q?: string;
	target?: string;
	enabled?: boolean;
	is_manual?: boolean;
}

type MaybeGetter<T> = T | Ref<T> | (() => T);

function resolveQuery(params: MaybeGetter<AdminRedirectsQuery>): AdminRedirectsQuery {
	if (typeof params === "function") return params();
	return unref(params);
}

/** Paginated, filterable slug redirect list (reactive; admin only). */
export function useAdminRedirects(params: MaybeGetter<AdminRedirectsQuery> = {}) {
	const path = () => withQuery("/api/admin/redirects", resolveQuery(params) as QueryParams);
	return query<AdminSlugRedirectList>(path, {
		headers: adminAuthHeaders(),
		server: false,
	});
}

export function createAdminRedirect(input: AdminSlugRedirectCreate): Promise<AdminSlugRedirect> {
	return command<AdminSlugRedirect>("/api/admin/redirects", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: input,
	});
}

export function updateAdminRedirect(
	id: number,
	patch: AdminSlugRedirectUpdate,
): Promise<AdminSlugRedirect> {
	return command<AdminSlugRedirect>(`/api/admin/redirects/${id}`, {
		method: "PATCH",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: patch,
	});
}

export function toggleAdminRedirect(id: number): Promise<AdminSlugRedirect> {
	return command<AdminSlugRedirect>(`/api/admin/redirects/${id}/toggle`, {
		method: "POST",
		headers: adminAuthHeaders(),
	});
}

export function deleteAdminRedirect(id: number): Promise<void> {
	return command<void>(`/api/admin/redirects/${id}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}
