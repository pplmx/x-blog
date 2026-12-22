import type { Schema } from "../generated";
import { type ApiQueryPath, query } from "../transport";

export type PostUpdateHistory = Schema<"PostUpdateHistory">;
export type PostUpdateEntry = Schema<"PostUpdateEntry">;

type Getter<T> = () => T;

/** Public non-sensitive update history for a published post (404 when disabled). */
export function usePostUpdates(slug: string | Getter<string | null | undefined>) {
	const path = (() => {
		const value = typeof slug === "function" ? slug() : slug;
		return value ? `/api/posts/${encodeURIComponent(value)}/updates` : null;
	})() as ApiQueryPath;
	return query<PostUpdateHistory>(path);
}
