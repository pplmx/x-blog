import { type Ref, unref } from "vue";
import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { type QueryParams, command, query, withQuery } from "../transport";

export type AuditLogEntry = Schema<"AuditLogEntry">;

export type AuditLogListResponse = Schema<"AuditLogListResponse">;

export type AuditLogExportResponse = Schema<"AuditLogExportResponse">;

/** Known backend action keys — drives the action filter options. */
export const AUDIT_ACTIONS = [
	"backup.restore",
	"media_archive.restore",
	"media.delete",
	"media.batch_delete",
	"media.cleanup",
	"post.delete",
	"post.bulk_status",
	"post.bulk_taxonomy",
	"category.merge",
	"tag.merge",
	"post_template.create",
	"post_template.update",
	"post_template.delete",
	"page.delete",
	"preview_link.mint",
	"preview_link.revoke",
	"preview_link.revoke_all",
	"admin_user.create",
	"admin_user.update",
	"admin_user.delete",
	"admin_user.role_change",
	"admin_passkey.register",
	"admin_passkey.delete",
	"webmention.approve",
	"webmention.delete",
	"webmention.reject",
	"webmention.send",
	"ai_translation.generate",
	"ai_summary.generate",
	"ai_review.generate",
	"publication_manifest.issue",
	"publication_manifest.ledger_backfill",
	"site_setting.update",
	"slug_redirect.create",
	"slug_redirect.update",
	"slug_redirect.toggle",
	"slug_redirect.delete",
] as const;

export interface AdminAuditLogQuery {
	page?: number;
	limit?: number;
	action?: string;
	target?: string;
	actor_id?: number;
	date_from?: string;
	date_to?: string;
}

type MaybeGetter<T> = T | Ref<T> | (() => T);

function resolveQuery(params: MaybeGetter<AdminAuditLogQuery>): AdminAuditLogQuery {
	if (typeof params === "function") return params();
	return unref(params);
}

/** Paginated, filterable audit log (reactive; newest first, admin only). */
export function useAdminAuditLogs(params: MaybeGetter<AdminAuditLogQuery> = {}) {
	const path = () => withQuery("/api/admin/audit-logs", resolveQuery(params) as QueryParams);
	return query<AuditLogListResponse>(path, {
		headers: adminAuthHeaders(),
		server: false,
	});
}

export interface AdminAuditLogFilters {
	action?: string;
	target?: string;
	actor_id?: number;
	date_from?: string;
	date_to?: string;
}

/** Download all matching audit events (capped by the backend export limit). */
export function exportAdminAuditLogs(
	filters: AdminAuditLogFilters = {},
): Promise<AuditLogExportResponse> {
	return command<AuditLogExportResponse>(
		withQuery("/api/admin/audit-logs/export", filters as QueryParams),
		{ headers: adminAuthHeaders() },
	);
}
