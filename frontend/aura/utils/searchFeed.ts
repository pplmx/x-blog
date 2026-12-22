export interface SearchFeedFilters {
	q?: string | null;
	category?: string | null;
	tag?: string | null;
	series?: string | null;
	author_id?: number | null;
	language?: string | null;
	sort?: string | null;
	date_from?: string | null;
	date_to?: string | null;
}

/** Build the RSS/JSON feed URL matching one post-search query and filter set. */
export function buildSearchFeedHref(filters: SearchFeedFilters, format: "rss" | "json"): string {
	const params = new URLSearchParams();
	params.set("q", filters.q ?? "");
	if (filters.category) params.set("category", filters.category);
	if (filters.tag) params.set("tag", filters.tag);
	if (filters.series) params.set("series", filters.series);
	if (filters.author_id != null) params.set("author_id", String(filters.author_id));
	if (filters.language) params.set("language", filters.language);
	if (filters.sort && filters.sort !== "relevance") params.set("sort", filters.sort);
	if (filters.date_from) params.set("date_from", filters.date_from);
	if (filters.date_to) params.set("date_to", filters.date_to);
	const extension = format === "rss" ? "xml" : "json";
	return `/rss/search.${extension}?${params.toString()}`;
}
