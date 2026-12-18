import type { Schema } from "../generated";
import { type ApiQueryPath, query } from "../transport";

export type PublicWebmention = Schema<"PublicWebmentionItem">;

export type PublicWebmentionListResponse = Schema<"PublicWebmentionListResponse">;

type Getter<T> = () => T;

/** Approved mentions for a public post; disabled entirely when the flag is off. */
export function usePostWebmentions(postId: number | Getter<number | null | undefined>, limit = 20) {
	const path = (() => {
		const id = typeof postId === "function" ? postId() : postId;
		return id ? `/api/webmentions/post/${id}` : null;
	}) as ApiQueryPath;
	return query<PublicWebmentionListResponse>(path, { query: { limit } });
}
