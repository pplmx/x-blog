import { adminAuthHeaders } from "../auth";
import { command, withQuery } from "../transport";

export type AdminExportKind = "posts" | "comments" | "newsletter";

export interface AdminExportFilters {
	status?: "published" | "draft" | "scheduled" | "confirmed" | "pending";
	isApproved?: boolean;
	dateFrom?: string;
	dateTo?: string;
}

/** Fetch one CSV export as text (superuser only). */
export function getAdminExportCsv(
	kind: AdminExportKind,
	filters: AdminExportFilters = {},
): Promise<string> {
	const path = withQuery(`/api/export/${kind}.csv`, {
		status: kind === "posts" || kind === "newsletter" ? filters.status : undefined,
		is_approved: kind === "comments" ? filters.isApproved : undefined,
		date_from: filters.dateFrom,
		date_to: filters.dateTo,
	});
	return command<string>(path, {
		headers: { Accept: "text/csv", ...adminAuthHeaders() },
	});
}
