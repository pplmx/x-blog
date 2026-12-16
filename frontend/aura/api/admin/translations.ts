import { adminAuthHeaders } from "../auth";
import type { Schema } from "../generated";
import { command } from "../transport";

/** One member of a translation group in the admin health report. */
export type TranslationHealthPost = Schema<"TranslationHealthPost">;

/** A flagged translation group (missing counterpart, status mismatch, drift). */
export type TranslationHealthGroup = Schema<"TranslationHealthGroup">;

export type TranslationHealthIssue = TranslationHealthGroup["issues"][number];

/** Aggregate counts across every reviewed translation group. */
export type TranslationHealthCoverage = Schema<"TranslationHealthCoverage">;

export type TranslationHealthResponse = Schema<"TranslationHealthResponse">;

/** Fetch the admin-only bilingual completeness/drift report. */
export function getTranslationHealth(): Promise<TranslationHealthResponse> {
	return command<TranslationHealthResponse>("/api/admin/translations/health", {
		headers: adminAuthHeaders(),
	});
}
