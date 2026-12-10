import { describe, expect, it } from "vite-plus/test";
import { highlightCode, loadHighlighter } from "~~/composables/useCodeHighlight";

describe("code highlighter language subset", () => {
	it("registers the languages used by the app and highlights them", async () => {
		const highlighter = await loadHighlighter();
		expect(highlighter).not.toBeNull();
		for (const language of ["python", "bash", "typescript", "javascript", "yaml", "sql", "xml"]) {
			expect(highlighter?.getLanguage(language), language).toBeTruthy();
		}
		const html = highlightCode(highlighter, "python", "def answer():\n    return 42");
		expect(html).toContain("hljs-keyword");
	});

	it("escapes unknown languages instead of throwing", async () => {
		const highlighter = await loadHighlighter();
		expect(highlightCode(highlighter, "weirdlang", "<script>alert(1)</script>")).toContain(
			"&lt;script&gt;",
		);
	});
});
