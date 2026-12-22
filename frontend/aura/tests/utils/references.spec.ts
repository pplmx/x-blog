/** External reference extraction from Markdown. */

import { describe, expect, it } from "vite-plus/test";

import { extractExternalReferences } from "~~/utils/references";

describe("extractExternalReferences", () => {
	it("collects unique external links in order with plain-text labels and hostnames", () => {
		const markdown = [
			"# Intro",
			"",
			"See [MDN **Docs**](https://www.mozilla.org/en-US/docs?q=1#top) and [duplicate](https://www.mozilla.org/en-US/docs?q=1#other).",
			"",
			"> [Nested quote](https://example.org/quote)",
			"",
			"- [List item](https://docs.python.org/3/)",
			"- <https://autolink.example/test>",
			"",
			"| Col |",
			"| --- |",
			"| [Cell link](https://cell.example/table) |",
		].join("\n");

		expect(extractExternalReferences(markdown)).toEqual([
			{
				href: "https://www.mozilla.org/en-US/docs?q=1",
				label: "MDN Docs",
				host: "mozilla.org",
			},
			{
				href: "https://example.org/quote",
				label: "Nested quote",
				host: "example.org",
			},
			{
				href: "https://docs.python.org/3/",
				label: "List item",
				host: "docs.python.org",
			},
			{
				href: "https://autolink.example/test",
				label: "https://autolink.example/test",
				host: "autolink.example",
			},
			{
				href: "https://cell.example/table",
				label: "Cell link",
				host: "cell.example",
			},
		]);
	});

	it("ignores internal, fragment, mailto, image, and code-block destinations", () => {
		const markdown = [
			"[Relative](/posts/other)",
			"[Fragment](#section)",
			"[Mail](mailto:reader@example.com)",
			"[Same origin](https://blog.example/posts/own)",
			"![Image](https://cdn.example/image.png)",
			"`[inline](https://inline.example/code)`",
			"```",
			"[fenced](https://fenced.example/code)",
			"```",
			"[Real](https://real.example/page)",
		].join("\n\n");

		expect(extractExternalReferences(markdown, "https://blog.example")).toEqual([
			{ href: "https://real.example/page", label: "Real", host: "real.example" },
		]);
	});

	it("returns nothing for empty or linkless content", () => {
		expect(extractExternalReferences("")).toEqual([]);
		expect(extractExternalReferences("# Title\n\nPlain body.")).toEqual([]);
	});
});
