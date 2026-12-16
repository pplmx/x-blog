import type { Schema } from "../generated";
import { command, query } from "../transport";

export type BlogStats = Schema<"BlogStatsResponse">;

export function useBlogStats() {
	return query<BlogStats>("/api/stats");
}

/** Aggregate blog stats for imperative loaders (e.g. admin dashboard). */
export function getBlogStats(): Promise<BlogStats> {
	return command<BlogStats>("/api/stats");
}
