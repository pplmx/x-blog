import { computed } from "vue";

import type { ContentLanguage } from "~~/api/public/posts";

/** Parse the URL `lang` query into a supported content language, else all. */
function parseContentLanguage(raw: unknown): ContentLanguage | undefined {
	const value = Array.isArray(raw) ? raw[0] : raw;
	if (typeof value !== "string") return undefined;
	const normalized = value.trim().toLowerCase();
	return normalized === "zh" || normalized === "en" ? normalized : undefined;
}

export interface ContentLanguageFilterOptions {
	/** Legacy query key to keep accepting on read (e.g. search's old `language=`). */
	legacyQueryKey?: string;
	/** Optional page-owned cleanup so a language switch drops malformed filters. */
	sanitizeQuery?: (query: Record<string, unknown>) => Record<string, string | string[]>;
}

/**
 * Build the next query for a language switch: keep every other query param,
 * omit `lang` for the "all" option, and drop `page` so pagination resets to 1.
 */
function buildLanguageQuery(
	currentQuery: Record<string, unknown>,
	language: ContentLanguage | undefined,
	options: ContentLanguageFilterOptions,
): Record<string, string | string[]> {
	const source = options.sanitizeQuery ? options.sanitizeQuery(currentQuery) : currentQuery;
	const query: Record<string, string | string[]> = {};
	for (const [key, raw] of Object.entries(source)) {
		if (key === "lang" || key === options.legacyQueryKey || key === "page") continue;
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

export function useContentLanguageFilter(options: ContentLanguageFilterOptions = {}) {
	const route = useRoute();
	const rawLanguage = computed(() => {
		const query = route.query ?? {};
		const primary = query.lang;
		if (primary !== undefined) return primary;
		return options.legacyQueryKey ? query[options.legacyQueryKey] : undefined;
	});
	const language = computed<ContentLanguage | undefined>(() =>
		parseContentLanguage(rawLanguage.value),
	);

	function setLanguage(next: ContentLanguage | undefined): void {
		const rawValid = parseContentLanguage(rawLanguage.value) === next;
		const primaryLang = route.query?.lang;
		const legacyCleared =
			!options.legacyQueryKey ||
			route.query?.[options.legacyQueryKey] === undefined ||
			parseContentLanguage(route.query?.[options.legacyQueryKey]) === next;
		if (rawValid && legacyCleared && (next !== undefined || primaryLang === undefined)) return;
		navigateTo({ query: buildLanguageQuery(route.query ?? {}, next, options) });
		scrollToPageTop();
	}

	return { language, setLanguage };
}
