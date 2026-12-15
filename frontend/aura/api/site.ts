import type { Schema } from "./generated";
import { query } from "./transport";

export type SiteInfo = Schema<"SiteInfoResponse">;

/** Public site metadata (e.g. the configured default post language). */
export function useSiteInfo() {
	return query<SiteInfo>("/api/site");
}
