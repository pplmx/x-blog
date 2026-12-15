import { computed } from "vue";

import type { ContentLanguage } from "~~/api/public/posts";

export const CONTENT_LANGUAGES: readonly ContentLanguage[] = ["zh", "en"];

/** Parse the URL `lang` query into a supported content language, else all. */
export function parseContentLanguage(raw: unknown): ContentLanguage | undefined {
	const value = Array.isArray(raw) ? raw[0] : raw;
	if (typeof value !== "string") return undefined;
	const normalized = value.trim().toLowerCase();
	return normalized === "zh" || normalized === "en" ? normalized : undefined;
}

/**
 * Build the next query for a language switch: keep every other query param,
 * omit `lang` for the "all" option, and drop `page` so pagination resets to 1.
 */
export function buildLanguageQuery(
	currentQuery: Record<string, unknown>,
	language: ContentLanguage | undefined,
): Record<string, string | string[]> {
	const query: Record<string, string | string[]> = {};
	for (const [key, raw] of Object.entries(currentQuery)) {
		if (key === "lang" || key === "page") continue;
		if (typeof raw === "string" && raw !== "") {
			query[key] = raw;
		} else if (Array.isArray(raw)) {
			const values = raw.filter((v): v is string => typeof v === "string" && v !== "");
			if (values.length > 0) query[key] = values;
		}
	}
	if (language) query.lang = language;
	return query;
}

export function useContentLanguageFilter() {
	const route = useRoute();
	const rawLanguage = computed(() => route.query?.lang);
	const language = computed<ContentLanguage | undefined>(() =>
		parseContentLanguage(rawLanguage.value),
	);

	function setLanguage(next: ContentLanguage | undefined): void {
		const rawValid = parseContentLanguage(rawLanguage.value) === next;
		if (rawValid && (next !== undefined || rawLanguage.value === undefined)) return;
		navigateTo({ query: buildLanguageQuery(route.query ?? {}, next) });
		scrollToPageTop();
	}

	return { language, setLanguage };
}
