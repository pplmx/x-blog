/** Citation formatting tests. */

import { describe, expect, it } from "vite-plus/test";

import { formatCitation, formatCitationAll } from "~~/utils/citations";

const base = {
	title: "Hello: World",
	url: "https://example.com/posts/hello",
	author: "Jane Doe",
	siteName: "X-Blog",
	publishedAt: "2025-03-09T10:00:00Z",
	slug: "Hello World!",
};

describe("formatCitation", () => {
	it("formats APA 7", () => {
		expect(formatCitation(base, "apa")).toBe(
			"Jane Doe. (2025, March 9). Hello: World. X-Blog. https://example.com/posts/hello",
		);
	});

	it("formats MLA 9", () => {
		expect(formatCitation(base, "mla")).toBe(
			'Jane Doe. "Hello: World." X-Blog, 9 Mar. 2025, https://example.com/posts/hello.',
		);
	});

	it("formats BibTeX with a normalized citation key", () => {
		expect(formatCitation(base, "bibtex")).toBe(
			[
				"@misc{hello-world,",
				"  author = {Jane Doe},",
				"  title = {Hello: World},",
				"  year = {2025},",
				"  howpublished = {X-Blog},",
				"  url = {https://example.com/posts/hello}",
				"}",
			].join("\n"),
		);
	});

	it("omits duplicate site names and handles missing date/author", () => {
		expect(
			formatCitation(
				{
					title: "Untitled",
					url: "https://example.com/a",
					siteName: "X-Blog",
					publishedAt: null,
				},
				"apa",
			),
		).toBe("X-Blog. (n.d.). Untitled. https://example.com/a");
		expect(
			formatCitation(
				{
					title: "Untitled",
					url: "https://example.com/a",
					author: "X-Blog",
					siteName: "X-Blog",
					publishedAt: null,
				},
				"mla",
			),
		).toBe('X-Blog. "Untitled." X-Blog, n.d., https://example.com/a.');
		expect(
			formatCitation({ title: "Untitled", url: "https://example.com/a", slug: "post" }, "bibtex"),
		).not.toContain("year =");
	});

	it("returns all three styles", () => {
		expect(Object.keys(formatCitationAll(base))).toEqual(["apa", "mla", "bibtex"]);
	});
});
