import type { Schema } from "../generated";
import { adminAuthHeaders } from "../auth";
import { query } from "../transport";

/** Admin-only content-health audit report (typed from the backend OpenAPI). */
export type ContentHealthReport = Schema<"ContentHealthReport">;

export type ContentHealthSummary = Schema<"ContentHealthSummary">;

export type ContentHealthLimits = Schema<"ContentHealthLimits">;

export type ContentHealthBrokenLink = Schema<"ContentHealthBrokenLink">;

export type ContentHealthMissingMedia = Schema<"ContentHealthMissingMedia">;

export type ContentHealthMissingAlt = Schema<"ContentHealthMissingAlt">;

export type ContentHealthUnreferencedUpload = Schema<"ContentHealthUnreferencedUpload">;

export type ContentHealthStaleDraft = Schema<"ContentHealthStaleDraft">;

/** An unpublished static page untouched for longer than the stale-draft threshold. */
export type ContentHealthStalePageDraft = Schema<"ContentHealthStalePageDraft">;

export type ContentHealthInvalidRedirect = Schema<"ContentHealthInvalidRedirect">;

/**
 * Fetch the bounded content-health report (reactive; admin-only endpoint).
 * `server: false` keeps admin payloads out of SSR HTML; the admin page is
 * client-authenticated from localStorage.
 */
export function useAdminContentHealth(options: { immediate?: boolean } = {}) {
	return query<ContentHealthReport>("/api/admin/content-health", {
		headers: adminAuthHeaders(),
		server: false,
		...options,
	});
}
