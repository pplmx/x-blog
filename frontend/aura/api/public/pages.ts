import { computed } from "vue";
import type { ContentLanguage } from "../contracts/shared";
import type { Schema } from "../generated";
import { type ApiQueryOptions, query, withQuery } from "../transport";

type Getter<T> = () => T;

/** Public page list row (footer links): identity only, no body. */
export type PageLink = Schema<"PageLink">;

/** Public page detail: full markdown body, rendered like a post. */
export type PagePublic = Schema<"PagePublic">;

/** Published pages, identity only — the footer/discovery link list. */
export function usePages(language?: ContentLanguage | Getter<ContentLanguage | undefined>) {
	if (language === undefined) {
		return query<PageLink[]>("/api/pages");
	}
	const read = () => (typeof language === "function" ? language() : language);
	return query<PageLink[]>(() => withQuery("/api/pages", { language: read() }));
}

export function usePage(slug: string | Getter<string | null | undefined>) {
	const read = () => (typeof slug === "function" ? slug() : slug);
	// A blank slug (/pages/%20) must not become `/api/pages/`, which resolves to
	// the LIST endpoint and hands the page an array where it expects a detail.
	// Skip the request so the page renders its not-found state.
	const hasSlug = computed(() => Boolean(read()?.trim()));
	const path =
		typeof slug === "function"
			? () => `/api/pages/${encodeURIComponent(read() ?? "")}`
			: `/api/pages/${encodeURIComponent(slug)}`;
	return query<PagePublic>(path, { enabled: hasSlug });
}

/** Read-only preview of a draft static page through a purpose-scoped token. */
export function usePreviewPage(
	token: string | Getter<string>,
	options: ApiQueryOptions<PagePublic> = {},
) {
	const read = () => (typeof token === "function" ? token() : token);
	const path = () => `/api/preview/pages/${encodeURIComponent(read() ?? "")}`;
	const hasToken = computed(() => String(read() ?? "").trim().length > 0);
	return query<PagePublic>(path, { enabled: hasToken, ...options });
}
