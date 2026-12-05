import type { Schema } from "../generated";
import { query } from "../transport";

export type BlogStats = Schema<"BlogStatsResponse">;

export function useBlogStats() {
	return query<BlogStats>("/api/stats");
}
