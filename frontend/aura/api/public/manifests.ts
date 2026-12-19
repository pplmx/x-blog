import type { Schema } from "../generated";
import { type ApiQueryPath, query } from "../transport";

export type PublicationManifestEnvelope = Schema<"PublicationManifestEnvelope">;

type Getter<T> = () => T;

/** Latest signed publication manifest for a public post (404 when unsigned/disabled). */
export function useLatestPostManifest(slug: string | Getter<string | null | undefined>) {
	const path = (() => {
		const value = typeof slug === "function" ? slug() : slug;
		return value ? `/api/posts/${encodeURIComponent(value)}/manifests/latest` : null;
	}) as ApiQueryPath;
	return query<PublicationManifestEnvelope>(path);
}
