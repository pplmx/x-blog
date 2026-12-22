/** Speech text extraction, chunking, and language-tag tests. */

import { describe, expect, it } from "vite-plus/test";

import { chunkSpeechText, markdownToSpeechText, speechLanguageTag } from "~~/utils/speech";

describe("markdownToSpeechText", () => {
	it("extracts readable blocks and drops code fences and raw HTML", () => {
		const markdown = [
			"# Heading",
			"",
			"Read [the docs](https://example.com) and use `inline`.",
			"",
			"> Quoted thought",
			"",
			"- First item",
			"- Second item",
			"",
			"| A | B |",
			"| --- | --- |",
			"| one | two |",
			"",
			"```js",
			"const hidden = 1;",
			"```",
			"",
			"<div>raw html</div>",
		].join("\n");

		const text = markdownToSpeechText(markdown);
		expect(text).toContain("Heading");
		expect(text).toContain("Read the docs and use inline.");
		expect(text).toContain("Quoted thought");
		expect(text).toContain("First item");
		expect(text).toContain("Second item");
		expect(text).toContain("one, two");
		expect(text).not.toContain("hidden = 1");
		expect(text).not.toContain("<div>");
	});

	it("returns empty text for empty or malformed input", () => {
		expect(markdownToSpeechText("")).toBe("");
		expect(markdownToSpeechText("   ")).toBe("");
	});
});

describe("chunkSpeechText", () => {
	it("splits at sentence boundaries within the chunk limit", () => {
		const chunks = chunkSpeechText(
			"First sentence here. Second sentence here. Third sentence here.",
			40,
		);
		expect(chunks).toEqual([
			"First sentence here.",
			"Second sentence here.",
			"Third sentence here.",
		]);
	});

	it("hard-splits a single overlong word and stays under the limit", () => {
		const chunks = chunkSpeechText("x".repeat(95), 40);
		expect(chunks).toEqual(["x".repeat(40), "x".repeat(40), "x".repeat(15)]);
		expect(chunks.every((chunk) => chunk.length <= 40)).toBe(true);
	});

	it("returns no chunks for blank text", () => {
		expect(chunkSpeechText(" \n ")).toEqual([]);
	});
});

describe("speechLanguageTag", () => {
	it("maps article language codes to BCP-47 speech tags", () => {
		expect(speechLanguageTag("zh")).toBe("zh-CN");
		expect(speechLanguageTag("zh-Hans")).toBe("zh-CN");
		expect(speechLanguageTag("en")).toBe("en-US");
		expect(speechLanguageTag("ja")).toBe("ja-JP");
		expect(speechLanguageTag("fr")).toBe("fr");
		expect(speechLanguageTag(undefined)).toBe("zh-CN");
	});
});
