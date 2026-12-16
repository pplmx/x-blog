import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command, query } from "../transport";

export type AdminPostTemplate = Schema<"PostTemplateRead">;

export type AdminPostTemplateInput = Schema<"PostTemplateCreate">;

export type AdminPostTemplateApplyRequest = Schema<"PostTemplateApplyRequest">;

export type AdminPostTemplateApplyResult = Schema<"PostTemplateApplyResponse">;

/** All reusable post templates (reactive; meant for setup reads). */
export function useAdminPostTemplates() {
	return query<AdminPostTemplate[]>("/api/admin/post-templates", {
		headers: adminAuthHeaders(),
		server: false,
	});
}

/** Imperative templates list (editor template panel / lazy loaders). */
export function listAdminPostTemplates(): Promise<AdminPostTemplate[]> {
	return command<AdminPostTemplate[]>("/api/admin/post-templates", {
		headers: adminAuthHeaders(),
	});
}

export function getAdminPostTemplate(id: number): Promise<AdminPostTemplate> {
	return command<AdminPostTemplate>(`/api/admin/post-templates/${id}`, {
		headers: adminAuthHeaders(),
	});
}

export function createAdminPostTemplate(data: AdminPostTemplateInput): Promise<AdminPostTemplate> {
	return command<AdminPostTemplate>("/api/admin/post-templates", {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: data,
	});
}

export function updateAdminPostTemplate(
	id: number,
	data: AdminPostTemplateInput,
): Promise<AdminPostTemplate> {
	return command<AdminPostTemplate>(`/api/admin/post-templates/${id}`, {
		method: "PUT",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: data,
	});
}

export function deleteAdminPostTemplate(id: number): Promise<void> {
	return command<void>(`/api/admin/post-templates/${id}`, {
		method: "DELETE",
		headers: adminAuthHeaders(),
	});
}

/**
 * Resolve a template's defaults (no post_id) or apply explicitly confirmed
 * fields to an existing post. Applying never publishes.
 */
export function applyAdminPostTemplate(
	id: number,
	request: AdminPostTemplateApplyRequest = {},
): Promise<AdminPostTemplateApplyResult> {
	return command<AdminPostTemplateApplyResult>(`/api/admin/post-templates/${id}/apply`, {
		method: "POST",
		headers: { "Content-Type": "application/json", ...adminAuthHeaders() },
		body: request,
	});
}
