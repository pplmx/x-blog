import { describe, expect, it } from "vite-plus/test";

import { buildSearchFeedHref } from "~~/utils/searchFeed";

describe("buildSearchFeedHref", () => {
	it("encodes the query and every active filter in RSS and JSON URLs", () => {
		const filters = {
			q: "test query & more",
			category: "Tech",
			tag: "nuxt",
			series: "series-one",
			author_id: 3,
			language: "en" as const,
			sort: "newest",
			date_from: "2026-01-01",
			date_to: "2026-01-31",
		};
		const rss = new URL(buildSearchFeedHref(filters, "rss"), "https://example.com");
		expect(rss.pathname).toBe("/rss/search.xml");
		expect(rss.searchParams.get("q")).toBe("test query & more");
		for (const [key, value] of Object.entries({
			category: "Tech",
			tag: "nuxt",
			series: "series-one",
			author_id: "3",
			language: "en",
			sort: "newest",
			date_from: "2026-01-01",
			date_to: "2026-01-31",
		})) {
			expect(rss.searchParams.get(key)).toBe(value);
		}
		const json = new URL(buildSearchFeedHref(filters, "json"), "https://example.com");
		expect(json.pathname).toBe("/rss/search.json");
		expect(json.searchParams.get("q")).toBe("test query & more");
	});

	it("omits default relevance sort and empty filters", () => {
		const url = new URL(
			buildSearchFeedHref({ q: "nuxt", sort: "relevance", category: null }, "rss"),
			"https://example.com",
		);
		expect(url.search).toBe("?q=nuxt");
	});
});
